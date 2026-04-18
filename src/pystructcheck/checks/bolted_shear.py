"""Bolted shear connection checks based on AISC 360-16 / NSR-10 Title F."""

from __future__ import annotations

from dataclasses import dataclass
from math import pi

from ..codes import AISC36016NSR10FCode, DesignCode
from ..models import SteelMaterialModel
from ..results import VerificationResult
from ..units import Q_, require_positive, ureg


def _non_negative_length(value: Q_) -> Q_:
    """Clamp a length quantity to non-negative values in mm."""
    length = value.to("mm")
    return max(length.magnitude, 0.0) * ureg.mm


def _min_strength(strengths: dict[str, Q_]) -> tuple[str, Q_]:
    """Return governing (minimum) strength by force magnitude."""
    return min(strengths.items(), key=lambda item: item[1].to("newton").magnitude)


@dataclass(frozen=True, slots=True)
class Material(SteelMaterialModel):
    """Steel material for the connected plate in bolted shear checks."""


@dataclass(frozen=True, slots=True)
class Bolt:
    """Bolt definition for AISC J3 shear and bearing checks.

    Attributes:
        diameter: Nominal bolt diameter.
        ultimate_strength: Bolt ultimate tensile stress ``Fub``.
        number_of_bolts: Total number of bolts resisting shear.
        shear_planes_per_bolt: Number of shear planes per bolt.
        threads_in_shear_plane: True if threads are included in the shear plane.
        hole_diameter: Hole diameter; if omitted, ``d + 2 mm`` is used.
    """

    diameter: Q_
    ultimate_strength: Q_
    number_of_bolts: int
    shear_planes_per_bolt: int = 1
    threads_in_shear_plane: bool = True
    hole_diameter: Q_ | None = None

    def __post_init__(self) -> None:
        diameter = self.diameter.to("mm")
        ultimate_strength = self.ultimate_strength.to("MPa")

        require_positive(diameter, "bolt.diameter")
        require_positive(ultimate_strength, "bolt.ultimate_strength")

        if self.number_of_bolts <= 0:
            raise ValueError("number_of_bolts must be >= 1.")
        if self.shear_planes_per_bolt <= 0:
            raise ValueError("shear_planes_per_bolt must be >= 1.")

        hole_diameter = (
            self.hole_diameter.to("mm") if self.hole_diameter is not None else diameter + 2.0 * ureg.mm
        )
        require_positive(hole_diameter, "bolt.hole_diameter")

        object.__setattr__(self, "diameter", diameter)
        object.__setattr__(self, "ultimate_strength", ultimate_strength)
        object.__setattr__(self, "hole_diameter", hole_diameter)

    @property
    def area(self) -> Q_:
        """Return nominal bolt area ``A_b``."""
        return (pi * self.diameter**2 / 4.0).to("mm^2")


@dataclass(frozen=True, slots=True)
class Plate:
    """Connected plate geometry for bearing and block shear checks.

    Attributes:
        thickness: Plate thickness.
        width: Plate width normal to load direction.
        edge_distance: Loaded edge distance to first bolt center.
        bolt_spacing: Bolt spacing in load direction.
        bolts_in_line: Number of bolts in one longitudinal bolt line.
    """

    thickness: Q_
    width: Q_
    edge_distance: Q_
    bolt_spacing: Q_
    bolts_in_line: int

    def __post_init__(self) -> None:
        thickness = self.thickness.to("mm")
        width = self.width.to("mm")
        edge_distance = self.edge_distance.to("mm")
        bolt_spacing = self.bolt_spacing.to("mm")

        require_positive(thickness, "plate.thickness")
        require_positive(width, "plate.width")
        require_positive(edge_distance, "plate.edge_distance")
        require_positive(bolt_spacing, "plate.bolt_spacing")

        if self.bolts_in_line <= 0:
            raise ValueError("bolts_in_line must be >= 1.")

        object.__setattr__(self, "thickness", thickness)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "edge_distance", edge_distance)
        object.__setattr__(self, "bolt_spacing", bolt_spacing)

    def block_shear_areas(self, hole_diameter: Q_) -> tuple[Q_, Q_, Q_]:
        """Compute areas for block shear rupture (AISC Eq. J4-5).

        The method uses a common single-line bolt-group simplification and
        returns gross shear area ``A_gv``, net shear area ``A_nv``, and net
        tension area ``A_nt``.

        Args:
            hole_diameter: Diameter of bolt hole.

        Returns:
            Tuple ``(A_gv, A_nv, A_nt)`` in mm^2.
        """
        hole_diameter = hole_diameter.to("mm")
        require_positive(hole_diameter, "hole_diameter")

        shear_length = self.edge_distance + (self.bolts_in_line - 1) * self.bolt_spacing
        shear_length_net = _non_negative_length(shear_length - (self.bolts_in_line - 0.5) * hole_diameter)
        tension_length_net = _non_negative_length(self.width - hole_diameter)

        agv = (2.0 * shear_length * self.thickness).to("mm^2")
        anv = (2.0 * shear_length_net * self.thickness).to("mm^2")
        ant = (tension_length_net * self.thickness).to("mm^2")
        return agv, anv, ant


