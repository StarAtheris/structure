"""Flexure and shear member checks by section family (AISC Chapter F/G)."""

from __future__ import annotations

from dataclasses import dataclass
from math import pi, sqrt

from ..codes import AISC36016NSR10FCode, DesignCode
from ..models import SteelMaterialModel
from ..results import VerificationResult
from ..units import Q_, require_positive, ureg


def _max_ratio(candidates: dict[str, float]) -> tuple[str, float]:
    return max(candidates.items(), key=lambda item: item[1])


def _clamp(value: float, *, min_value: float, max_value: float) -> float:
    return max(min_value, min(value, max_value))


def _family_alias(raw_family: str) -> str:
    normalized = raw_family.strip().upper()
    if normalized in {"W", "M", "S", "HP", "I", "IPE", "HE", "WS"}:
        return "W"
    if normalized in {"C", "MC", "U", "PHR"}:
        return "C"
    if normalized in {"L", "2L"}:
        return "L"
    raise ValueError(
        "Unsupported section_family for flexure checks. "
        "Use W/C/L or compatible aliases (I/IPE/HE/WS, U/MC/PHR, 2L)."
    )


@dataclass(frozen=True, slots=True)
class FlexureShearMember:
    """Input container for flexure/shear checks.

    Attributes:
        section_family: Section family identifier (W, C, L).
        section_axis: Governing bending axis (major or minor).
        plastic_modulus: Plastic section modulus ``Zx``.
        elastic_section_modulus: Elastic section modulus ``Sx``.
        radius_of_gyration_y: Radius of gyration about minor axis ``ry``.
        unbraced_length: Unbraced length for lateral torsional buckling ``Lb``.
        web_area: Effective web shear area ``Aw``.
        r_ts: Effective radius ``r_ts`` for detailed Lr estimation.
        torsional_constant: Torsional constant ``J``.
        ho_distance: Distance between flange centroids ``h_o``.
        c_warping: Warping coefficient ``c`` in AISC Lr expression.
        c_b: LTB moment gradient modifier ``Cb``.
        flange_slenderness: Flange slenderness ratio for local buckling checks.
        web_slenderness: Web slenderness ratio ``h/tw`` for shear buckling.
    """

    plastic_modulus: Q_
    elastic_section_modulus: Q_
    radius_of_gyration_y: Q_
    unbraced_length: Q_
    web_area: Q_
    section_family: str = "W"
    section_axis: str = "major"
    r_ts: Q_ | None = None
    torsional_constant: Q_ | None = None
    ho_distance: Q_ | None = None
    c_warping: float = 1.0
    c_b: float = 1.0
    flange_slenderness: float | None = None
    web_slenderness: float | None = None

    def __post_init__(self) -> None:
        section_family = _family_alias(self.section_family)
        section_axis = self.section_axis.strip().lower()

        plastic_modulus = self.plastic_modulus.to("mm^3")
        elastic_section_modulus = self.elastic_section_modulus.to("mm^3")
        radius_of_gyration_y = self.radius_of_gyration_y.to("mm")
        unbraced_length = self.unbraced_length.to("mm")
        web_area = self.web_area.to("mm^2")

        r_ts = self.r_ts.to("mm") if self.r_ts is not None else None
        torsional_constant = self.torsional_constant.to("mm^4") if self.torsional_constant is not None else None
        ho_distance = self.ho_distance.to("mm") if self.ho_distance is not None else None

        require_positive(plastic_modulus, "flexure_member.plastic_modulus")
        require_positive(elastic_section_modulus, "flexure_member.elastic_section_modulus")
        require_positive(radius_of_gyration_y, "flexure_member.radius_of_gyration_y")
        require_positive(unbraced_length, "flexure_member.unbraced_length")
        require_positive(web_area, "flexure_member.web_area")

        if r_ts is not None:
            require_positive(r_ts, "flexure_member.r_ts")
        if torsional_constant is not None:
            require_positive(torsional_constant, "flexure_member.torsional_constant")
        if ho_distance is not None:
            require_positive(ho_distance, "flexure_member.ho_distance")

        if self.c_b <= 0.0:
            raise ValueError("c_b must be positive.")
        if self.c_warping <= 0.0:
            raise ValueError("c_warping must be positive.")
        if section_axis not in {"major", "minor"}:
            raise ValueError("section_axis must be 'major' or 'minor'.")
        if self.flange_slenderness is not None and self.flange_slenderness <= 0.0:
            raise ValueError("flange_slenderness must be positive when provided.")
        if self.web_slenderness is not None and self.web_slenderness <= 0.0:
            raise ValueError("web_slenderness must be positive when provided.")

        object.__setattr__(self, "section_family", section_family)
        object.__setattr__(self, "section_axis", section_axis)
        object.__setattr__(self, "plastic_modulus", plastic_modulus)
        object.__setattr__(self, "elastic_section_modulus", elastic_section_modulus)
        object.__setattr__(self, "radius_of_gyration_y", radius_of_gyration_y)
        object.__setattr__(self, "unbraced_length", unbraced_length)
        object.__setattr__(self, "web_area", web_area)
        object.__setattr__(self, "r_ts", r_ts)
        object.__setattr__(self, "torsional_constant", torsional_constant)
        object.__setattr__(self, "ho_distance", ho_distance)


