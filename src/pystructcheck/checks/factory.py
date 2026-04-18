"""Factory for connection-check strategies."""

from __future__ import annotations

from typing import Callable

from ..codes import DesignCode, get_code
from ..phase3 import BasePlateChecker, MomentConnectionChecker
from .base import ConnectionCheckStrategy
from .bolted_shear import BoltedShearChecker
from .welded_shear import WeldedShearChecker

CheckerBuilder = Callable[[DesignCode], ConnectionCheckStrategy]


class CheckerFactory:
    """Create verification strategies by check type and code name."""

    _registry: dict[str, CheckerBuilder] = {}

    @classmethod
    def register(cls, check_name: str, builder: CheckerBuilder) -> None:
        """Register a checker constructor in the factory."""
        cls._registry[check_name.strip().lower()] = builder

    @classmethod
    def create(cls, check_name: str, *, code_name: str | None = None) -> ConnectionCheckStrategy:
        """Create a checker strategy.

        Args:
            check_name: Logical check name (for example, ``bolted_shear``).
            code_name: Optional normative code alias.

        Returns:
            Strategy object implementing the selected check.

        Raises:
            ValueError: If the check name is not registered.
        """
        cls._register_defaults()

        normalized = check_name.strip().lower()
        if normalized not in cls._registry:
            available = ", ".join(sorted(cls._registry))
            raise ValueError(f"Unknown check '{check_name}'. Available checks: {available}")

        code = get_code(code_name)
        return cls._registry[normalized](code)

    @classmethod
    def available_checks(cls) -> list[str]:
        """Return all registered check names."""
        cls._register_defaults()
        return sorted(cls._registry)

    @classmethod
    def _register_defaults(cls) -> None:
        if "bolted_shear" not in cls._registry:
            cls.register("bolted_shear", lambda code: BoltedShearChecker(code=code))
        if "welded_shear" not in cls._registry:
            cls.register("welded_shear", lambda code: WeldedShearChecker(code=code))
        if "moment_connection" not in cls._registry:
            cls.register("moment_connection", lambda code: MomentConnectionChecker(code=code))
        if "base_plate" not in cls._registry:
            cls.register("base_plate", lambda code: BasePlateChecker(code=code))
