"""Normative code abstractions and implementations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .units import Q_


class DesignCode(Protocol):
    """Contract for design-code specific coefficients and stress definitions."""

    @property
    def name(self) -> str:
        """Display name of the design code."""

    @property
    def phi_bolt_shear(self) -> float:
        """Resistance factor for bolt shear."""

    @property
    def phi_bearing(self) -> float:
        """Resistance factor for bearing."""

    @property
    def phi_block_shear(self) -> float:
        """Resistance factor for block shear."""

    @property
    def phi_weld_shear(self) -> float:
        """Resistance factor for weld shear."""

    @property
    def block_shear_ubs(self) -> float:
        """Block shear Ubs factor."""

    def bolt_shear_stress(self, *, bolt_fu: Q_, threads_in_shear_plane: bool) -> Q_:
        """Return nominal bolt shear stress Fnv."""

    def bearing_coefficients(self, *, deformation_considered: bool) -> tuple[float, float]:
        """Return coefficient pair (C1, C2) for Eq. J3-6a/b."""

    def weld_shear_stress(self, *, electrode_fu: Q_) -> Q_:
        """Return nominal weld shear stress Fnw."""


@dataclass(frozen=True, slots=True)
class AISC36016NSR10FCode:
    """AISC 360-16 aligned with NSR-10 Title F for steel connection checks."""

    name: str = "AISC 360-16 / NSR-10 Title F"
    phi_bolt_shear: float = 0.75
    phi_bearing: float = 0.75
    phi_block_shear: float = 0.75
    phi_weld_shear: float = 0.75
    block_shear_ubs: float = 1.0

    def bolt_shear_stress(self, *, bolt_fu: Q_, threads_in_shear_plane: bool) -> Q_:
        """Return Fnv from AISC Table J3.2 assumptions.

        Args:
            bolt_fu: Bolt ultimate strength.
            threads_in_shear_plane: Whether bolt threads intercept the shear plane.

        Returns:
            Nominal shear stress ``Fnv`` in stress units.
        """
        coefficient = 0.48 if threads_in_shear_plane else 0.62
        return coefficient * bolt_fu.to("MPa")

    def bearing_coefficients(self, *, deformation_considered: bool) -> tuple[float, float]:
        """Return coefficients for AISC Eq. J3-6a/b.

        Args:
            deformation_considered: If True, use Eq. J3-6a. If False, use Eq. J3-6b.

        Returns:
            Tuple ``(C1, C2)`` where:
            - ``R_n = min(C1 * l_c * t * F_u, C2 * d * t * F_u)``
        """
        if deformation_considered:
            return 1.2, 2.4
        return 1.5, 3.0

    def weld_shear_stress(self, *, electrode_fu: Q_) -> Q_:
        """Return nominal weld shear stress for AISC Chapter J2.

        Args:
            electrode_fu: Electrode tensile strength ``F_EXX``.

        Returns:
            Nominal weld shear stress ``F_nw = 0.60 * F_EXX``.
        """
        return 0.60 * electrode_fu.to("MPa")


_AISC_DEFAULT = AISC36016NSR10FCode()
_CODE_REGISTRY: dict[str, DesignCode] = {
    "aisc 360-16 / nsr-10 title f": _AISC_DEFAULT,
    "aisc360-16/nsr10-f": _AISC_DEFAULT,
    "aisc360-16": _AISC_DEFAULT,
    "nsr10-f": _AISC_DEFAULT,
}


def get_code(code_name: str | None = None) -> DesignCode:
    """Resolve the design code implementation.

    Args:
        code_name: Optional code alias.

    Returns:
        The corresponding ``DesignCode`` instance.

    Raises:
        ValueError: If the code alias is unknown.
    """
    if code_name is None:
        return _AISC_DEFAULT

    normalized = code_name.strip().lower()
    if normalized in _CODE_REGISTRY:
        return _CODE_REGISTRY[normalized]

    available = ", ".join(sorted(_CODE_REGISTRY))
    raise ValueError(f"Unknown design code '{code_name}'. Available aliases: {available}")
