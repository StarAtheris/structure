"""Compression member checks (AISC Chapter E)."""

from __future__ import annotations

from dataclasses import dataclass
from math import pi, sqrt

from ..codes import AISC36016NSR10FCode, DesignCode
from ..models import SteelMaterialModel
from ..results import VerificationResult
from ..units import Q_, require_positive


def _min_strength(strengths: dict[str, Q_]) -> tuple[str, Q_]:
    return min(strengths.items(), key=lambda item: item[1].to("newton").magnitude)


@dataclass(frozen=True, slots=True)
class CompressionMember:
    """Compression member geometric parameters for buckling checks.

    Attributes:
        area: Gross cross-sectional area.
        k_length: Effective buckling length ``K*L``.
        radius_of_gyration: Radius of gyration ``r``.
    """

    area: Q_
    k_length: Q_
    radius_of_gyration: Q_

    def __post_init__(self) -> None:
        area = self.area.to("mm^2")
        k_length = self.k_length.to("mm")
        radius_of_gyration = self.radius_of_gyration.to("mm")

        require_positive(area, "compression_member.area")
        require_positive(k_length, "compression_member.k_length")
        require_positive(radius_of_gyration, "compression_member.radius_of_gyration")

        object.__setattr__(self, "area", area)
        object.__setattr__(self, "k_length", k_length)
        object.__setattr__(self, "radius_of_gyration", radius_of_gyration)

    @property
    def slenderness_ratio(self) -> float:
        """Return slenderness ratio ``KL/r``."""
        return float((self.k_length / self.radius_of_gyration).to_base_units().magnitude)


@dataclass(frozen=True, slots=True)
class CompressionMemberChecker:
    """Compression member buckling checks.

    Engineering references:
        - AISC 360-16 Chapter E, Eq. E3-2 and E3-3.
        - Euler elastic buckling stress with inelastic transition.
    """

    code: DesignCode = AISC36016NSR10FCode()
    phi_compression: float = 0.90

    def elastic_buckling_stress(self, member: CompressionMember, material: SteelMaterialModel) -> tuple[Q_, list[str]]:
        """Compute Euler elastic buckling stress ``F_e``.

        Formula:
            ``F_e = pi^2 * E / (KL/r)^2``
        """
        slenderness = member.slenderness_ratio
        fe = (pi**2 * material.elastic_modulus / (slenderness**2)).to("MPa")
        report = [
            "Elastic buckling stress (Euler):",
            f"KL/r = {slenderness:.3f}",
            f"Fe = pi^2*E/(KL/r)^2 = {fe:~P}",
        ]
        return fe, report

    def critical_stress(self, member: CompressionMember, material: SteelMaterialModel) -> tuple[Q_, str, list[str]]:
        """Compute AISC critical buckling stress ``F_cr``.

        Decision rule:
            - Inelastic branch (Eq. E3-2) if ``Fy/Fe <= 2.25``.
            - Elastic branch (Eq. E3-3) otherwise.
        """
        fe, report_fe = self.elastic_buckling_stress(member, material)
        fy_over_fe = float((material.fy / fe).to_base_units().magnitude)

        if fy_over_fe <= 2.25:
            fcr = (0.658 ** fy_over_fe) * material.fy
            mode = "Inelastic buckling (E3-2)"
            mode_formula = "Fcr = 0.658^(Fy/Fe) * Fy"
        else:
            fcr = 0.877 * fe
            mode = "Elastic buckling (E3-3)"
            mode_formula = "Fcr = 0.877 * Fe"

        report = [
            *report_fe,
            f"Fy/Fe = {fy_over_fe:.4f}",
            f"Selected branch: {mode}",
            mode_formula,
            f"Fcr = {fcr.to('MPa'):~P}",
        ]
        return fcr.to("MPa"), mode, report

    def nominal_compression_strength(
        self,
        member: CompressionMember,
        material: SteelMaterialModel,
    ) -> tuple[Q_, str, list[str]]:
        """Compute factored compression strength ``phi*Pn``.

        Formula:
            ``Pn = Fcr * Ag``
            ``phi*Pn = phi_c * Pn``
        """
        fcr, mode, report_fcr = self.critical_stress(member, material)
        pn = (fcr * member.area).to("kN")
        phi_pn = (self.phi_compression * pn).to("kN")

        report = [
            *report_fcr,
            "Nominal compression strength:",
            f"Ag = {member.area:~P}",
            f"Pn = Fcr*Ag = {pn:~P}",
            f"phi*Pn = {self.phi_compression:.2f}*Pn = {phi_pn:~P}",
        ]
        return phi_pn, mode, report

    def verify(
        self,
        *,
        member: CompressionMember,
        material: SteelMaterialModel,
        axial_demand: Q_,
    ) -> VerificationResult:
        """Verify compression member strength.

        Args:
            member: Compression member geometry.
            material: Steel material definition.
            axial_demand: Factored compression demand ``P_u``.

        Returns:
            Standardized verification result.
        """
        demand = axial_demand.to("kN")
        if demand.magnitude < 0.0:
            raise ValueError("axial_demand must be non-negative.")

        phi_pn, mode, report = self.nominal_compression_strength(member, material)
        strengths = {"Compression strength (phi*Pn)": phi_pn}
        limit_state, governing_strength = _min_strength(strengths)

        if governing_strength.to("newton").magnitude <= 0.0:
            dcr = float("inf")
        else:
            dcr = float((demand / governing_strength).to_base_units().magnitude)

        full_report = [
            f"Code = {self.code.name}",
            f"Demand Pu = {demand:~P}",
            *report,
            f"Governing mode = {mode}",
            f"Governing phi*Pn = {governing_strength:~P}",
            f"DCR = Pu / phi*Pn = {dcr:.4f}",
        ]

        return VerificationResult(
            demand_capacity_ratio=dcr,
            limit_state_reached=f"{limit_state} - {mode}",
            step_by_step_report=full_report,
            design_strengths=strengths,
            demand=demand,
            code=self.code.name,
        )
