"""Unit tests for bolted shear connection checks."""

from __future__ import annotations

import unittest

from pystructcheck.checks import Bolt, BoltedShearChecker, Material, Plate
from pystructcheck.units import ureg


class BoltedShearCheckerTest(unittest.TestCase):
    """Validate bolted shear limit-state workflow."""

    def setUp(self) -> None:
        self.checker = BoltedShearChecker()
        self.material = Material(name="ASTM A36", fy=250.0 * ureg.MPa, fu=400.0 * ureg.MPa)
        self.bolt = Bolt(
            diameter=19.0 * ureg.mm,
            ultimate_strength=825.0 * ureg.MPa,
            number_of_bolts=4,
            shear_planes_per_bolt=1,
            threads_in_shear_plane=True,
        )
        self.plate = Plate(
            thickness=10.0 * ureg.mm,
            width=140.0 * ureg.mm,
            edge_distance=40.0 * ureg.mm,
            bolt_spacing=70.0 * ureg.mm,
            bolts_in_line=2,
        )

    def test_verify_governing_limit_state_and_dcr(self) -> None:
        """The baseline example should be governed by bolt shear."""
        result = self.checker.verify(
            bolt=self.bolt,
            plate=self.plate,
            material=self.material,
            shear_demand=180.0 * ureg.kN,
        )

        self.assertEqual(result.limit_state_reached, "Bolt shear (J3-1)")
        self.assertAlmostEqual(result.demand_capacity_ratio, 0.5344, places=3)

    def test_warning_for_small_edge_distance(self) -> None:
        """Small edge distance should trigger geometry warning text in report."""
        low_edge_plate = Plate(
            thickness=10.0 * ureg.mm,
            width=120.0 * ureg.mm,
            edge_distance=20.0 * ureg.mm,
            bolt_spacing=40.0 * ureg.mm,
            bolts_in_line=2,
        )
        result = self.checker.verify(
            bolt=self.bolt,
            plate=low_edge_plate,
            material=self.material,
            shear_demand=120.0 * ureg.kN,
        )

        report = "\n".join(result.step_by_step_report)
        self.assertIn("Geometry warnings:", report)
        self.assertIn("Edge distance below common minimum", report)


if __name__ == "__main__":
    unittest.main()
