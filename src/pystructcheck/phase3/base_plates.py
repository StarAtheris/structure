"""Column base plate checks scaffold (Phase 3)."""

from __future__ import annotations

from dataclasses import dataclass
from math import pi

from ..codes import AISC36016NSR10FCode, DesignCode
from ..results import VerificationResult
from ..units import Q_, require_positive, ureg


def _safe_ratio(demand: Q_, strength: Q_, *, target_unit: str) -> float:
    if strength.to(target_unit).magnitude <= 0.0:
        return float("inf")
    return float((demand.to(target_unit) / strength.to(target_unit)).to_base_units().magnitude)


@dataclass(frozen=True, slots=True)
class ColumnBasePlate:
    """Input data for base plate and anchor design checks."""

    plate_width: Q_
    plate_length: Q_
    plate_thickness: Q_
    anchor_diameter: Q_

    def __post_init__(self) -> None:
        plate_width = self.plate_width.to("mm")
        plate_length = self.plate_length.to("mm")
        plate_thickness = self.plate_thickness.to("mm")
        anchor_diameter = self.anchor_diameter.to("mm")

        require_positive(plate_width, "base_plate.plate_width")
        require_positive(plate_length, "base_plate.plate_length")
        require_positive(plate_thickness, "base_plate.plate_thickness")
        require_positive(anchor_diameter, "base_plate.anchor_diameter")

        object.__setattr__(self, "plate_width", plate_width)
        object.__setattr__(self, "plate_length", plate_length)
        object.__setattr__(self, "plate_thickness", plate_thickness)
        object.__setattr__(self, "anchor_diameter", anchor_diameter)

    @property
    def area(self) -> Q_:
        """Return gross bearing area for concrete compression checks."""
        return (self.plate_width * self.plate_length).to("mm^2")

    @property
    def anchor_area(self) -> Q_:
        """Return gross anchor area using anchor diameter."""
        return (pi * self.anchor_diameter**2 / 4.0).to("mm^2")


