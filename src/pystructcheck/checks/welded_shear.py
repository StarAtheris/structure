"""Welded shear connection checks based on AISC 360-16 / NSR-10 Title F."""

from __future__ import annotations

from dataclasses import dataclass

from ..codes import AISC36016NSR10FCode, DesignCode
from ..results import VerificationResult
from ..units import Q_, require_positive, ureg


@dataclass(frozen=True, slots=True)
class Weld:
    """Fillet weld definition for shear verification.

    Attributes:
        size: Fillet weld leg size.
        effective_length: Effective weld length per line.
        electrode_strength: Electrode tensile strength ``F_EXX``.
        number_of_lines: Number of parallel weld lines sharing the shear.
    """

    size: Q_
    effective_length: Q_
    electrode_strength: Q_
    number_of_lines: int = 2

    def __post_init__(self) -> None:
        size = self.size.to("mm")
        effective_length = self.effective_length.to("mm")
        electrode_strength = self.electrode_strength.to("MPa")

        require_positive(size, "weld.size")
        require_positive(effective_length, "weld.effective_length")
        require_positive(electrode_strength, "weld.electrode_strength")

        if self.number_of_lines <= 0:
            raise ValueError("number_of_lines must be >= 1.")

        object.__setattr__(self, "size", size)
        object.__setattr__(self, "effective_length", effective_length)
        object.__setattr__(self, "electrode_strength", electrode_strength)

    @property
    def effective_throat(self) -> Q_:
        """Return effective throat ``a = 0.707 * w`` for fillet welds."""
        return (0.707 * self.size).to("mm")

    @property
    def effective_area(self) -> Q_:
        """Return total effective weld area ``A_w = a * L * n``."""
        return (self.effective_throat * self.effective_length * self.number_of_lines).to("mm^2")


@dataclass(frozen=True, slots=True)
class WeldedShearChecker:
    """Stateless checker for welded shear connection verification."""

    code: DesignCode = AISC36016NSR10FCode()

    def nominal_shear_strength(self, weld: Weld) -> tuple[Q_, list[str]]:
        """Compute fillet weld shear strength from AISC Chapter J2.

        Formula:
            ``R_n = F_nw * A_w``
            ``phi R_n = phi_w * R_n``
            where ``F_nw = 0.60 * F_EXX``.

        Args:
            weld: Weld geometry and electrode data.

        Returns:
            Tuple of ``(phi_R_n, report_lines)``.
        """
        fnw = self.code.weld_shear_stress(electrode_fu=weld.electrode_strength)
        rn = fnw * weld.effective_area
        phi_rn = (self.code.phi_weld_shear * rn).to("kN")

        report = [
            "AISC J2 (Fillet Weld Shear):",
            f"Fnw = {fnw:~P}",
            f"a = 0.707*w = {weld.effective_throat:~P}",
            f"Aw = a*L*n = {weld.effective_area:~P}",
            f"Rn = Fnw*Aw = {rn.to('kN'):~P}",
            f"phi*Rn = {self.code.phi_weld_shear:.2f} * Rn = {phi_rn:~P}",
        ]
        return phi_rn, report

    def verify(
        self,
        *,
        weld: Weld | None = None,
        bolt: Weld | None = None,
        plate: object | None = None,
        material: object | None = None,
        shear_demand: Q_,
    ) -> VerificationResult:
        """Run welded-shear verification and return the governing result.

        Args:
            weld: Weld properties.
            shear_demand: Factored shear demand ``V_u``.

        Returns:
            Verification result containing DCR and trace report.
        """
        del plate, material

        weld_data = weld if weld is not None else bolt
        if weld_data is None:
            raise ValueError("Provide weld data using 'weld' (or 'bolt' alias).")

        demand = shear_demand.to("kN")
        if demand.magnitude < 0.0:
            raise ValueError("shear_demand must be non-negative.")

        phi_weld, report = self.nominal_shear_strength(weld_data)

        if phi_weld.to("newton").magnitude <= 0.0:
            dcr = float("inf")
        else:
            dcr = float((demand / phi_weld).to_base_units().magnitude)

        design_strengths = {"Fillet weld shear (J2)": phi_weld}
        step_by_step_report = [
            f"Code = {self.code.name}",
            f"Demand Vu = {demand:~P}",
            *report,
            "Governing limit state = Fillet weld shear (J2)",
            f"Governing phi*Rn = {phi_weld.to('kN'):~P}",
            f"DCR = Vu / phi*Rn = {dcr:.4f}",
        ]

        return VerificationResult(
            demand_capacity_ratio=dcr,
            limit_state_reached="Fillet weld shear (J2)",
            step_by_step_report=step_by_step_report,
            design_strengths=design_strengths,
            demand=demand,
            code=self.code.name,
        )
