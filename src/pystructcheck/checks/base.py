"""Base strategy contracts for structural verification modules."""

from __future__ import annotations

from typing import Any, Protocol

from ..codes import DesignCode
from ..results import VerificationResult
from ..units import Q_


class ConnectionCheckStrategy(Protocol):
    """Strategy contract used by the factory layer."""

    @property
    def code(self) -> DesignCode:
        """Code instance used by the checker strategy."""

    def verify(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> VerificationResult:
        """Run the governing limit-state checks and return a standard result."""
