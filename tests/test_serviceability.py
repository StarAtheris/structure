"""Unit tests for serviceability checks."""

from __future__ import annotations

import unittest

from pystructcheck.members.serviceability import DeflectionServiceabilityChecker
from pystructcheck.units import ureg


class DeflectionServiceabilityCheckerTest(unittest.TestCase):
    """Validate L/ratio deflection serviceability checks."""

    def setUp(self) -> None:
        self.checker = DeflectionServiceabilityChecker()

    def test_verify_returns_unit_ratio_at_limit(self) -> None:
        """A deflection equal to the allowable should return DCR=1."""
        result = self.checker.verify(
            span=3600 * ureg.mm,
            deflection=10 * ureg.mm,
            limit_ratio=360.0,
        )

        self.assertAlmostEqual(result.demand_limit_ratio, 1.0, places=6)
        self.assertIn("L/360", result.limit_state_reached)
        self.assertTrue(any("Service DCR" in line for line in result.step_by_step_report))

    def test_verify_rejects_negative_deflection(self) -> None:
        """Negative deflection values should be rejected."""
        with self.assertRaisesRegex(ValueError, "deflection must be non-negative"):
            self.checker.verify(
                span=3000 * ureg.mm,
                deflection=-1 * ureg.mm,
            )

    def test_verify_rejects_nonpositive_limit_ratio(self) -> None:
        """The limit ratio must be greater than zero."""
        with self.assertRaisesRegex(ValueError, "limit_ratio must be positive"):
            self.checker.verify(
                span=3000 * ureg.mm,
                deflection=5 * ureg.mm,
                limit_ratio=0.0,
            )


if __name__ == "__main__":
    unittest.main()
