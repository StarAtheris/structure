"""Unit tests for SI/US dynamic unit system behavior."""

from __future__ import annotations

import unittest

from pystructcheck.units import UnitSystem, convert_quantity, format_quantity, parse_unit_system, unit_set_for, ureg


class UnitSystemTest(unittest.TestCase):
    """Validate normalized unit-system conversions and formatting."""

    def test_parse_aliases(self) -> None:
        """Known aliases should map to supported systems."""
        self.assertEqual(parse_unit_system("si"), UnitSystem.SI)
        self.assertEqual(parse_unit_system("metric"), UnitSystem.SI)
        self.assertEqual(parse_unit_system("us"), UnitSystem.US)
        self.assertEqual(parse_unit_system("imperial"), UnitSystem.US)

    def test_force_conversion_to_us(self) -> None:
        """180 kN should map to approximately 40.47 kip."""
        converted = convert_quantity(180.0 * ureg.kN, kind="force", unit_system=UnitSystem.US)
        self.assertAlmostEqual(converted.to("kip").magnitude, 40.466, places=3)

        formatted = format_quantity(180.0 * ureg.kN, kind="force", unit_system=UnitSystem.US, precision=3)
        self.assertIn("kip", formatted)

    def test_unit_sets(self) -> None:
        """Unit set objects should expose canonical labels."""
        si = unit_set_for(UnitSystem.SI)
        us = unit_set_for(UnitSystem.US)
        self.assertEqual(si.force, "kN")
        self.assertEqual(us.force, "kip")


if __name__ == "__main__":
    unittest.main()
