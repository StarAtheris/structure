"""Unit tests for welded shear connection checks."""

from __future__ import annotations

import unittest

from pystructcheck.checks import Weld, WeldedShearChecker
from pystructcheck.units import ureg


class WeldedShearCheckerTest(unittest.TestCase):
    """Validate welded shear nominal strength and DCR calculations."""

    def setUp(self) -> None:
        self.checker = WeldedShearChecker()
        self.weld = Weld(
            size=6.0 * ureg.mm,
            effective_length=120.0 * ureg.mm,
            electrode_strength=490.0 * ureg.MPa,
            number_of_lines=2,
        )

    def test_verify_returns_expected_dcr(self) -> None:
        """Baseline welded case should produce stable DCR output."""
        result = self.checker.verify(weld=self.weld, shear_demand=180.0 * ureg.kN)

        self.assertEqual(result.limit_state_reached, "Fillet weld shear (J2)")
        self.assertAlmostEqual(result.demand_capacity_ratio, 0.8018, places=3)

    def test_negative_demand_raises(self) -> None:
        """Demand below zero must be rejected."""
        with self.assertRaises(ValueError):
            self.checker.verify(weld=self.weld, shear_demand=-1.0 * ureg.kN)


if __name__ == "__main__":
    unittest.main()
