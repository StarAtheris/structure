"""Base strategy contracts for steel member verification modules."""

from __future__ import annotations

from typing import Any, Protocol

from ..codes import DesignCode
from ..results import VerificationResult


class MemberCheckStrategy(Protocol):
    """Strategy contract for member-level resistance checks."""

    @property
    def code(self) -> DesignCode:
        """Code instance used by the checker strategy."""

    def verify(self, *args: Any, **kwargs: Any) -> VerificationResult:
        """Run member check and return standardized verification output."""
