"""Weight optimization utilities (Phase 5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..catalogs import LocalProfileCatalog
from ..models import Section
from ..results import VerificationResult


@dataclass(frozen=True, slots=True)
class OptimizationCandidate:
    """Candidate section with its verification result."""

    section: Section
    result: VerificationResult


class MinimumWeightOptimizer:
    """Select the lightest profile that satisfies verification constraints."""

    def find_lightest(
        self,
        *,
        catalog: LocalProfileCatalog,
        verify_section: Callable[[Section], VerificationResult],
        max_dcr: float = 1.0,
    ) -> OptimizationCandidate:
        """Evaluate all sections and return the lightest passing candidate.

        Args:
            catalog: Section catalog.
            verify_section: Callback that computes verification for each section.
            max_dcr: Maximum accepted DCR.

        Returns:
            Best passing candidate by minimum area.

        Raises:
            ValueError: If no passing candidate with area data is found.
        """
        best: OptimizationCandidate | None = None

        for section in catalog.all_sections():
            if section.area is None:
                continue

            result = verify_section(section)
            if result.demand_capacity_ratio > max_dcr:
                continue

            candidate = OptimizationCandidate(section=section, result=result)
            if best is None:
                best = candidate
                continue

            # best.section.area can be Optional in the model type, guard before comparison.
            if best.section.area is None:
                best = candidate
                continue

            if section.area.to("mm^2").magnitude < best.section.area.to("mm^2").magnitude:
                best = candidate

        if best is None:
            raise ValueError("No passing section found for the provided constraints.")
        return best
