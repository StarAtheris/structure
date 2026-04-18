"""Unit tests for Phase 3 utility modules (fatigue and block path)."""

from __future__ import annotations

import unittest

from pystructcheck.materials import SteelMaterialLibrary
from pystructcheck.phase3 import (
    BlockShearPath,
    CriticalBlockPathEvaluator,
    FatigueCycleBlock,
    FatigueMinerRuleChecker,
)
from pystructcheck.units import ureg


class FatigueMinerRuleCheckerTest(unittest.TestCase):
    """Validate Miner's cumulative fatigue rule implementation."""

    def setUp(self) -> None:
        self.checker = FatigueMinerRuleChecker()

    def test_verify_passes_when_cumulative_damage_below_one(self) -> None:
        blocks = [
            FatigueCycleBlock(cycles_applied=10_000.0, cycles_to_failure=100_000.0),
            FatigueCycleBlock(cycles_applied=5_000.0, cycles_to_failure=50_000.0),
        ]

        result = self.checker.verify(blocks)

        self.assertTrue(result.passes)
        self.assertAlmostEqual(result.cumulative_damage, 0.2, places=6)
        self.assertTrue(any("Cumulative damage" in line for line in result.report))

    def test_verify_fails_when_cumulative_damage_above_one(self) -> None:
        blocks = [
            FatigueCycleBlock(cycles_applied=80_000.0, cycles_to_failure=100_000.0),
            FatigueCycleBlock(cycles_applied=30_000.0, cycles_to_failure=100_000.0),
        ]

        result = self.checker.verify(blocks)

        self.assertFalse(result.passes)
        self.assertGreater(result.cumulative_damage, 1.0)

    def test_verify_rejects_invalid_cycle_blocks(self) -> None:
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            self.checker.verify([])

        with self.assertRaisesRegex(ValueError, "Invalid cycle block values"):
            self.checker.verify([FatigueCycleBlock(cycles_applied=-1.0, cycles_to_failure=10.0)])


class CriticalBlockPathEvaluatorTest(unittest.TestCase):
    """Validate critical block path selection by minimum strength."""

    def setUp(self) -> None:
        self.evaluator = CriticalBlockPathEvaluator()
        self.material = SteelMaterialLibrary.create_material("A36")

    def test_evaluate_selects_lowest_strength_path(self) -> None:
        paths = [
            BlockShearPath(
                path_id="A",
                agv=4_000.0 * ureg.mm**2,
                anv=3_200.0 * ureg.mm**2,
                ant=1_100.0 * ureg.mm**2,
            ),
            BlockShearPath(
                path_id="B",
                agv=3_800.0 * ureg.mm**2,
                anv=2_600.0 * ureg.mm**2,
                ant=900.0 * ureg.mm**2,
            ),
        ]

        result = self.evaluator.evaluate(paths=paths, material=self.material)

        self.assertEqual(result.critical_path_id, "B")
        self.assertGreater(result.nominal_strength.to("kN").magnitude, 0.0)
        self.assertTrue(any("Critical path" in line for line in result.report))

    def test_evaluate_rejects_empty_paths(self) -> None:
        with self.assertRaisesRegex(ValueError, "paths must not be empty"):
            self.evaluator.evaluate(paths=[], material=self.material)


if __name__ == "__main__":
    unittest.main()
