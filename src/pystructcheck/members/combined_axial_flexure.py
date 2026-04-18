"""Combined axial + flexure interaction checks (AISC Chapter H inspired)."""

from __future__ import annotations

from dataclasses import dataclass

from ..codes import AISC36016NSR10FCode, DesignCode
from ..results import VerificationResult
from ..units import Q_


def _safe_ratio(demand: Q_, strength: Q_, *, target_unit: str) -> float:
    if strength.to(target_unit).magnitude <= 0.0:
        return float("inf")
    return float((demand.to(target_unit) / strength.to(target_unit)).to_base_units().magnitude)


@dataclass(frozen=True, slots=True)
class CombinedAxialFlexureChecker:
    """Evaluate axial + flexural interaction using AISC H1-style equations.

    Interaction model:
    - If Pu/Pc <= threshold: Pu/(2Pc) + Mux/Mcx + Muy/Mcy <= 1.0
    - Else: Pu/Pc + (8/9) * (Mux/Mcx + Muy/Mcy) <= 1.0

    Where:
    - Pc = phi*Pn (compression design strength)
    - Mcx, Mcy = phi*Mn about major and minor axis
    """

    code: DesignCode = AISC36016NSR10FCode()
    low_axial_threshold: float = 0.20

    def verify(
        self,
        *,
        axial_demand: Q_,
        axial_strength: Q_,
        major_moment_demand: Q_,
        major_moment_strength: Q_,
        minor_moment_demand: Q_ | None = None,
        minor_moment_strength: Q_ | None = None,
        notes: list[str] | None = None,
    ) -> VerificationResult:
        """Verify combined axial/flexural interaction ratio.

        Args:
            axial_demand: Factored axial demand Pu.
            axial_strength: Factored compression strength phi*Pn.
            major_moment_demand: Factored major-axis bending demand Mu,x.
            major_moment_strength: Factored major-axis strength phi*Mn,x.
            minor_moment_demand: Optional minor-axis demand Mu,y.
            minor_moment_strength: Optional minor-axis strength phi*Mn,y.
            notes: Optional explanatory notes appended to the report.

        Returns:
            VerificationResult with governing interaction DCR.
        """
        pu = axial_demand.to("kN")
        pc = axial_strength.to("kN")
        mu_x = major_moment_demand.to("kN*m")
        mc_x = major_moment_strength.to("kN*m")

        if pu.magnitude < 0.0:
            raise ValueError("axial_demand must be non-negative.")
        if mu_x.magnitude < 0.0:
            raise ValueError("major_moment_demand must be non-negative.")

        mu_y = (minor_moment_demand.to("kN*m") if minor_moment_demand is not None else 0.0 * major_moment_demand.to("kN*m"))
        if mu_y.magnitude < 0.0:
            raise ValueError("minor_moment_demand must be non-negative.")

        if minor_moment_demand is not None and minor_moment_strength is None:
            raise ValueError("minor_moment_strength is required when minor_moment_demand is provided.")

        mc_y = minor_moment_strength.to("kN*m") if minor_moment_strength is not None else None

        ratio_p = _safe_ratio(pu, pc, target_unit="kN")
        ratio_mx = _safe_ratio(mu_x, mc_x, target_unit="kN*m")
        ratio_my = _safe_ratio(mu_y, mc_y, target_unit="kN*m") if mc_y is not None else 0.0

        sum_m = ratio_mx + ratio_my
        if ratio_p <= self.low_axial_threshold:
            interaction = (ratio_p / 2.0) + sum_m
            equation_label = "H1-1b style (low axial load)"
            component_p = ratio_p / 2.0
            scale_m = 1.0
        else:
            interaction = ratio_p + (8.0 / 9.0) * sum_m
            equation_label = "H1-1a style (moderate/high axial load)"
            component_p = ratio_p
            scale_m = 8.0 / 9.0

        contribution_map = {
            "Axial contribution": component_p,
            "Major flexure contribution": scale_m * ratio_mx,
            "Minor flexure contribution": scale_m * ratio_my,
        }
        governing_component = max(contribution_map.items(), key=lambda item: item[1])[0]

        design_strengths: dict[str, Q_] = {
            "Compression strength (phi*Pn)": pc,
            "Flexural strength major (phi*Mn,x)": mc_x,
        }
        if mc_y is not None:
            design_strengths["Flexural strength minor (phi*Mn,y)"] = mc_y

        report = [
            f"Code = {self.code.name}",
            "Combined axial-flexure interaction:",
            f"Pu = {pu:~P}",
            f"phi*Pn = {pc:~P}",
            f"Pu/(phi*Pn) = {ratio_p:.4f}",
            f"Mu,x = {mu_x:~P}",
            f"phi*Mn,x = {mc_x:~P}",
            f"Mu,x/(phi*Mn,x) = {ratio_mx:.4f}",
            f"Mu,y = {mu_y:~P}",
            f"Mu,y/(phi*Mn,y) = {ratio_my:.4f}" if mc_y is not None else "Mu,y not provided, minor-axis term = 0.0000",
            f"Interaction equation = {equation_label}",
            f"Interaction DCR = {interaction:.4f}",
            f"Governing interaction component = {governing_component}",
        ]

        if notes:
            report.extend(["Notes:", *[f"- {entry}" for entry in notes]])

        return VerificationResult(
            demand_capacity_ratio=interaction,
            limit_state_reached=f"Combined axial-flexure interaction ({governing_component})",
            step_by_step_report=report,
            design_strengths=design_strengths,
            demand=pu,
            code=self.code.name,
        )
