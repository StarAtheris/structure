"""Tension member resistance checks (AISC Chapter D)."""

from __future__ import annotations

from dataclasses import dataclass

from ..codes import AISC36016NSR10FCode, DesignCode
from ..models import SteelMaterialModel
from ..results import VerificationResult
from ..units import Q_, require_positive, ureg


def _min_strength(strengths: dict[str, Q_]) -> tuple[str, Q_]:
    return min(strengths.items(), key=lambda item: item[1].to("newton").magnitude)


@dataclass(frozen=True, slots=True)
class TensionMember:
    """Tension member geometry inputs.

    Attributes:
        gross_area: Gross area ``A_g``.
        net_area: Net area ``A_n``.
        effective_net_factor: Shear lag factor ``U`` for effective net area.
    """

    gross_area: Q_
    net_area: Q_
    effective_net_factor: float = 1.0

    def __post_init__(self) -> None:
        gross_area = self.gross_area.to("mm^2")
        net_area = self.net_area.to("mm^2")
        require_positive(gross_area, "tension_member.gross_area")
        require_positive(net_area, "tension_member.net_area")
        if self.effective_net_factor <= 0.0 or self.effective_net_factor > 1.0:
            raise ValueError("effective_net_factor must be in (0, 1].")

        object.__setattr__(self, "gross_area", gross_area)
        object.__setattr__(self, "net_area", net_area)

    @property
    def effective_net_area(self) -> Q_:
        """Return effective net area ``A_e = U * A_n``."""
        return (self.effective_net_factor * self.net_area).to("mm^2")


@dataclass(frozen=True, slots=True)
class TensionMemberChecker:
    """Stateless checker for tension member limit states."""

    code: DesignCode = AISC36016NSR10FCode()
    phi_yield: float = 0.90
    phi_rupture: float = 0.75

    def gross_yield_strength(self, member: TensionMember, material: SteelMaterialModel) -> tuple[Q_, list[str]]:
        """Compute yielding of gross section.

        AISC reference:
            Chapter D: ``phi_t * F_y * A_g``
        """
        rn = material.fy * member.gross_area
        phi_rn = (self.phi_yield * rn).to("kN")
        report = [
            "Tension yielding (gross section):",
            f"Ag = {member.gross_area:~P}",
            f"Rn = Fy*Ag = {rn.to('kN'):~P}",
            f"phi*Rn = {self.phi_yield:.2f}*Rn = {phi_rn:~P}",
        ]
        return phi_rn, report

    def net_rupture_strength(self, member: TensionMember, material: SteelMaterialModel) -> tuple[Q_, list[str]]:
        """Compute fracture rupture at effective net section.

        AISC reference:
            Chapter D: ``phi_t * F_u * A_e`` where ``A_e = U * A_n``.
        """
        rn = material.fu * member.effective_net_area
        phi_rn = (self.phi_rupture * rn).to("kN")
        report = [
            "Tension rupture (effective net section):",
            f"An = {member.net_area:~P}",
            f"Ae = U*An = {member.effective_net_area:~P}",
            f"Rn = Fu*Ae = {rn.to('kN'):~P}",
            f"phi*Rn = {self.phi_rupture:.2f}*Rn = {phi_rn:~P}",
        ]
        return phi_rn, report

    def verify(
        self,
        *,
        member: TensionMember,
        material: SteelMaterialModel,
        tensile_demand: Q_,
    ) -> VerificationResult:
        """Verify tension member by gross yielding and net rupture.

        Args:
            member: Tension member geometry.
            material: Steel material model.
            tensile_demand: Factored axial tension demand.

        Returns:
            Standardized verification result.
        """
        demand = tensile_demand.to("kN")
        if demand.magnitude < 0.0:
            raise ValueError("tensile_demand must be non-negative.")

        phi_yield, report_yield = self.gross_yield_strength(member, material)
        phi_rupture, report_rupture = self.net_rupture_strength(member, material)

        strengths = {
            "Tension yielding (gross)": phi_yield,
            "Tension rupture (net)": phi_rupture,
        }
        limit_state, governing_strength = _min_strength(strengths)

        if governing_strength.to("newton").magnitude <= 0.0:
            dcr = float("inf")
        else:
            dcr = float((demand / governing_strength).to_base_units().magnitude)

        report = [
            f"Code = {self.code.name}",
            f"Demand Tu = {demand:~P}",
            *report_yield,
            *report_rupture,
            f"Governing limit state = {limit_state}",
            f"Governing phi*Rn = {governing_strength.to('kN'):~P}",
            f"DCR = Tu / phi*Rn = {dcr:.4f}",
        ]

        return VerificationResult(
            demand_capacity_ratio=dcr,
            limit_state_reached=limit_state,
            step_by_step_report=report,
            design_strengths=strengths,
            demand=demand,
            code=self.code.name,
        )