@dataclass(frozen=True, slots=True)
class FlexureShearChecker:
    """Flexure and shear checker with family-specific compactness and LTB limits.

    Engineering references:
        - AISC 360-16 Chapter F: compactness and lateral torsional buckling.
        - AISC 360-16 Chapter G: web shear coefficient ``Cv`` behavior.

    Notes:
        This implementation uses explicit family-dependent limit states for W/C/L
        members and supports detailed ``Lr`` estimation when ``r_ts``, ``J`` and
        ``h_o`` are available.
    """

    code: DesignCode = AISC36016NSR10FCode()
    phi_flexure: float = 0.90
    phi_shear: float = 1.00

    def _root_ef(self, material: SteelMaterialModel) -> float:
        return sqrt((material.elastic_modulus / material.fy).to_base_units().magnitude)

    def _local_buckling_limits(self, member: FlexureShearMember, material: SteelMaterialModel) -> dict[str, float | None]:
        root_ef = self._root_ef(material)
        if member.section_family in {"W", "C"}:
            return {
                "lambda_pf": 0.38 * root_ef,
                "lambda_rf": 1.00 * root_ef,
                "lambda_pw": 3.76 * root_ef,
                "lambda_rw": 5.70 * root_ef,
            }
        return {
            "lambda_pf": 0.54 * root_ef,
            "lambda_rf": 0.91 * root_ef,
            "lambda_pw": None,
            "lambda_rw": None,
        }

    def _ltb_limit_lengths(self, member: FlexureShearMember, material: SteelMaterialModel) -> tuple[Q_, Q_, list[str]]:
        root_ef = self._root_ef(material)
        lp_factor = {"W": 1.76, "C": 1.76, "L": 1.45}[member.section_family]
        lp = (lp_factor * member.radius_of_gyration_y * root_ef).to("mm")

        report = [
            "LTB limit lengths:",
            f"Section family = {member.section_family}",
            f"Lp = {lp:~P}",
        ]

        if (
            member.section_family in {"W", "C"}
            and member.r_ts is not None
            and member.torsional_constant is not None
            and member.ho_distance is not None
        ):
            term_1 = (
                member.torsional_constant
                * member.c_warping
                / (member.elastic_section_modulus * member.ho_distance)
            ).to_base_units().magnitude
            fy_over_e = (0.7 * material.fy / material.elastic_modulus).to_base_units().magnitude
            lr = (
                1.95
                * member.r_ts
                * (material.elastic_modulus / (0.7 * material.fy))
                * sqrt(term_1 + sqrt(term_1**2 + 6.76 * fy_over_e**2))
            ).to("mm")
            report.append("Lr computed with detailed AISC expression (using r_ts, J, h_o).")
            report.append(f"Lr = {lr:~P}")
            return lp, lr, report

        lr_factor = {"W": 1.95, "C": 1.80, "L": 1.60}[member.section_family]
        lr = (lr_factor * lp).to("mm")
        report.append("Lr computed with family fallback factor (limited section properties).")
        report.append(f"Lr = {lr:~P}")
        return lp, lr, report

    def _reduction_factor(self, slenderness: float, *, lambda_p: float, lambda_r: float, floor: float) -> tuple[float, str]:
        if slenderness <= lambda_p:
            return 1.0, "Compact"
        if slenderness < lambda_r:
            ratio = (slenderness - lambda_p) / (lambda_r - lambda_p)
            return 1.0 - (1.0 - floor) * ratio, "Noncompact"
        return max(floor * 0.5, lambda_r / slenderness), "Slender"

    def plastic_moment_capacity(self, member: FlexureShearMember, material: SteelMaterialModel) -> tuple[Q_, list[str]]:
        """Compute plastic flexural capacity ``M_p = Fy * Zx``."""
        mp = (material.fy * member.plastic_modulus).to("kN*m")
        report = [
            "Plastic flexural capacity:",
            f"Zx = {member.plastic_modulus:~P}",
            f"Mp = Fy*Zx = {mp:~P}",
        ]
        return mp, report

    def ltb_moment_capacity(self, member: FlexureShearMember, material: SteelMaterialModel) -> tuple[Q_, list[str]]:
        """Compute LTB-limited moment capacity using family-dependent limits.

        Piecewise form:
            - If ``Lb <= Lp``: plastic moment capacity.
            - If ``Lp < Lb <= Lr``: inelastic interpolation between ``Mp`` and ``0.7FySx``.
            - If ``Lb > Lr``: elastic LTB stress branch.
        """
        mp, report_mp = self.plastic_moment_capacity(member, material)
        lp, lr, report_limits = self._ltb_limit_lengths(member, material)
        lb = member.unbraced_length.to("mm")
        mr = (0.7 * material.fy * member.elastic_section_modulus).to("kN*m")

        if lb.magnitude <= lp.magnitude:
            mn_ltb = mp
            report_ltb = [
                *report_mp,
                *report_limits,
                "Lateral torsional buckling check:",
                f"Lb = {lb:~P}",
                "Branch: Lb <= Lp, no LTB reduction",
                f"Mn_ltb = {mn_ltb:~P}",
            ]
            return mn_ltb, report_ltb

        if lb.magnitude <= lr.magnitude:
            interpolation = (lb - lp) / (lr - lp)
            mn_inelastic = member.c_b * (mp - (mp - mr) * interpolation)
            mn_ltb = _clamp(
                mn_inelastic.to("kN*m").magnitude,
                min_value=mr.to("kN*m").magnitude * 0.5,
                max_value=mp.to("kN*m").magnitude,
            ) * ureg("kN*m")
            report_ltb = [
                *report_mp,
                *report_limits,
                "Lateral torsional buckling check:",
                f"Lb = {lb:~P}",
                "Branch: Inelastic LTB (Lp < Lb <= Lr)",
                f"Mr = 0.7*Fy*Sx = {mr:~P}",
                f"Cb = {member.c_b:.3f}",
                f"Mn_ltb = Cb*(Mp - (Mp-Mr)*(Lb-Lp)/(Lr-Lp)) = {mn_ltb:~P}",
            ]
            return mn_ltb, report_ltb

        controlling_radius = member.r_ts if member.r_ts is not None else member.radius_of_gyration_y
        slenderness = (lb / controlling_radius).to_base_units().magnitude
        fcr = (member.c_b * pi**2 * material.elastic_modulus / (slenderness**2)).to("MPa")
        mn_euler = (fcr * member.elastic_section_modulus).to("kN*m")
        mn_ltb = mp if mp.to("N*mm").magnitude <= mn_euler.to("N*mm").magnitude else mn_euler

        report = [
            *report_mp,
            *report_limits,
            "Lateral torsional buckling check:",
            f"Lb = {lb:~P}",
            "Branch: Elastic LTB (Lb > Lr)",
            f"Cb = {member.c_b:.3f}",
            f"Controlling radius = {controlling_radius:~P}",
            f"Fcr = Cb*pi^2*E/(Lb/r)^2 = {fcr:~P}",
            f"Mn,Euler = Fcr*Sx = {mn_euler:~P}",
            f"Mn_ltb = min(Mp, Mn,Euler) = {mn_ltb:~P}",
        ]
        return mn_ltb, report

    def local_buckling_factor(self, member: FlexureShearMember, material: SteelMaterialModel) -> tuple[float, list[str]]:
        """Compute local buckling reduction factor by family limits."""
        limits = self._local_buckling_limits(member, material)

        flange_factor = 1.0
        web_factor = 1.0
        report: list[str] = ["Local buckling factors:"]

        if member.flange_slenderness is not None:
            flange_factor, flange_branch = self._reduction_factor(
                member.flange_slenderness,
                lambda_p=limits["lambda_pf"] or 1.0,
                lambda_r=limits["lambda_rf"] or 1.0,
                floor=0.70,
            )
            report.extend(
                [
                    f"Flange lambda_f = {member.flange_slenderness:.3f}",
                    f"Flange lambda_p = {limits['lambda_pf']:.3f}",
                    f"Flange lambda_r = {limits['lambda_rf']:.3f}",
                    f"Flange branch = {flange_branch}",
                    f"Flange reduction Rf = {flange_factor:.4f}",
                ]
            )
        else:
            report.append("Flange slenderness not provided, Rf = 1.0")

        if member.web_slenderness is not None and limits["lambda_pw"] is not None and limits["lambda_rw"] is not None:
            web_factor, web_branch = self._reduction_factor(
                member.web_slenderness,
                lambda_p=limits["lambda_pw"] or 1.0,
                lambda_r=limits["lambda_rw"] or 1.0,
                floor=0.75,
            )
            report.extend(
                [
                    f"Web lambda_w = {member.web_slenderness:.3f}",
                    f"Web lambda_p = {limits['lambda_pw']:.3f}",
                    f"Web lambda_r = {limits['lambda_rw']:.3f}",
                    f"Web branch = {web_branch}",
                    f"Web reduction Rw = {web_factor:.4f}",
                ]
            )
        elif member.web_slenderness is None:
            report.append("Web slenderness not provided, Rw = 1.0")
        else:
            report.append("Web slenderness limits not applicable for this family, Rw = 1.0")

        factor = flange_factor * web_factor
        report.append(f"Combined local buckling reduction Rb = Rf*Rw = {factor:.4f}")
        return factor, report

    def flexural_strength(self, member: FlexureShearMember, material: SteelMaterialModel) -> tuple[Q_, list[str]]:
        """Compute factored flexural strength ``phi*Mn``."""
        mn_ltb, report_ltb = self.ltb_moment_capacity(member, material)
        rb, report_lb = self.local_buckling_factor(member, material)
        mn = (rb * mn_ltb).to("kN*m")
        phi_mn = (self.phi_flexure * mn).to("kN*m")

        report = [
            *report_ltb,
            *report_lb,
            "Final flexural strength:",
            f"Mn = Rb*Mn_ltb = {mn:~P}",
            f"phi*Mn = {self.phi_flexure:.2f}*Mn = {phi_mn:~P}",
        ]
        return phi_mn, report

    def shear_coefficient(self, member: FlexureShearMember, material: SteelMaterialModel) -> tuple[float, list[str]]:
        """Compute web shear coefficient ``Cv``.

        Family-dependent piecewise form based on AISC G2 behavior.
        """
        if member.web_slenderness is None:
            return 1.0, ["Web slenderness not provided, Cv = 1.0"]

        lambda_w = member.web_slenderness
        kv = {"W": 5.34, "C": 5.34, "L": 1.20}[member.section_family]
        root_ef = self._root_ef(material)

        if member.section_family in {"W", "C"}:
            lambda_p = 2.24 * root_ef
            lambda_r = 1.10 * sqrt(kv) * root_ef
        else:
            lambda_p = 1.10 * sqrt(kv) * root_ef
            lambda_r = 1.37 * sqrt(kv) * root_ef

        if lambda_w <= lambda_p:
            cv = 1.0
            branch = "Stocky/compact web"
        elif lambda_w <= lambda_r:
            cv = lambda_p / lambda_w
            branch = "Moderately slender web"
        else:
            cv = 1.51 * kv * (material.elastic_modulus / material.fy).to_base_units().magnitude / (lambda_w**2)
            branch = "Slender web"

        cv = _clamp(cv, min_value=0.0, max_value=1.0)

        report = [
            "Web shear buckling coefficient:",
            f"Section family = {member.section_family}",
            f"kv = {kv:.3f}",
            f"lambda_w = {lambda_w:.3f}",
            f"lambda_p = {lambda_p:.3f}",
            f"lambda_r = {lambda_r:.3f}",
            f"Branch = {branch}",
            f"Cv = {cv:.4f}",
        ]
        return cv, report

    def shear_strength(self, member: FlexureShearMember, material: SteelMaterialModel) -> tuple[Q_, list[str]]:
        """Compute factored shear strength ``phi*Vn``."""
        cv, report_cv = self.shear_coefficient(member, material)
        vn = (0.6 * material.fy * member.web_area * cv).to("kN")
        phi_vn = (self.phi_shear * vn).to("kN")

        report = [
            *report_cv,
            "Shear strength:",
            f"Aw = {member.web_area:~P}",
            f"Vn = 0.6*Fy*Aw*Cv = {vn:~P}",
            f"phi*Vn = {self.phi_shear:.2f}*Vn = {phi_vn:~P}",
        ]
        return phi_vn, report

    def verify(
        self,
        *,
        member: FlexureShearMember,
        material: SteelMaterialModel,
        moment_demand: Q_,
        shear_demand: Q_,
    ) -> VerificationResult:
        """Verify combined flexure and shear behavior.

        Args:
            member: Flexure/shear member geometry and section properties.
            material: Steel material definition.
            moment_demand: Factored bending demand ``M_u``.
            shear_demand: Factored shear demand ``V_u``.

        Returns:
            Standardized verification result using the governing DCR.
        """
        mu = moment_demand.to("kN*m")
        vu = shear_demand.to("kN")

        if mu.magnitude < 0.0:
            raise ValueError("moment_demand must be non-negative.")
        if vu.magnitude < 0.0:
            raise ValueError("shear_demand must be non-negative.")

        phi_mn, report_m = self.flexural_strength(member, material)
        phi_vn, report_v = self.shear_strength(member, material)

        ratio_flexure = float((mu / phi_mn).to_base_units().magnitude) if phi_mn.to("N*mm").magnitude > 0.0 else float("inf")
        ratio_shear = float((vu / phi_vn).to_base_units().magnitude) if phi_vn.to("newton").magnitude > 0.0 else float("inf")

        ratios = {
            "Flexure (phi*Mn)": ratio_flexure,
            "Shear (phi*Vn)": ratio_shear,
        }
        governing_state, dcr = _max_ratio(ratios)

        strengths = {
            "Flexural strength (phi*Mn)": phi_mn.to("kN*m"),
            "Shear strength (phi*Vn)": phi_vn.to("kN"),
        }

        governing_demand = mu if governing_state.startswith("Flexure") else vu

        report = [
            f"Code = {self.code.name}",
            f"Section family = {member.section_family}",
            f"Section axis = {member.section_axis}",
            f"Demand Mu = {mu:~P}",
            f"Demand Vu = {vu:~P}",
            *report_m,
            *report_v,
            f"Flexure DCR = Mu/phi*Mn = {ratio_flexure:.4f}",
            f"Shear DCR = Vu/phi*Vn = {ratio_shear:.4f}",
            f"Governing limit state = {governing_state}",
            f"Governing DCR = {dcr:.4f}",
        ]

        return VerificationResult(
            demand_capacity_ratio=dcr,
            limit_state_reached=governing_state,
            step_by_step_report=report,
            design_strengths=strengths,
            demand=governing_demand,
            code=self.code.name,
        )
