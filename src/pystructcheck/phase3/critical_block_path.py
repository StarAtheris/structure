"""Critical block shear path evaluator for bolted groups (Phase 3)."""

from __future__ import annotations

from dataclasses import dataclass

from ..codes import AISC36016NSR10FCode, DesignCode
from ..models import SteelMaterialModel
from ..units import Q_


@dataclass(frozen=True, slots=True)
class BlockShearPath:
    """Candidate block shear path properties."""

    path_id: str
    agv: Q_
    anv: Q_
    ant: Q_


@dataclass(frozen=True, slots=True)
class CriticalBlockPathResult:
    """Result for critical block path selection."""

    critical_path_id: str
    nominal_strength: Q_
    report: list[str]


@dataclass(frozen=True, slots=True)
class CriticalBlockPathEvaluator:
    """Find the lowest block shear capacity among candidate paths.

    Formula reference:
        AISC Eq. J4-5, evaluated for each candidate and selecting minimum ``R_n``.
    """

    code: DesignCode = AISC36016NSR10FCode()

    def evaluate(self, *, paths: list[BlockShearPath], material: SteelMaterialModel) -> CriticalBlockPathResult:
        """Return critical path by minimum nominal strength."""
        if not paths:
            raise ValueError("paths must not be empty.")

        critical_id = ""
        critical_strength = None
        report: list[str] = ["Critical block shear path search (Eq. J4-5):"]

        for candidate in paths:
            rn_rupture = 0.6 * material.fu * candidate.anv + self.code.block_shear_ubs * material.fu * candidate.ant
            rn_upper = 0.6 * material.fy * candidate.agv + self.code.block_shear_ubs * material.fu * candidate.ant
            rn = rn_rupture if rn_rupture.to("newton").magnitude <= rn_upper.to("newton").magnitude else rn_upper
            report.append(f"Path {candidate.path_id}: Rn = {rn.to('kN'):~P}")

            if critical_strength is None or rn.to("newton").magnitude < critical_strength.to("newton").magnitude:
                critical_strength = rn
                critical_id = candidate.path_id

        assert critical_strength is not None
        report.append(f"Critical path = {critical_id}, Rn = {critical_strength.to('kN'):~P}")

        return CriticalBlockPathResult(
            critical_path_id=critical_id,
            nominal_strength=critical_strength.to("kN"),
            report=report,
        )
