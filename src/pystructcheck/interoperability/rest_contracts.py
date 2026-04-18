"""REST API contracts scaffold for service deployment (Phase 4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class VerificationRequest:
    """Generic API request payload for verification calls."""

    check_type: str
    code_name: str | None
    inputs: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VerificationResponse:
    """Generic API response payload for verification calls."""

    success: bool
    message: str
    result: dict[str, Any] | None = None
