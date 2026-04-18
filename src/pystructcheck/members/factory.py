"""Factory for member check strategies."""

from __future__ import annotations

from typing import Callable

from ..codes import DesignCode, get_code
from .base import MemberCheckStrategy
from .compression import CompressionMemberChecker
from .flexure_shear import FlexureShearChecker
from .tension import TensionMemberChecker

MemberCheckerBuilder = Callable[[DesignCode], MemberCheckStrategy]


class MemberCheckerFactory:
    """Create member-level checkers by check name and design code."""

    _registry: dict[str, MemberCheckerBuilder] = {}

    @classmethod
    def register(cls, check_name: str, builder: MemberCheckerBuilder) -> None:
        """Register a member checker constructor."""
        cls._registry[check_name.strip().lower()] = builder

    @classmethod
    def create(cls, check_name: str, *, code_name: str | None = None) -> MemberCheckStrategy:
        """Create a member checker strategy."""
        cls._register_defaults()
        normalized = check_name.strip().lower()

        if normalized not in cls._registry:
            available = ", ".join(sorted(cls._registry))
            raise ValueError(f"Unknown member check '{check_name}'. Available checks: {available}")

        code = get_code(code_name)
        return cls._registry[normalized](code)

    @classmethod
    def available_checks(cls) -> list[str]:
        """Return all registered member check names."""
        cls._register_defaults()
        return sorted(cls._registry)

    @classmethod
    def _register_defaults(cls) -> None:
        if "tension" not in cls._registry:
            cls.register("tension", lambda code: TensionMemberChecker(code=code))
        if "compression" not in cls._registry:
            cls.register("compression", lambda code: CompressionMemberChecker(code=code))
        if "flexure_shear" not in cls._registry:
            cls.register("flexure_shear", lambda code: FlexureShearChecker(code=code))