@dataclass(frozen=True, slots=True)
class BoltedShearChecker:
    """Stateless checker for bolted shear connection verification."""

    code: DesignCode = AISC36016NSR10FCode()

    def nominal_shear_strength(self, bolt: Bolt) -> tuple[Q_, list[str]]:
        """Compute factored bolt shear strength with AISC Eq. J3-1.

        Formula:
            ``R_n = F_nv * A_b * n_b * n_s``
            ``phi R_n = phi_v * R_n``

        Args:
            bolt: Bolt properties and arrangement.

        Returns:
            Tuple of ``(phi_R_n, report_lines)``.
        """
        fnv = self.code.bolt_shear_stress(
            bolt_fu=bolt.ultimate_strength,
            threads_in_shear_plane=bolt.threads_in_shear_plane,
        )
        rn = fnv * bolt.area * bolt.number_of_bolts * bolt.shear_planes_per_bolt
        phi_rn = (self.code.phi_bolt_shear * rn).to("kN")

        report = [
            "Eq. J3-1 (Bolt Shear):",
            f"Fnv = {fnv:~P}",
            f"Ab = {bolt.area:~P}",
            (
                "Rn = Fnv * Ab * nb * ns = "
                f"{rn.to('kN'):~P}"
            ),
            f"phi*Rn = {self.code.phi_bolt_shear:.2f} * Rn = {phi_rn:~P}",
        ]
        return phi_rn, report

    def bearing_strength(
        self,
        bolt: Bolt,
        plate: Plate,
        material: Material,
        *,
        deformation_considered: bool = True,
    ) -> tuple[Q_, list[str], list[str]]:
        """Compute factored plate bearing strength with AISC Eq. J3-6a/b.

        Formula:
            ``R_n = min(C1 * l_c * t * F_u, C2 * d * t * F_u) * n_b``
            ``phi R_n = phi_b * R_n``

        Args:
            bolt: Bolt properties.
            plate: Plate geometry.
            material: Connected material properties.
            deformation_considered: True for Eq. J3-6a, False for Eq. J3-6b.

        Returns:
            Tuple of ``(phi_R_n, report_lines, geometry_warnings)``.
        """
        hole_diameter = bolt.hole_diameter
        if hole_diameter is None:
            raise ValueError("bolt.hole_diameter must be defined.")

        lc_edge = (plate.edge_distance - hole_diameter / 2.0).to("mm")
        lc_spacing = (plate.bolt_spacing - hole_diameter).to("mm")
        lc = _non_negative_length(lc_edge if lc_edge.magnitude <= lc_spacing.magnitude else lc_spacing)

        c1, c2 = self.code.bearing_coefficients(deformation_considered=deformation_considered)
        rn_per_bolt_a = c1 * lc * plate.thickness * material.fu
        rn_per_bolt_b = c2 * bolt.diameter * plate.thickness * material.fu

        rn_per_bolt = (
            rn_per_bolt_a
            if rn_per_bolt_a.to("newton").magnitude <= rn_per_bolt_b.to("newton").magnitude
            else rn_per_bolt_b
        )
        rn = rn_per_bolt * bolt.number_of_bolts
        phi_rn = (self.code.phi_bearing * rn).to("kN")

        min_edge = 1.5 * bolt.diameter
        min_spacing = (8.0 / 3.0) * bolt.diameter
        warnings: list[str] = []

        if plate.edge_distance.to("mm").magnitude < min_edge.to("mm").magnitude:
            warnings.append(
                (
                    "Edge distance below common minimum (Table J3.4 guidance): "
                    f"e={plate.edge_distance:~P}, e_min~{min_edge:~P}"
                )
            )

        if plate.bolt_spacing.to("mm").magnitude < min_spacing.to("mm").magnitude:
            warnings.append(
                (
                    "Bolt spacing below common minimum (Table J3.3 guidance): "
                    f"s={plate.bolt_spacing:~P}, s_min~{min_spacing:~P}"
                )
            )

        if lc.to("mm").magnitude <= 0.0:
            warnings.append("Clear bearing distance lc <= 0.0 mm. Bearing capacity is effectively zero.")

        report = [
            "Eq. J3-6a/b (Bearing):",
            f"lc,edge = {lc_edge:~P}",
            f"lc,spacing = {lc_spacing:~P}",
            f"lc = min(lc,edge, lc,spacing) = {lc:~P}",
            f"Rn,1 = C1*lc*t*Fu = {rn_per_bolt_a.to('kN'):~P} per bolt",
            f"Rn,2 = C2*d*t*Fu = {rn_per_bolt_b.to('kN'):~P} per bolt",
            f"Rn = min(Rn,1, Rn,2) * nb = {rn.to('kN'):~P}",
            f"phi*Rn = {self.code.phi_bearing:.2f} * Rn = {phi_rn:~P}",
        ]
        return phi_rn, report, warnings

    def tearing_strength(self, bolt: Bolt, plate: Plate, material: Material) -> tuple[Q_, list[str]]:
        """Compute block shear rupture strength with AISC Eq. J4-5.

        Formula:
            ``R_n = min(0.6 * F_u * A_nv + U_bs * F_u * A_nt,
                         0.6 * F_y * A_gv + U_bs * F_u * A_nt)``
            ``phi R_n = phi_bs * R_n``

        Args:
            bolt: Bolt properties.
            plate: Plate geometry.
            material: Connected material properties.

        Returns:
            Tuple of ``(phi_R_n, report_lines)``.
        """
        hole_diameter = bolt.hole_diameter
        if hole_diameter is None:
            raise ValueError("bolt.hole_diameter must be defined.")

        agv, anv, ant = plate.block_shear_areas(hole_diameter)

        rn_rupture = 0.6 * material.fu * anv + self.code.block_shear_ubs * material.fu * ant
        rn_yield_limit = 0.6 * material.fy * agv + self.code.block_shear_ubs * material.fu * ant

        rn = (
            rn_rupture
            if rn_rupture.to("newton").magnitude <= rn_yield_limit.to("newton").magnitude
            else rn_yield_limit
        )
        phi_rn = (self.code.phi_block_shear * rn).to("kN")

        report = [
            "Eq. J4-5 (Block Shear Rupture):",
            f"Agv = {agv:~P}",
            f"Anv = {anv:~P}",
            f"Ant = {ant:~P}",
            f"Rn,rupture = 0.6*Fu*Anv + Ubs*Fu*Ant = {rn_rupture.to('kN'):~P}",
            f"Rn,upper = 0.6*Fy*Agv + Ubs*Fu*Ant = {rn_yield_limit.to('kN'):~P}",
            f"Rn = min(Rn,rupture, Rn,upper) = {rn.to('kN'):~P}",
            f"phi*Rn = {self.code.phi_block_shear:.2f} * Rn = {phi_rn:~P}",
        ]
        return phi_rn, report

    def verify(
        self,
        *,
        bolt: Bolt,
        plate: Plate,
        material: Material,
        shear_demand: Q_,
        deformation_considered: bool = True,
    ) -> VerificationResult:
        """Run all bolted-shear limit states and return the governing result.

        Args:
            bolt: Bolt properties.
            plate: Plate geometry.
            material: Connected steel material.
            shear_demand: Factored shear demand ``V_u``.
            deformation_considered: Bearing mode selector for Eq. J3-6a/b.

        Returns:
            Verification result containing DCR, governing limit state and report.
        """
        demand = shear_demand.to("kN")
        if demand.magnitude < 0.0:
            raise ValueError("shear_demand must be non-negative.")

        phi_bolt_shear, report_shear = self.nominal_shear_strength(bolt)
        phi_bearing, report_bearing, warnings = self.bearing_strength(
            bolt,
            plate,
            material,
            deformation_considered=deformation_considered,
        )
        phi_block, report_block = self.tearing_strength(bolt, plate, material)

        design_strengths = {
            "Bolt shear (J3-1)": phi_bolt_shear,
            "Bearing (J3-6a/b)": phi_bearing,
            "Block shear rupture (J4-5)": phi_block,
        }

        limit_state, governing_strength = _min_strength(design_strengths)

        if governing_strength.to("newton").magnitude <= 0.0:
            dcr = float("inf")
        else:
            dcr = float((demand / governing_strength).to_base_units().magnitude)

        step_by_step_report = [
            f"Code = {self.code.name}",
            f"Demand Vu = {demand:~P}",
            *report_shear,
            *report_bearing,
            *report_block,
            f"Governing limit state = {limit_state}",
            f"Governing phi*Rn = {governing_strength.to('kN'):~P}",
            f"DCR = Vu / phi*Rn = {dcr:.4f}",
        ]

        if warnings:
            step_by_step_report.append("Geometry warnings:")
            step_by_step_report.extend(warnings)

        return VerificationResult(
            demand_capacity_ratio=dcr,
            limit_state_reached=limit_state,
            step_by_step_report=step_by_step_report,
            design_strengths=design_strengths,
            demand=demand,
            code=self.code.name,
        )
