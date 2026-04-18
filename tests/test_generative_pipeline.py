"""Unit tests for generative DXF+GA pipeline components."""

from __future__ import annotations

import unittest

import numpy as np

from pystructcheck.generative_pipeline import (
    FitnessFunction,
    GeneticOptimizer,
    GenerativeDesignProblem,
    SectionProfile3D,
    BIM_Parser,
)


class BIMParserToleranceMergeTest(unittest.TestCase):
    """Validate CAD tolerance cleanup behavior for near-duplicate nodes."""

    def test_merge_nodes_fuses_points_within_one_millimeter(self) -> None:
        """Nodes closer than tolerance should map to a single merged node."""
        parser = BIM_Parser()

        points = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.0005, 0.0, 0.0],
                [2.0, 0.0, 0.0],
            ],
            dtype=np.float64,
        )
        connectivity = np.array([[0, 2], [1, 2]], dtype=np.int64)

        merged_points, merged_connectivity = parser.merge_nodes(
            points,
            connectivity,
            tolerance=0.001,
        )

        self.assertEqual(merged_points.shape[0], 2)
        self.assertEqual(merged_connectivity.shape[0], 1)


class GeneticPipelineFitnessTest(unittest.TestCase):
    """Validate fitness penalties and GA convergence on simple benchmark."""

    def _build_problem(self) -> GenerativeDesignProblem:
        nodes = np.array(
            [
                [0.0, 0.0, 0.0],
                [3.0, 0.0, 0.0],
            ],
            dtype=np.float64,
        )
        connectivity = np.array([[0, 1]], dtype=np.int64)

        profiles = (
            SectionProfile3D(
                name="HEAVY",
                area=0.018,
                inertia_y=9.0e-5,
                inertia_z=9.0e-5,
                torsional_constant=2.5e-4,
                section_modulus_y=1.8e-3,
                section_modulus_z=1.8e-3,
                density=7850.0,
                yield_stress=355.0e6,
            ),
            SectionProfile3D(
                name="LIGHT",
                area=0.004,
                inertia_y=3.0e-7,
                inertia_z=3.0e-7,
                torsional_constant=4.0e-7,
                section_modulus_y=1.0e-5,
                section_modulus_z=1.0e-5,
                density=7850.0,
                yield_stress=355.0e6,
            ),
        )

        supports = {0: (True, True, True, True, True, True)}
        loads = {1: (0.0, -80000.0, 0.0, 0.0, 0.0, 0.0)}

        return GenerativeDesignProblem(
            node_coordinates=nodes,
            connectivity=connectivity,
            profiles=profiles,
            supports=supports,
            nodal_loads=loads,
            deflection_limit_ratio=360.0,
            penalty_scale=1.0e12,
            geometric_iterations=1,
        )

    def test_fitness_penalizes_noncompliant_light_profile(self) -> None:
        """Very light profile should receive large penalties for limit violations."""
        problem = self._build_problem()
        fitness = FitnessFunction(problem)

        heavy = np.array([0], dtype=np.int64)
        light = np.array([1], dtype=np.int64)

        score_heavy = fitness.evaluate(heavy)
        score_light = fitness.evaluate(light)

        self.assertLess(score_heavy, score_light)

    def test_genetic_optimizer_matches_bruteforce_best(self) -> None:
        """GA should recover same best gene as direct profile enumeration."""
        problem = self._build_problem()
        fitness = FitnessFunction(problem)

        brute_scores = [fitness.evaluate(np.array([idx], dtype=np.int64)) for idx in range(len(problem.profiles))]
        brute_best_idx = int(np.argmin(np.array(brute_scores)))

        optimizer = GeneticOptimizer(
            population_size=40,
            generations=20,
            mutation_rate=0.10,
            crossover_rate=0.80,
            elitism=2,
            tournament_size=3,
            seed=42,
        )

        result = optimizer.optimize(problem, fitness_function=fitness, verbose=False)

        self.assertEqual(int(result.best_genes[0]), brute_best_idx)


if __name__ == "__main__":
    unittest.main()
