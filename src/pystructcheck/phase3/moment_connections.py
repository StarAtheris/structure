"""Moment connection checks scaffold (Phase 3)."""

from __future__ import annotations

from dataclasses import dataclass

from ..codes import AISC36016NSR10FCode, DesignCode
from ..results import VerificationResult
from ..units import Q_, require_positive, ureg


def _min_strength(strengths: dict[str, Q_]) -> tuple[str, Q_]:
    """Return governing minimum strength in moment units."""
    return min(strengths.items(), key=lambda item: item[1].to("newton*millimeter").magnitude)


@dataclass(frozen=True, slots=True)
class EndPlateConnection:
    """Input geometry for end-plate moment connections."""

    plate_thickness: Q_
    bolt_row_spacing: Q_
    lever_arm: Q_

    def __post_init__(self) -> None:
        plate_thickness = self.plate_thickness.to("mm")
        bolt_row_spacing = self.bolt_row_spacing.to("mm")
        lever_arm = self.lever_arm.to("mm")

        require_positive(plate_thickness, "connection.plate_thickness")
        require_positive(bolt_row_spacing, "connection.bolt_row_spacing")
        require_positive(lever_arm, "connection.lever_arm")

        object.__setattr__(self, "plate_thickness", plate_thickness)
        object.__setattr__(self, "bolt_row_spacing", bolt_row_spacing)
        object.__setattr__(self, "lever_arm", lever_arm)


@dataclass(frozen=True, slots=True)
class MomentConnectionChecker:
    """Simplified end-plate moment connection verification workflow.

    The checker evaluates two practical governing mechanisms:

    - T-stub strip yielding (plate-yield force couple)
    - Bolt-row prying equilibrium limit
    """

    code: DesignCode = AISC36016NSR10FCode()
    phi_plate_yield: float = 0.90

    def plate_yield_strength(
        self,
        connection: EndPlateConnection,
        *,
        plate_yield_strength: Q_,
    ) -> tuple[Q_, list[str]]:
        """Compute moment strength from strip-yield force couple.

        Simplified relationship:
            ``T_y = F_y * t_p * b_eff``
            ``M_n = T_y * z``
            ``phi M_n = phi_y * M_n``
        """
        fy = plate_yield_strength.to("MPa")
        require_positive(fy, "plate_yield_strength")

        ty = fy * connection.plate_thickness * connection.bolt_row_spacing
        mn = ty * connection.lever_arm
        phi_mn = (self.phi_plate_yield * mn).to("kN*m")

        report = [
            "End-plate strip yield mechanism:",
            f"Fy = {fy:~P}",
            f"Ty = Fy * tp * beff = {ty.to('kN'):~P}",
            f"Mn = Ty * z = {mn.to('kN*m'):~P}",
            f"phi*Mn = {self.phi_plate_yield:.2f} * Mn = {phi_mn:~P}",
        ]
        return phi_mn, report

    def prying_strength(
        self,
        connection: EndPlateConnection,
        *,
        plate_ultimate_strength: Q_,
    ) -> tuple[Q_, list[str]]:
        """Compute moment strength from simplified prying equilibrium.

        Simplified relationship:
            ``T_n = 0.60 * F_u * t_p * b_eff``
            ``M_n = T_n * z``
            ``phi M_n = phi_b * M_n``
        """
        fu = plate_ultimate_strength.to("MPa")
        require_positive(fu, "plate_ultimate_strength")

        tn = 0.60 * fu * connection.plate_thickness * connection.bolt_row_spacing
        mn = tn * connection.lever_arm
        phi_mn = (self.code.phi_bearing * mn).to("kN*m")

        report = [
            "Bolt-row prying equilibrium mechanism:",
            f"Fu = {fu:~P}",
            f"Tn = 0.60 * Fu * tp * beff = {tn.to('kN'):~P}",
            f"Mn = Tn * z = {mn.to('kN*m'):~P}",
            f"phi*Mn = {self.code.phi_bearing:.2f} * Mn = {phi_mn:~P}",
        ]
        return phi_mn, report

    def verify(
        self,
        *,
        connection: EndPlateConnection,
        moment_demand: Q_,
        plate_yield_strength: Q_ | None = None,
        plate_ultimate_strength: Q_ | None = None,
    ) -> VerificationResult:
        """Verify end-plate moment connection by governing mechanism.

        Args:
            connection: End-plate geometry data.
            moment_demand: Factored demand ``M_u``.
            plate_yield_strength: Optional ``F_y`` override. Defaults to 250 MPa.
            plate_ultimate_strength: Optional ``F_u`` override. Defaults to 400 MPa.
        """
        demand = moment_demand.to("kN*m")
        if demand.magnitude < 0.0:
            raise ValueError("moment_demand must be non-negative.")

        fy = plate_yield_strength if plate_yield_strength is not None else 250.0 * ureg.MPa
        fu = plate_ultimate_strength if plate_ultimate_strength is not None else 400.0 * ureg.MPa

        phi_yield, report_yield = self.plate_yield_strength(connection, plate_yield_strength=fy)
        phi_prying, report_prying = self.prying_strength(connection, plate_ultimate_strength=fu)

        design_strengths = {
            "End-plate strip yield": phi_yield,
            "Bolt-row prying equilibrium": phi_prying,
        }

        limit_state, governing_strength = _min_strength(design_strengths)
        if governing_strength.to("newton*millimeter").magnitude <= 0.0:
            dcr = float("inf")
        else:
            dcr = float((demand / governing_strength).to_base_units().magnitude)

        step_by_step_report = [
            f"Code = {self.code.name}",
            f"Demand Mu = {demand:~P}",
            *report_yield,
            *report_prying,
            f"Governing limit state = {limit_state}",
            f"Governing phi*Mn = {governing_strength:~P}",
            f"DCR = Mu / phi*Mn = {dcr:.4f}",
        ]

        return VerificationResult(
            demand_capacity_ratio=dcr,
            limit_state_reached=limit_state,
            step_by_step_report=step_by_step_report,
            design_strengths=design_strengths,
            demand=demand,
            code=self.code.name,
        )
