"""Unit tests for Phase 2 member resistance modules."""

from __future__ import annotations

import unittest

from pystructcheck.materials import SteelMaterialLibrary
from pystructcheck.members import (
    CombinedAxialFlexureChecker,
    CompressionMember,
    CompressionMemberChecker,
    FlexureShearChecker,
    FlexureShearMember,
)
from pystructcheck.units import ureg


class CompressionMemberCheckerTest(unittest.TestCase):
    """Validate inelastic and elastic buckling branches."""

    def setUp(self) -> None:
        self.material = SteelMaterialLibrary.create_material("A992")
        self.checker = CompressionMemberChecker()

    def test_inelastic_buckling_branch(self) -> None:
        """Moderate slenderness should trigger E3-2 inelastic branch."""
        member = CompressionMember(
            area=7000.0 * ureg.mm**2,
            k_length=3000.0 * ureg.mm,
            radius_of_gyration=70.0 * ureg.mm,
        )

        result = self.checker.verify(
            member=member,
            material=self.material,
            axial_demand=1200.0 * ureg.kN,
        )

        self.assertIn("Inelastic buckling", result.limit_state_reached)
        self.assertGreater(result.demand_capacity_ratio, 0.55)
        self.assertLess(result.demand_capacity_ratio, 0.75)

    def test_elastic_buckling_branch(self) -> None:
        """High slenderness should trigger E3-3 elastic branch."""
        member = CompressionMember(
            area=5000.0 * ureg.mm**2,
            k_length=9000.0 * ureg.mm,
            radius_of_gyration=45.0 * ureg.mm,
        )

        result = self.checker.verify(
            member=member,
            material=self.material,
            axial_demand=150.0 * ureg.kN,
        )

        self.assertIn("Elastic buckling", result.limit_state_reached)
        self.assertGreater(result.demand_capacity_ratio, 0.60)
        self.assertLess(result.demand_capacity_ratio, 0.90)


class FlexureShearCheckerTest(unittest.TestCase):
    """Validate simplified flexure/shear governing logic."""

    def setUp(self) -> None:
        self.material = SteelMaterialLibrary.create_material("A992")
        self.checker = FlexureShearChecker()
        self.member = FlexureShearMember(
            plastic_modulus=1.1e6 * ureg.mm**3,
            elastic_section_modulus=1.0e6 * ureg.mm**3,
            radius_of_gyration_y=40.0 * ureg.mm,
            unbraced_length=3500.0 * ureg.mm,
            web_area=4800.0 * ureg.mm**2,
            c_b=1.0,
            flange_slenderness=8.0,
            web_slenderness=70.0,
        )

    def test_flexure_governs_when_moment_ratio_higher(self) -> None:
        """Moment demand should govern over shear for baseline scenario."""
        result = self.checker.verify(
            member=self.member,
            material=self.material,
            moment_demand=180.0 * ureg.kN * ureg.m,
            shear_demand=400.0 * ureg.kN,
        )

        self.assertEqual(result.limit_state_reached, "Flexure (phi*Mn)")
        self.assertGreater(result.demand_capacity_ratio, 0.70)
        self.assertLess(result.demand_capacity_ratio, 0.90)

    def test_shear_governs_when_shear_ratio_higher(self) -> None:
        """High shear demand should govern in combined verification."""
        result = self.checker.verify(
            member=self.member,
            material=self.material,
            moment_demand=80.0 * ureg.kN * ureg.m,
            shear_demand=800.0 * ureg.kN,
        )

        self.assertEqual(result.limit_state_reached, "Shear (phi*Vn)")
        self.assertGreater(result.demand_capacity_ratio, 0.75)

    def test_family_l_angle_runs_with_family_specific_limits(self) -> None:
        """Angle family should run with L-family compactness assumptions."""
        angle_member = FlexureShearMember(
            section_family="L",
            plastic_modulus=0.35e6 * ureg.mm**3,
            elastic_section_modulus=0.30e6 * ureg.mm**3,
            radius_of_gyration_y=22.0 * ureg.mm,
            unbraced_length=1500.0 * ureg.mm,
            web_area=1200.0 * ureg.mm**2,
            c_b=1.0,
            flange_slenderness=11.0,
            web_slenderness=35.0,
        )

        result = self.checker.verify(
            member=angle_member,
            material=self.material,
            moment_demand=25.0 * ureg.kN * ureg.m,
            shear_demand=70.0 * ureg.kN,
        )

        self.assertGreater(result.demand_capacity_ratio, 0.0)
        report = "\n".join(result.step_by_step_report)
        self.assertIn("Section family = L", report)


class CombinedAxialFlexureCheckerTest(unittest.TestCase):
    """Validate H1-style interaction behavior for combined axial + flexure."""

    def setUp(self) -> None:
        self.checker = CombinedAxialFlexureChecker()

    def test_low_axial_branch_passes(self) -> None:
        """Low Pu/Pc should use low-axial branch and remain below 1.0 for mild demands."""
        result = self.checker.verify(
            axial_demand=200.0 * ureg.kN,
            axial_strength=2000.0 * ureg.kN,
            major_moment_demand=80.0 * ureg.kN * ureg.m,
            major_moment_strength=200.0 * ureg.kN * ureg.m,
        )

        self.assertLess(result.demand_capacity_ratio, 1.0)
        self.assertIn("Combined axial-flexure interaction", result.limit_state_reached)

    def test_high_axial_branch_fails(self) -> None:
        """Moderate/high axial level should trigger stricter branch and exceed 1.0 for high demands."""
        result = self.checker.verify(
            axial_demand=900.0 * ureg.kN,
            axial_strength=1200.0 * ureg.kN,
            major_moment_demand=180.0 * ureg.kN * ureg.m,
            major_moment_strength=180.0 * ureg.kN * ureg.m,
            minor_moment_demand=80.0 * ureg.kN * ureg.m,
            minor_moment_strength=120.0 * ureg.kN * ureg.m,
        )

        self.assertGreater(result.demand_capacity_ratio, 1.0)
        report = "\n".join(result.step_by_step_report)
        self.assertIn("Interaction equation", report)


if __name__ == "__main__":
    unittest.main()