@dataclass(frozen=True, slots=True)
class BasePlateChecker:
    """Simplified base plate and anchor verification workflow."""

    code: DesignCode = AISC36016NSR10FCode()
    phi_plate_flexure: float = 0.90

    def concrete_bearing_strength(
        self,
        base_plate: ColumnBasePlate,
        *,
        concrete_strength: Q_,
    ) -> tuple[Q_, list[str]]:
        """Compute concrete bearing design strength.

        Simplified relationship:
            ``R_n = 0.85 * f'c * A1``
            ``phi R_n = phi_b * R_n``
        """
        fc = concrete_strength.to("MPa")
        require_positive(fc, "concrete_strength")

        rn = 0.85 * fc * base_plate.area
        phi_rn = (self.code.phi_bearing * rn).to("kN")
        report = [
            "Concrete bearing under base plate:",
            f"f'c = {fc:~P}",
            f"A1 = B * N = {base_plate.area:~P}",
            f"Rn = 0.85 * f'c * A1 = {rn.to('kN'):~P}",
            f"phi*Rn = {self.code.phi_bearing:.2f} * Rn = {phi_rn:~P}",
        ]
        return phi_rn, report

    def anchor_shear_strength(
        self,
        base_plate: ColumnBasePlate,
        *,
        anchor_ultimate_strength: Q_,
        number_of_anchors: int,
    ) -> tuple[Q_, list[str]]:
        """Compute anchor-group shear strength by bolt-shear analog."""
        fu_anchor = anchor_ultimate_strength.to("MPa")
        require_positive(fu_anchor, "anchor_ultimate_strength")
        if number_of_anchors <= 0:
            raise ValueError("number_of_anchors must be >= 1.")

        rn_per_anchor = 0.60 * fu_anchor * base_plate.anchor_area
        rn_total = rn_per_anchor * number_of_anchors
        phi_rn = (self.code.phi_bolt_shear * rn_total).to("kN")
        report = [
            "Anchor shear strength (bolt-shear analog):",
            f"Fu,anchor = {fu_anchor:~P}",
            f"Ab,anchor = {base_plate.anchor_area:~P}",
            f"Rn per anchor = 0.60 * Fu * Ab = {rn_per_anchor.to('kN'):~P}",
            f"Rn total = Rn per anchor * n = {rn_total.to('kN'):~P}",
            f"phi*Rn = {self.code.phi_bolt_shear:.2f} * Rn = {phi_rn:~P}",
        ]
        return phi_rn, report

    def anchor_moment_strength(
        self,
        base_plate: ColumnBasePlate,
        *,
        anchor_ultimate_strength: Q_,
        number_of_anchors: int,
        anchor_lever_arm: Q_ | None,
    ) -> tuple[Q_, list[str]]:
        """Compute anchor-couple moment strength for overturning."""
        fu_anchor = anchor_ultimate_strength.to("MPa")
        require_positive(fu_anchor, "anchor_ultimate_strength")
        if number_of_anchors <= 0:
            raise ValueError("number_of_anchors must be >= 1.")

        lever_arm = anchor_lever_arm.to("mm") if anchor_lever_arm is not None else (0.80 * base_plate.plate_length)
        require_positive(lever_arm, "anchor_lever_arm")

        tension_anchors = max(1, number_of_anchors // 2)
        rn_tension = 0.75 * fu_anchor * base_plate.anchor_area * tension_anchors
        phi_tension = (self.code.phi_bolt_shear * rn_tension).to("kN")
        phi_mn = (phi_tension * lever_arm).to("kN*m")
        report = [
            "Anchor-couple moment strength:",
            f"Tension anchors = {tension_anchors}",
            f"phi*Tn,total = {phi_tension:~P}",
            f"Lever arm z = {lever_arm:~P}",
            f"phi*Mn,anchor = phi*Tn,total * z = {phi_mn:~P}",
        ]
        return phi_mn, report

    def plate_flexural_strength(
        self,
        base_plate: ColumnBasePlate,
        *,
        plate_yield_strength: Q_,
        anchor_lever_arm: Q_ | None,
    ) -> tuple[Q_, list[str]]:
        """Compute base-plate strip flexural strength by force-couple model."""
        fy = plate_yield_strength.to("MPa")
        require_positive(fy, "plate_yield_strength")

        lever_arm = anchor_lever_arm.to("mm") if anchor_lever_arm is not None else (0.80 * base_plate.plate_length)
        require_positive(lever_arm, "anchor_lever_arm")

        yield_force = fy * base_plate.plate_thickness * base_plate.plate_width
        mn = yield_force * lever_arm
        phi_mn = (self.phi_plate_flexure * mn).to("kN*m")
        report = [
            "Base-plate strip flexural strength:",
            f"Fy = {fy:~P}",
            f"Ty = Fy * tp * B = {yield_force.to('kN'):~P}",
            f"Mn = Ty * z = {mn.to('kN*m'):~P}",
            f"phi*Mn = {self.phi_plate_flexure:.2f} * Mn = {phi_mn:~P}",
        ]
        return phi_mn, report

    def verify(
        self,
        *,
        base_plate: ColumnBasePlate,
        axial_demand: Q_,
        moment_demand: Q_,
        shear_demand: Q_,
        concrete_strength: Q_ | None = None,
        anchor_ultimate_strength: Q_ | None = None,
        plate_yield_strength: Q_ | None = None,
        number_of_anchors: int = 4,
        anchor_lever_arm: Q_ | None = None,
    ) -> VerificationResult:
        """Verify base plate and anchors by force and moment interaction envelope."""
        pu = axial_demand.to("kN")
        mu = moment_demand.to("kN*m")
        vu = shear_demand.to("kN")

        if pu.magnitude < 0.0:
            raise ValueError("axial_demand must be non-negative.")
        if mu.magnitude < 0.0:
            raise ValueError("moment_demand must be non-negative.")
        if vu.magnitude < 0.0:
            raise ValueError("shear_demand must be non-negative.")

        fc = concrete_strength if concrete_strength is not None else 28.0 * ureg.MPa
        fu_anchor = anchor_ultimate_strength if anchor_ultimate_strength is not None else 400.0 * ureg.MPa
        fy_plate = plate_yield_strength if plate_yield_strength is not None else 250.0 * ureg.MPa

        phi_concrete, report_concrete = self.concrete_bearing_strength(
            base_plate,
            concrete_strength=fc,
        )
        phi_anchor_shear, report_anchor_shear = self.anchor_shear_strength(
            base_plate,
            anchor_ultimate_strength=fu_anchor,
            number_of_anchors=number_of_anchors,
        )
        phi_anchor_moment, report_anchor_moment = self.anchor_moment_strength(
            base_plate,
            anchor_ultimate_strength=fu_anchor,
            number_of_anchors=number_of_anchors,
            anchor_lever_arm=anchor_lever_arm,
        )
        phi_plate_moment, report_plate_moment = self.plate_flexural_strength(
            base_plate,
            plate_yield_strength=fy_plate,
            anchor_lever_arm=anchor_lever_arm,
        )

        phi_moment = (
            phi_anchor_moment
            if phi_anchor_moment.to("newton*millimeter").magnitude <= phi_plate_moment.to("newton*millimeter").magnitude
            else phi_plate_moment
        )

        ratio_axial = _safe_ratio(pu, phi_concrete, target_unit="kN")
        ratio_shear = _safe_ratio(vu, phi_anchor_shear, target_unit="kN")
        ratio_moment = _safe_ratio(mu, phi_moment, target_unit="kN*m")

        contributions = {
            "Concrete bearing compression": ratio_axial,
            "Anchor shear": ratio_shear,
            "Base-plate moment": ratio_moment,
        }
        governing_limit = max(contributions.items(), key=lambda item: item[1])[0]
        dcr = contributions[governing_limit]

        design_strengths = {
            "Concrete bearing": phi_concrete,
            "Anchor shear": phi_anchor_shear,
            "Anchor moment": phi_anchor_moment,
            "Base-plate flexural moment": phi_plate_moment,
            "Governing moment strength": phi_moment,
        }

        if governing_limit == "Concrete bearing compression":
            demand_for_result = pu
        elif governing_limit == "Anchor shear":
            demand_for_result = vu
        else:
            demand_for_result = mu

        step_by_step_report = [
            f"Code = {self.code.name}",
            f"Demand Pu = {pu:~P}",
            f"Demand Vu = {vu:~P}",
            f"Demand Mu = {mu:~P}",
            *report_concrete,
            *report_anchor_shear,
            *report_anchor_moment,
            *report_plate_moment,
            f"Moment strength used = min(anchor, plate) = {phi_moment:~P}",
            f"Axial ratio = Pu / phi*Pn = {ratio_axial:.4f}",
            f"Shear ratio = Vu / phi*Vn = {ratio_shear:.4f}",
            f"Moment ratio = Mu / phi*Mn = {ratio_moment:.4f}",
            f"Governing limit state = {governing_limit}",
            f"DCR = {dcr:.4f}",
        ]

        return VerificationResult(
            demand_capacity_ratio=dcr,
            limit_state_reached=governing_limit,
            step_by_step_report=step_by_step_report,
            design_strengths=design_strengths,
            demand=demand_for_result,
            code=self.code.name,
        )
