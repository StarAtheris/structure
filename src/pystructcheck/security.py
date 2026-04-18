"""Security helpers for API hardening and safe file access."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic, time
from typing import Any, Iterable, Mapping


class SecurityPathError(ValueError):
    """Raised when a user-provided path violates security constraints."""


class JwtValidationError(ValueError):
    """Raised when a JWT token fails validation constraints."""


@dataclass(frozen=True, slots=True)
class _SecurityProfileDefaults:
    """Default security controls applied per deployment profile."""

    max_payload_bytes: int
    rate_limit_per_minute: int
    max_batch_cases: int
    max_batch_chunk_size: int
    max_batch_workers: int
    batch_timeout_seconds: float


@dataclass(frozen=True, slots=True)
class ApiSecuritySettings:
    """Runtime security settings loaded from environment variables."""

    api_key: str | None
    api_key_header: str
    max_payload_bytes: int
    rate_limit_per_minute: int
    max_batch_cases: int
    max_batch_chunk_size: int
    max_batch_workers: int
    batch_timeout_seconds: float
    jwt_secrets: tuple[str, ...]
    jwt_header: str
    jwt_prefix: str
    jwt_algorithms: tuple[str, ...]
    jwt_leeway_seconds: int
    deployment_env: str
    security_profile: str
    require_auth_in_production: bool

    @property
    def api_key_enabled(self) -> bool:
        return self.api_key is not None and self.api_key.strip() != ""

    @property
    def rate_limit_enabled(self) -> bool:
        return self.rate_limit_per_minute > 0

    @property
    def jwt_enabled(self) -> bool:
        return len(self.jwt_secrets) > 0

    @property
    def auth_enabled(self) -> bool:
        return self.api_key_enabled or self.jwt_enabled

    def policy_snapshot(self) -> dict[str, Any]:
        """Return effective security policy values for observability endpoints."""
        return {
            "deployment_env": self.deployment_env,
            "security_profile": self.security_profile,
            "auth_enabled": self.auth_enabled,
            "api_key_enabled": self.api_key_enabled,
            "jwt_enabled": self.jwt_enabled,
            "rate_limit_per_minute": self.rate_limit_per_minute,
            "max_payload_bytes": self.max_payload_bytes,
            "max_batch_cases": self.max_batch_cases,
            "max_batch_chunk_size": self.max_batch_chunk_size,
            "max_batch_workers": self.max_batch_workers,
            "batch_timeout_seconds": self.batch_timeout_seconds,
        }

    @classmethod
    def from_env(cls) -> "ApiSecuritySettings":
        raw_api_key = os.getenv("PYSTRUCTCHECK_API_KEY")
        api_key = raw_api_key.strip() if raw_api_key and raw_api_key.strip() else None

        deployment_env = (os.getenv("PYSTRUCTCHECK_ENV", "development") or "development").strip().lower()
        security_profile = _resolve_security_profile(os.getenv("PYSTRUCTCHECK_SECURITY_PROFILE"), deployment_env)
        profile_defaults = _security_profile_defaults(security_profile)

        api_key_header = os.getenv("PYSTRUCTCHECK_API_KEY_HEADER", "X-API-Key").strip() or "X-API-Key"
        max_payload_bytes = _env_int(
            "PYSTRUCTCHECK_MAX_PAYLOAD_BYTES",
            default=profile_defaults.max_payload_bytes,
            minimum=1,
        )
        rate_limit_per_minute = _env_int(
            "PYSTRUCTCHECK_RATE_LIMIT_PER_MINUTE",
            default=profile_defaults.rate_limit_per_minute,
            minimum=0,
        )
        max_batch_cases = _env_int(
            "PYSTRUCTCHECK_MAX_BATCH_CASES",
            default=profile_defaults.max_batch_cases,
            minimum=1,
        )
        max_batch_chunk_size = _env_int(
            "PYSTRUCTCHECK_MAX_BATCH_CHUNK_SIZE",
            default=profile_defaults.max_batch_chunk_size,
            minimum=1,
        )
        max_batch_workers = _env_int(
            "PYSTRUCTCHECK_MAX_BATCH_WORKERS",
            default=profile_defaults.max_batch_workers,
            minimum=1,
        )
        batch_timeout_seconds = _env_float(
            "PYSTRUCTCHECK_BATCH_TIMEOUT_SECONDS",
            default=profile_defaults.batch_timeout_seconds,
            minimum=0.001,
        )

        jwt_secrets = _env_tokens("PYSTRUCTCHECK_JWT_SECRETS")
        jwt_header = os.getenv("PYSTRUCTCHECK_JWT_HEADER", "Authorization").strip() or "Authorization"
        jwt_prefix = os.getenv("PYSTRUCTCHECK_JWT_PREFIX", "Bearer").strip() or "Bearer"

        raw_algorithms = _env_tokens("PYSTRUCTCHECK_JWT_ALGORITHMS")
        jwt_algorithms = tuple(item.upper() for item in raw_algorithms) if raw_algorithms else ("HS256",)
        unsupported = [item for item in jwt_algorithms if item != "HS256"]
        if unsupported:
            raise ValueError(
                "Unsupported JWT algorithms configured. "
                f"Only HS256 is currently supported: {', '.join(unsupported)}"
            )

        jwt_leeway_seconds = _env_int("PYSTRUCTCHECK_JWT_LEEWAY_SECONDS", default=0, minimum=0)
        require_auth_in_production = _env_bool("PYSTRUCTCHECK_REQUIRE_AUTH_IN_PROD", default=True)

        settings = cls(
            api_key=api_key,
            api_key_header=api_key_header,
            max_payload_bytes=max_payload_bytes,
            rate_limit_per_minute=rate_limit_per_minute,
            max_batch_cases=max_batch_cases,
            max_batch_chunk_size=max_batch_chunk_size,
            max_batch_workers=max_batch_workers,
            batch_timeout_seconds=batch_timeout_seconds,
            jwt_secrets=jwt_secrets,
            jwt_header=jwt_header,
            jwt_prefix=jwt_prefix,
            jwt_algorithms=jwt_algorithms,
            jwt_leeway_seconds=jwt_leeway_seconds,
            deployment_env=deployment_env,
            security_profile=security_profile,
            require_auth_in_production=require_auth_in_production,
        )

        if (
            settings.require_auth_in_production
            and settings.deployment_env in {"prod", "production"}
            and not settings.auth_enabled
        ):
            raise ValueError(
                "Production environment requires authentication. "
                "Configure PYSTRUCTCHECK_API_KEY or PYSTRUCTCHECK_JWT_SECRETS."
            )

        return settings


class SlidingWindowRateLimiter:
    """Simple in-memory sliding-window limiter keyed by client identity."""

    def __init__(self, *, max_requests: int, window_seconds: float = 60.0) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1.")
        if window_seconds <= 0.0:
            raise ValueError("window_seconds must be positive.")

        self.max_requests = int(max_requests)
        self.window_seconds = float(window_seconds)
        self._events: dict[str, deque[float]] = {}
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        """Return True when the key can consume one request in current window."""
        now = monotonic()
        threshold = now - self.window_seconds

        with self._lock:
            timeline = self._events.setdefault(key, deque())

            while timeline and timeline[0] < threshold:
                timeline.popleft()

            if len(timeline) >= self.max_requests:
                return False

            timeline.append(now)

            # Opportunistic cleanup to avoid unbounded memory growth.
            if len(self._events) > 2048:
                stale_keys = [name for name, queue in self._events.items() if not queue or queue[-1] < threshold]
                for stale_key in stale_keys:
                    self._events.pop(stale_key, None)

        return True


def parse_allowed_roots(raw_value: str | None) -> tuple[Path, ...]:
    """Parse a platform-path-separated list of allowed root directories."""
    if raw_value is None or raw_value.strip() == "":
        return ()

    roots: list[Path] = []
    for token in raw_value.split(os.pathsep):
        normalized = token.strip()
        if not normalized:
            continue
        roots.append(Path(normalized).expanduser().resolve(strict=False))
    return tuple(roots)


def resolve_safe_path(
    raw_path: str,
    *,
    allowed_roots: Iterable[Path],
    field_name: str,
    must_exist: bool = True,
) -> Path:
    """Resolve and validate a user path against a fixed allowlist of roots."""
    normalized = raw_path.strip()
    if not normalized:
        raise SecurityPathError(f"'{field_name}' must not be empty.")

    candidate = Path(normalized).expanduser().resolve(strict=False)
    resolved_roots = [Path(root).expanduser().resolve(strict=False) for root in allowed_roots]

    for root in resolved_roots:
        if _is_relative_to(candidate, root):
            if must_exist and not candidate.exists():
                raise FileNotFoundError(f"{field_name} path does not exist: {candidate}")
            return candidate

    roots_display = ", ".join(str(root) for root in resolved_roots) if resolved_roots else "<empty allowlist>"
    raise SecurityPathError(
        f"Path for '{field_name}' is outside allowed roots: {candidate}. Allowed roots: {roots_display}."
    )


def validate_jwt_token(
    token: str,
    *,
    secrets: Iterable[str],
    allowed_algorithms: Iterable[str] = ("HS256",),
    leeway_seconds: int = 0,
    now_utc: float | None = None,
) -> dict[str, Any]:
    """Validate an HMAC JWT token and return decoded payload claims."""
    normalized = token.strip()
    if not normalized:
        raise JwtValidationError("JWT token is empty.")

    segments = normalized.split(".")
    if len(segments) != 3:
        raise JwtValidationError("JWT token must contain header, payload and signature segments.")

    header_segment, payload_segment, signature_segment = segments
    header = _decode_jwt_segment(header_segment, segment_name="header")
    payload = _decode_jwt_segment(payload_segment, segment_name="payload")

    if not isinstance(header, dict):
        raise JwtValidationError("JWT header must decode to an object.")
    if not isinstance(payload, dict):
        raise JwtValidationError("JWT payload must decode to an object.")

    algorithm = str(header.get("alg", "")).strip().upper()
    allowed = {str(item).strip().upper() for item in allowed_algorithms if str(item).strip()}
    if algorithm not in allowed:
        raise JwtValidationError(
            f"JWT algorithm '{algorithm or '<missing>'}' is not allowed."
        )
    if algorithm != "HS256":
        raise JwtValidationError("JWT algorithm is unsupported. Only HS256 is supported.")

    signature = _decode_b64url(signature_segment, segment_name="signature")
    signed_content = f"{header_segment}.{payload_segment}".encode("ascii")

    signature_valid = False
    for raw_secret in secrets:
        secret = raw_secret.strip()
        if not secret:
            continue
        expected = hmac.new(secret.encode("utf-8"), signed_content, hashlib.sha256).digest()
        if hmac.compare_digest(expected, signature):
            signature_valid = True
            break

    if not signature_valid:
        raise JwtValidationError("JWT signature verification failed.")

    _validate_registered_claims(payload, leeway_seconds=leeway_seconds, now_utc=now_utc)
    return {str(key): value for key, value in payload.items()}


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _env_int(name: str, *, default: int, minimum: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default

    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer.") from exc

    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}.")
    return value


def _resolve_security_profile(raw_profile: str | None, deployment_env: str) -> str:
    if raw_profile is not None and raw_profile.strip() != "":
        profile = raw_profile.strip().lower()
    elif deployment_env in {"prod", "production"}:
        profile = "production"
    elif deployment_env == "staging":
        profile = "staging"
    else:
        profile = "development"

    if profile not in {"development", "staging", "production"}:
        raise ValueError(
            "Environment variable PYSTRUCTCHECK_SECURITY_PROFILE must be one of: "
            "development, staging, production."
        )
    return profile


def _security_profile_defaults(profile: str) -> _SecurityProfileDefaults:
    if profile == "production":
        return _SecurityProfileDefaults(
            max_payload_bytes=5 * 1024 * 1024,
            rate_limit_per_minute=60,
            max_batch_cases=2000,
            max_batch_chunk_size=500,
            max_batch_workers=2,
            batch_timeout_seconds=60.0,
        )

    if profile == "staging":
        return _SecurityProfileDefaults(
            max_payload_bytes=8 * 1024 * 1024,
            rate_limit_per_minute=120,
            max_batch_cases=3000,
            max_batch_chunk_size=1000,
            max_batch_workers=4,
            batch_timeout_seconds=90.0,
        )

    return _SecurityProfileDefaults(
        max_payload_bytes=10 * 1024 * 1024,
        rate_limit_per_minute=0,
        max_batch_cases=5000,
        max_batch_chunk_size=2000,
        max_batch_workers=8,
        batch_timeout_seconds=120.0,
    )


def _env_float(name: str, *, default: float, minimum: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return float(default)

    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a float.") from exc

    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}.")
    return value


def _env_bool(name: str, *, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default

    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Environment variable {name} must be a boolean.")


def _env_tokens(name: str) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _decode_jwt_segment(segment: str, *, segment_name: str) -> Any:
    raw_payload = _decode_b64url(segment, segment_name=segment_name)
    try:
        return json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise JwtValidationError(f"Invalid JWT {segment_name} segment encoding.") from exc


def _decode_b64url(segment: str, *, segment_name: str) -> bytes:
    normalized = segment.strip()
    if not normalized:
        raise JwtValidationError(f"JWT {segment_name} segment is empty.")

    padded = normalized + ("=" * (-len(normalized) % 4))
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (UnicodeEncodeError, ValueError, binascii.Error) as exc:
        raise JwtValidationError(f"JWT {segment_name} segment is not valid base64url.") from exc


def _validate_registered_claims(
    payload: Mapping[str, Any],
    *,
    leeway_seconds: int,
    now_utc: float | None,
) -> None:
    now = time() if now_utc is None else float(now_utc)

    exp = _numeric_claim(payload, "exp")
    if exp is not None and now > exp + leeway_seconds:
        raise JwtValidationError("JWT token has expired.")

    nbf = _numeric_claim(payload, "nbf")
    if nbf is not None and now + leeway_seconds < nbf:
        raise JwtValidationError("JWT token is not active yet.")

    iat = _numeric_claim(payload, "iat")
    if iat is not None and now + leeway_seconds < iat:
        raise JwtValidationError("JWT token has an invalid issued-at timestamp.")


def _numeric_claim(payload: Mapping[str, Any], name: str) -> float | None:
    if name not in payload:
        return None

    raw_value = payload[name]
    try:
        return float(raw_value)
    except (TypeError, ValueError) as exc:
        raise JwtValidationError(f"JWT claim '{name}' must be numeric.") from exc
