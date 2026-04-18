"""Regression tests for Phase 3 moment/base-plate connection equations."""

from __future__ import annotations

import unittest

from pystructcheck import CheckerFactory
from pystructcheck.phase3 import BasePlateChecker, ColumnBasePlate, EndPlateConnection, MomentConnectionChecker
from pystructcheck.units import ureg


class Phase3ConnectionChecksTest(unittest.TestCase):
    """Validate implemented Phase 3 connection checks and governing outputs."""

    def test_factory_registers_phase3_connection_checks(self) -> None:
        available = CheckerFactory.available_checks()

        self.assertIn("moment_connection", available)
        self.assertIn("base_plate", available)

    def test_moment_connection_passes_for_moderate_demand(self) -> None:
        connection = EndPlateConnection(
            plate_thickness=25 * ureg.mm,
            bolt_row_spacing=160 * ureg.mm,
            lever_arm=300 * ureg.mm,
        )
        checker = MomentConnectionChecker()

        result = checker.verify(connection=connection, moment_demand=140 * ureg("kN*m"))

        self.assertLess(result.demand_capacity_ratio, 1.0)
        self.assertTrue(
            "prying" in result.limit_state_reached.lower() or "yield" in result.limit_state_reached.lower()
        )
        self.assertIn("prying", " ".join(result.step_by_step_report).lower())

    def test_moment_connection_fails_for_high_demand(self) -> None:
        connection = EndPlateConnection(
            plate_thickness=25 * ureg.mm,
            bolt_row_spacing=160 * ureg.mm,
            lever_arm=300 * ureg.mm,
        )
        checker = MomentConnectionChecker()

        result = checker.verify(connection=connection, moment_demand=260 * ureg("kN*m"))

        self.assertGreater(result.demand_capacity_ratio, 1.0)

    def test_base_plate_passes_for_balanced_demands(self) -> None:
        base_plate = ColumnBasePlate(
            plate_width=350 * ureg.mm,
            plate_length=400 * ureg.mm,
            plate_thickness=30 * ureg.mm,
            anchor_diameter=24 * ureg.mm,
        )
        checker = BasePlateChecker()

        result = checker.verify(
            base_plate=base_plate,
            axial_demand=1200 * ureg.kN,
            moment_demand=45 * ureg("kN*m"),
            shear_demand=120 * ureg.kN,
        )

        self.assertLess(result.demand_capacity_ratio, 1.0)
        self.assertIn("Anchor moment", result.design_strengths)
        self.assertIn("Concrete bearing", result.design_strengths)

    def test_base_plate_fails_for_high_moment(self) -> None:
        base_plate = ColumnBasePlate(
            plate_width=350 * ureg.mm,
            plate_length=400 * ureg.mm,
            plate_thickness=30 * ureg.mm,
            anchor_diameter=24 * ureg.mm,
        )
        checker = BasePlateChecker()

        result = checker.verify(
            base_plate=base_plate,
            axial_demand=1000 * ureg.kN,
            moment_demand=110 * ureg("kN*m"),
            shear_demand=100 * ureg.kN,
        )

        self.assertGreater(result.demand_capacity_ratio, 1.0)
        self.assertIn("moment", result.limit_state_reached.lower())


if __name__ == "__main__":
    unittest.main()
