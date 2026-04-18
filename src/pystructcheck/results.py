"""Verification result data contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from pint.errors import DimensionalityError

from .units import (
    Q_,
    UnitSystem,
    UnitSystemLike,
    format_quantity_auto,
    infer_quantity_kind,
    parse_unit_system,
    secondary_unit_system,
    unit_set_for,
)


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Standard output for all verification checks.

    Attributes:
        demand_capacity_ratio: Demand/capacity ratio, where values <= 1.0 pass.
        limit_state_reached: Governing limit state description.
        step_by_step_report: Formula trace and key intermediate values.
        design_strengths: Factored design strengths by limit state.
        demand: Factored demand used for verification.
        code: Name of the normative code used in the check.
    """

    demand_capacity_ratio: float
    limit_state_reached: str
    step_by_step_report: list[str]
    design_strengths: Mapping[str, Q_]
    demand: Q_
    code: str

    def as_dict(
        self,
        *,
        unit_system: UnitSystemLike = UnitSystem.SI,
        include_alternate: bool = True,
    ) -> dict[str, Any]:
        """Return a serializable representation of the result.

        Args:
            unit_system: Primary report unit system.
            include_alternate: If True, include converted values in the alternate system.

        Returns:
            Dictionary payload with normalized scalar values.
        """
        primary = parse_unit_system(unit_system)
        alternate = secondary_unit_system(primary)

        def serialize_quantity(value: Q_, system: UnitSystem) -> dict[str, Any]:
            kind = infer_quantity_kind(value)
            if kind is None:
                compact = value.to_compact()
                return {
                    "value": compact.magnitude,
                    "unit": f"{compact.units:~P}",
                    "kind": "other",
                }

            target_unit = getattr(unit_set_for(system), kind)
            converted = value.to(target_unit)
            return {
                "value": converted.magnitude,
                "unit": target_unit,
                "kind": kind,
            }

        payload: dict[str, Any] = {
            "demand_capacity_ratio": self.demand_capacity_ratio,
            "limit_state_reached": self.limit_state_reached,
            "step_by_step_report": list(self.step_by_step_report),
            "design_strengths": {
                key: serialize_quantity(value, primary) for key, value in self.design_strengths.items()
            },
            "demand": serialize_quantity(self.demand, primary),
            "unit_system": primary.value,
            "code": self.code,
        }

        payload["demand_display"] = format_quantity_auto(self.demand, unit_system=primary, precision=6)

        # Legacy keys kept for backward compatibility with earlier API outputs.
        legacy_strengths: dict[str, float] = {}
        for key, value in self.design_strengths.items():
            try:
                legacy_strengths[key] = value.to("kN").magnitude
            except DimensionalityError:
                continue
        payload["design_strengths_kN"] = legacy_strengths

        try:
            payload["demand_kN"] = self.demand.to("kN").magnitude
        except DimensionalityError:
            payload["demand_kN"] = None

        if include_alternate:
            payload["design_strengths_alternate"] = {
                key: serialize_quantity(value, alternate) for key, value in self.design_strengths.items()
            }
            payload["demand_alternate"] = serialize_quantity(self.demand, alternate)
            payload["alternate_unit_system"] = alternate.value
            payload["demand_display_alternate"] = format_quantity_auto(
                self.demand,
                unit_system=alternate,
                precision=6,
            )

        return payload

    def summary_lines(
        self,
        *,
        unit_system: UnitSystemLike = UnitSystem.SI,
        include_alternate: bool = True,
        precision: int = 3,
    ) -> list[str]:
        """Build a concise human-readable summary with automatic conversions.

        Args:
            unit_system: Primary display unit system.
            include_alternate: If True, append alternate-system values in parentheses.
            precision: Numeric precision for displayed values.

        Returns:
            Ordered summary lines.
        """
        primary = parse_unit_system(unit_system)
        alternate = secondary_unit_system(primary)

        lines = [
            f"Code: {self.code}",
            f"Unit system: {primary.value}",
            f"Governing limit state: {self.limit_state_reached}",
            f"DCR: {self.demand_capacity_ratio:.{precision}f}",
        ]

        demand_text = format_quantity_auto(self.demand, unit_system=primary, precision=precision)
        if include_alternate:
            demand_text += (
                " ("
                + format_quantity_auto(self.demand, unit_system=alternate, precision=precision)
                + ")"
            )
        lines.append(f"Demand Vu: {demand_text}")

        lines.append("Design strengths phi*Rn:")
        for name, strength in self.design_strengths.items():
            strength_text = format_quantity_auto(strength, unit_system=primary, precision=precision)
            if include_alternate:
                strength_text += (
                    " ("
                    + format_quantity_auto(strength, unit_system=alternate, precision=precision)
                    + ")"
                )
            lines.append(f"  {name}: {strength_text}")

        return lines
