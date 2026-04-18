"""Unit tests for minimum-weight optimizer utilities."""

from __future__ import annotations

import unittest

from pystructcheck.catalogs import LocalProfileCatalog
from pystructcheck.models import Section
from pystructcheck.optimization.weight_optimizer import MinimumWeightOptimizer
from pystructcheck.results import VerificationResult
from pystructcheck.units import ureg


def _verification_result(dcr: float) -> VerificationResult:
    return VerificationResult(
        demand_capacity_ratio=dcr,
        limit_state_reached="Synthetic test limit state",
        step_by_step_report=["synthetic report"],
        design_strengths={"Synthetic strength": 100.0 * ureg.kN},
        demand=50.0 * ureg.kN,
        code="test-code",
    )


class MinimumWeightOptimizerTest(unittest.TestCase):
    """Validate selection of lightest passing section."""

    def setUp(self) -> None:
        self.optimizer = MinimumWeightOptimizer()
        self.catalog = LocalProfileCatalog(
            sections={
                "S1": Section(designation="S1", profile_family="W", area=1_200.0 * ureg.mm**2),
                "S2": Section(designation="S2", profile_family="W", area=900.0 * ureg.mm**2),
                "S3": Section(designation="S3", profile_family="W", area=None),
            }
        )

    def test_find_lightest_returns_lowest_area_passing_section(self) -> None:
        dcr_by_designation = {
            "S1": 0.92,
            "S2": 0.88,
            "S3": 0.50,
        }

        def verify_section(section: Section) -> VerificationResult:
            return _verification_result(dcr_by_designation[section.designation])

        candidate = self.optimizer.find_lightest(
            catalog=self.catalog,
            verify_section=verify_section,
            max_dcr=1.0,
        )

        self.assertEqual(candidate.section.designation, "S2")
        self.assertLessEqual(candidate.result.demand_capacity_ratio, 1.0)

    def test_find_lightest_raises_when_no_section_passes(self) -> None:
        def verify_section(_section: Section) -> VerificationResult:
            return _verification_result(1.25)

        with self.assertRaisesRegex(ValueError, "No passing section"):
            self.optimizer.find_lightest(
                catalog=self.catalog,
                verify_section=verify_section,
                max_dcr=1.0,
            )


if __name__ == "__main__":
    unittest.main()
