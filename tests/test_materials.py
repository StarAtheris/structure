"""Unit tests for material grade library and stress-strain curves."""

from __future__ import annotations

import unittest

from pystructcheck.materials import SteelMaterialLibrary
from pystructcheck.units import ureg


class SteelMaterialLibraryTest(unittest.TestCase):
    """Validate steel-grade creation and curve behavior."""

    def test_grade_creation(self) -> None:
        """A36 should be available with expected properties."""
        material = SteelMaterialLibrary.create_material("A36")
        self.assertEqual(material.name, "A36")
        self.assertEqual(material.fy.to("MPa").magnitude, 250.0)
        self.assertEqual(material.fu.to("MPa").magnitude, 400.0)

    def test_curve_stress_limits(self) -> None:
        """Stress should start elastic and cap at Fu for large strains."""
        curve = SteelMaterialLibrary.create_curve("A572 Gr 50", hardening_ratio=0.01)

        stress_elastic = curve.stress(0.0005).to("MPa").magnitude
        self.assertAlmostEqual(stress_elastic, 100.0, places=2)

        stress_large = curve.stress(0.2).to("MPa").magnitude
        self.assertLessEqual(stress_large, 450.0)

    def test_register_custom_grade(self) -> None:
        """Custom grades should be registerable at runtime."""
        SteelMaterialLibrary.register_grade(
            name="Custom 460",
            fy=460.0 * ureg.MPa,
            fu=560.0 * ureg.MPa,
            elastic_modulus=205000.0 * ureg.MPa,
        )

        material = SteelMaterialLibrary.create_material("custom 460")
        self.assertEqual(material.fy.to("MPa").magnitude, 460.0)
        self.assertEqual(material.elastic_modulus.to("MPa").magnitude, 205000.0)


if __name__ == "__main__":
    unittest.main()
