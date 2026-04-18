"""Unit tests for security helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pystructcheck.security import (
    ApiSecuritySettings,
    JwtValidationError,
    SecurityPathError,
    SlidingWindowRateLimiter,
    parse_allowed_roots,
    resolve_safe_path,
    validate_jwt_token,
)


def _base64url_json(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _mint_hs256_token(*, secret: str, claims: dict[str, object]) -> str:
    header_segment = _base64url_json({"alg": "HS256", "typ": "JWT"})
    payload_segment = _base64url_json(claims)
    signature = hmac.new(
        secret.encode("utf-8"),
        f"{header_segment}.{payload_segment}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    signature_segment = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return f"{header_segment}.{payload_segment}.{signature_segment}"


class ApiSecuritySettingsTest(unittest.TestCase):
    """Validate environment-driven API security configuration."""

    def test_from_env_uses_defaults_when_not_configured(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = ApiSecuritySettings.from_env()

        self.assertFalse(settings.api_key_enabled)
        self.assertEqual(settings.api_key_header, "X-API-Key")
        self.assertEqual(settings.max_payload_bytes, 10 * 1024 * 1024)
        self.assertFalse(settings.rate_limit_enabled)
        self.assertGreaterEqual(settings.max_batch_cases, 1)
        self.assertGreaterEqual(settings.max_batch_chunk_size, 1)
        self.assertGreaterEqual(settings.max_batch_workers, 1)
        self.assertGreater(settings.batch_timeout_seconds, 0.0)
        self.assertEqual(settings.security_profile, "development")

    def test_from_env_reads_explicit_values(self) -> None:
        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_API_KEY": "secret",
                "PYSTRUCTCHECK_API_KEY_HEADER": "X-PSC-Key",
                "PYSTRUCTCHECK_MAX_PAYLOAD_BYTES": "4096",
                "PYSTRUCTCHECK_RATE_LIMIT_PER_MINUTE": "50",
                "PYSTRUCTCHECK_MAX_BATCH_CASES": "250",
                "PYSTRUCTCHECK_MAX_BATCH_CHUNK_SIZE": "80",
                "PYSTRUCTCHECK_MAX_BATCH_WORKERS": "3",
                "PYSTRUCTCHECK_BATCH_TIMEOUT_SECONDS": "45.5",
            },
            clear=True,
        ):
            settings = ApiSecuritySettings.from_env()

        self.assertTrue(settings.api_key_enabled)
        self.assertEqual(settings.api_key_header, "X-PSC-Key")
        self.assertEqual(settings.max_payload_bytes, 4096)
        self.assertEqual(settings.rate_limit_per_minute, 50)
        self.assertTrue(settings.rate_limit_enabled)
        self.assertEqual(settings.max_batch_cases, 250)
        self.assertEqual(settings.max_batch_chunk_size, 80)
        self.assertEqual(settings.max_batch_workers, 3)
        self.assertEqual(settings.batch_timeout_seconds, 45.5)
        self.assertEqual(settings.security_profile, "development")

    def test_from_env_applies_staging_profile_defaults(self) -> None:
        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_SECURITY_PROFILE": "staging",
            },
            clear=True,
        ):
            settings = ApiSecuritySettings.from_env()

        self.assertEqual(settings.security_profile, "staging")
        self.assertEqual(settings.rate_limit_per_minute, 120)
        self.assertEqual(settings.max_payload_bytes, 8 * 1024 * 1024)
        self.assertEqual(settings.max_batch_cases, 3000)
        self.assertEqual(settings.max_batch_chunk_size, 1000)
        self.assertEqual(settings.max_batch_workers, 4)
        self.assertEqual(settings.batch_timeout_seconds, 90.0)

    def test_from_env_infers_production_profile_from_env(self) -> None:
        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_ENV": "production",
                "PYSTRUCTCHECK_API_KEY": "psc-prod-key",
            },
            clear=True,
        ):
            settings = ApiSecuritySettings.from_env()

        self.assertEqual(settings.security_profile, "production")
        self.assertEqual(settings.rate_limit_per_minute, 60)
        self.assertEqual(settings.max_payload_bytes, 5 * 1024 * 1024)
        self.assertEqual(settings.max_batch_cases, 2000)
        self.assertEqual(settings.max_batch_chunk_size, 500)
        self.assertEqual(settings.max_batch_workers, 2)
        self.assertEqual(settings.batch_timeout_seconds, 60.0)

    def test_from_env_rejects_invalid_security_profile(self) -> None:
        with patch.dict(os.environ, {"PYSTRUCTCHECK_SECURITY_PROFILE": "unknown"}, clear=True):
            with self.assertRaisesRegex(ValueError, "PYSTRUCTCHECK_SECURITY_PROFILE"):
                ApiSecuritySettings.from_env()

    def test_from_env_reads_jwt_and_rotation_configuration(self) -> None:
        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_JWT_SECRETS": "new-secret, old-secret",
                "PYSTRUCTCHECK_JWT_HEADER": "Authorization",
                "PYSTRUCTCHECK_JWT_PREFIX": "Bearer",
                "PYSTRUCTCHECK_JWT_ALGORITHMS": "HS256",
                "PYSTRUCTCHECK_JWT_LEEWAY_SECONDS": "30",
            },
            clear=True,
        ):
            settings = ApiSecuritySettings.from_env()

        self.assertTrue(settings.jwt_enabled)
        self.assertEqual(settings.jwt_secrets, ("new-secret", "old-secret"))
        self.assertEqual(settings.jwt_header, "Authorization")
        self.assertEqual(settings.jwt_prefix, "Bearer")
        self.assertEqual(settings.jwt_algorithms, ("HS256",))
        self.assertEqual(settings.jwt_leeway_seconds, 30)

    def test_from_env_requires_auth_when_running_in_production(self) -> None:
        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_ENV": "production",
                "PYSTRUCTCHECK_REQUIRE_AUTH_IN_PROD": "true",
                "PYSTRUCTCHECK_API_KEY": "",
                "PYSTRUCTCHECK_JWT_SECRETS": "",
            },
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "Production environment requires authentication"):
                ApiSecuritySettings.from_env()


class JwtValidationTest(unittest.TestCase):
    """Validate HMAC JWT parsing and claim checks."""

    def test_validate_jwt_token_accepts_active_secret(self) -> None:
        token = _mint_hs256_token(
            secret="primary-secret",
            claims={"sub": "user-01", "exp": 4_000_000_000},
        )

        claims = validate_jwt_token(
            token,
            secrets=("primary-secret",),
            allowed_algorithms=("HS256",),
            now_utc=1_700_000_000,
        )

        self.assertEqual(claims["sub"], "user-01")

    def test_validate_jwt_token_accepts_rotated_secret(self) -> None:
        token = _mint_hs256_token(
            secret="old-secret",
            claims={"sub": "legacy-user", "exp": 4_000_000_000},
        )

        claims = validate_jwt_token(
            token,
            secrets=("new-secret", "old-secret"),
            allowed_algorithms=("HS256",),
            now_utc=1_700_000_000,
        )

        self.assertEqual(claims["sub"], "legacy-user")

    def test_validate_jwt_token_rejects_expired_token(self) -> None:
        token = _mint_hs256_token(
            secret="primary-secret",
            claims={"sub": "user-02", "exp": 10},
        )

        with self.assertRaisesRegex(JwtValidationError, "expired"):
            validate_jwt_token(
                token,
                secrets=("primary-secret",),
                allowed_algorithms=("HS256",),
                now_utc=1_700_000_000,
            )

    def test_validate_jwt_token_rejects_invalid_signature(self) -> None:
        token = _mint_hs256_token(
            secret="wrong-secret",
            claims={"sub": "user-03", "exp": 4_000_000_000},
        )

        with self.assertRaisesRegex(JwtValidationError, "signature"):
            validate_jwt_token(
                token,
                secrets=("primary-secret",),
                allowed_algorithms=("HS256",),
                now_utc=1_700_000_000,
            )


class SlidingWindowRateLimiterTest(unittest.TestCase):
    """Validate in-memory rate limiting behavior."""

    def test_allow_rejects_requests_over_quota(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)

        self.assertTrue(limiter.allow("client-a"))
        self.assertTrue(limiter.allow("client-a"))
        self.assertFalse(limiter.allow("client-a"))
        self.assertTrue(limiter.allow("client-b"))

    def test_constructor_rejects_invalid_parameters(self) -> None:
        with self.assertRaisesRegex(ValueError, "max_requests"):
            SlidingWindowRateLimiter(max_requests=0)

        with self.assertRaisesRegex(ValueError, "window_seconds"):
            SlidingWindowRateLimiter(max_requests=1, window_seconds=0.0)


class SafePathResolutionTest(unittest.TestCase):
    """Validate safe-path allowlist behavior."""

    def test_parse_allowed_roots_parses_multiple_paths(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            raw = os.pathsep.join([first_dir, second_dir])
            roots = parse_allowed_roots(raw)

        self.assertEqual(len(roots), 2)

    def test_resolve_safe_path_accepts_allowed_file(self) -> None:
        with tempfile.TemporaryDirectory() as allowed_dir:
            allowed_path = Path(allowed_dir)
            target = allowed_path / "profile.json"
            target.write_text("{}", encoding="utf-8")

            resolved = resolve_safe_path(
                str(target),
                allowed_roots=(allowed_path,),
                field_name="profile_source",
                must_exist=True,
            )

        self.assertEqual(resolved, target.resolve(strict=False))

    def test_resolve_safe_path_rejects_outside_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as allowed_dir, tempfile.TemporaryDirectory() as blocked_dir:
            blocked_path = Path(blocked_dir) / "profile.json"
            blocked_path.write_text("{}", encoding="utf-8")

            with self.assertRaisesRegex(SecurityPathError, "outside allowed roots"):
                resolve_safe_path(
                    str(blocked_path),
                    allowed_roots=(Path(allowed_dir),),
                    field_name="profile_source",
                    must_exist=True,
                )


if __name__ == "__main__":
    unittest.main()
