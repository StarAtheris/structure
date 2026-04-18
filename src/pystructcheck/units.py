"""Unit configuration and helpers for PyStructCheck."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from numbers import Real
from typing import Literal, TypeAlias

from pint import Quantity, UnitRegistry
from pint.errors import DimensionalityError

ureg: UnitRegistry = UnitRegistry(system="mks")
ureg.default_format = "~P"

Q_: TypeAlias = Quantity
QuantityKind: TypeAlias = Literal["force", "length", "stress", "area", "moment"]


class UnitSystem(str, Enum):
    """Supported engineering unit systems for input and reporting."""

    SI = "si"
    US = "us"


UnitSystemLike: TypeAlias = UnitSystem | str


@dataclass(frozen=True, slots=True)
class UnitSet:
    """Container for canonical display units by quantity kind."""

    force: str
    moment: str
    length: str
    stress: str
    area: str


_UNIT_SETS: dict[UnitSystem, UnitSet] = {
    UnitSystem.SI: UnitSet(force="kN", moment="kN*m", length="mm", stress="MPa", area="mm^2"),
    UnitSystem.US: UnitSet(force="kip", moment="kip*ft", length="inch", stress="ksi", area="inch^2"),
}


def parse_unit_system(value: UnitSystemLike) -> UnitSystem:
    """Normalize supported unit system aliases.

    Args:
        value: Unit system enum or alias.

    Returns:
        Normalized ``UnitSystem`` value.

    Raises:
        ValueError: If the input does not match a supported system.
    """
    if isinstance(value, UnitSystem):
        return value

    normalized = value.strip().lower()
    if normalized in {"si", "metric", "mks", "nsr"}:
        return UnitSystem.SI
    if normalized in {"us", "imperial", "english", "aisc-us"}:
        return UnitSystem.US

    raise ValueError(f"Unknown unit system '{value}'. Use 'si' or 'us'.")


def secondary_unit_system(unit_system: UnitSystemLike) -> UnitSystem:
    """Return the alternate reporting unit system."""
    normalized = parse_unit_system(unit_system)
    return UnitSystem.US if normalized is UnitSystem.SI else UnitSystem.SI


def unit_set_for(unit_system: UnitSystemLike) -> UnitSet:
    """Get display units for a given unit system."""
    return _UNIT_SETS[parse_unit_system(unit_system)]


def convert_quantity(value: Quantity, *, kind: QuantityKind, unit_system: UnitSystemLike) -> Quantity:
    """Convert quantity to the canonical unit of a quantity kind.

    Args:
        value: Quantity to convert.
        kind: Quantity kind (force/length/stress/area).
        unit_system: Target unit system.

    Returns:
        Converted quantity.
    """
    unit_set = unit_set_for(unit_system)
    target_unit = getattr(unit_set, kind)
    return value.to(target_unit)


def format_quantity(
    value: Quantity,
    *,
    kind: QuantityKind,
    unit_system: UnitSystemLike,
    precision: int = 3,
) -> str:
    """Format quantity in the selected system with fixed precision.

    Args:
        value: Quantity to format.
        kind: Quantity kind (force/length/stress/area).
        unit_system: Desired unit system.
        precision: Decimal precision.

    Returns:
        Formatted scalar and unit label.
    """
    converted = convert_quantity(value, kind=kind, unit_system=unit_system)
    return f"{converted.magnitude:.{precision}f} {converted.units:~P}"


def infer_quantity_kind(value: Quantity) -> QuantityKind | None:
    """Infer quantity kind based on dimensional compatibility."""
    tests: tuple[tuple[QuantityKind, str], ...] = (
        ("moment", "N*m"),
        ("force", "N"),
        ("length", "m"),
        ("stress", "Pa"),
        ("area", "m^2"),
    )
    for kind, reference in tests:
        try:
            value.to(reference)
            return kind
        except DimensionalityError:
            continue
    return None


def format_quantity_auto(
    value: Quantity,
    *,
    unit_system: UnitSystemLike,
    precision: int = 3,
) -> str:
    """Format quantity by inferring the most suitable quantity kind.

    If no known engineering kind is inferred, returns compact units.
    """
    kind = infer_quantity_kind(value)
    if kind is None:
        compact = value.to_compact()
        return f"{compact.magnitude:.{precision}f} {compact.units:~P}"
    return format_quantity(value, kind=kind, unit_system=unit_system, precision=precision)


def to_quantity(value: Real | Quantity, unit: str) -> Quantity:
    """Convert numeric values to a Pint quantity.

    Args:
        value: Numeric scalar or existing Pint quantity.
        unit: Target unit string recognized by Pint.

    Returns:
        Quantity converted to ``unit``.
    """
    if isinstance(value, Quantity):
        return value.to(unit)
    return ureg.Quantity(value, unit)


def require_positive(value: Quantity, name: str) -> None:
    """Validate that a quantity is strictly positive.

    Args:
        value: Quantity to check.
        name: Human-readable variable name.

    Raises:
        ValueError: If ``value`` is not strictly positive.
    """
    if value.to_base_units().magnitude <= 0.0:
        raise ValueError(f"{name} must be positive. Received: {value:~P}")
