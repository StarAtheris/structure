"""Unit tests for enterprise extensions in generative pipeline."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from pystructcheck.generative_pipeline import (
    BIM_Parser,
    DesignDiagnostics,
    FitnessFunction,
    GenerativeDesignProblem,
    SectionProfile3D,
    load_job_specs_from_json,
)


class GenerativeEnterpriseFeaturesTest(unittest.TestCase):
    """Validate enterprise-grade generative features for robustness."""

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
                cost_per_kg=1.4,
                co2_per_kg=1.9,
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
                cost_per_kg=1.0,
                co2_per_kg=1.6,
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
            objective_weights={"weight": 1.0, "cost": 0.25, "co2": 0.15},
        )

    def test_sap_xml_parser_builds_traceable_model(self) -> None:
        """SAP-like XML should parse into connectivity with traceability info."""
        xml_payload = """<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<Model>
  <Nodes>
    <Node id=\"N1\" x=\"0.0\" y=\"0.0\" z=\"0.0\" />
    <Node id=\"N2\" x=\"6.0\" y=\"0.0\" z=\"0.0\" />
    <Node id=\"N3\" x=\"0.0\" y=\"4.0\" z=\"0.0\" />
    <Node id=\"N4\" x=\"6.0\" y=\"4.0\" z=\"0.0\" />
  </Nodes>
  <Frames>
    <Frame id=\"E1\" i=\"N1\" j=\"N2\" />
    <Frame id=\"E2\" i=\"N3\" j=\"N4\" />
    <Frame id=\"E3\" i=\"N1\" j=\"N3\" />
    <Frame id=\"E4\" i=\"N2\" j=\"N4\" />
  </Frames>
</Model>
"""

        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = Path(tmpdir) / "model.xml"
            xml_path.write_text(xml_payload, encoding="utf-8")

            parsed = BIM_Parser().parse_model(
                xml_path,
                input_format="sap_xml",
                merge_tolerance=1.0e-6,
            )

        self.assertEqual(parsed.node_coordinates.shape[0], 4)
        self.assertEqual(parsed.connectivity.shape[0], 4)
        self.assertIsNotNone(parsed.traceability)
        assert parsed.traceability is not None
        self.assertEqual(parsed.traceability["source_format"], "sap_xml")
        self.assertEqual(parsed.traceability["merged_node_count"], 4)
        self.assertEqual(parsed.traceability["merged_element_count"], 4)

    def test_load_job_specs_applies_defaults(self) -> None:
        """Batch jobs loader should merge defaults and per-job overrides."""
        payload = {
            "defaults": {
                "input_format": "dxf",
                "population": 50,
                "parallel_workers": 4,
                "objective_weights": {"weight": 1.0, "cost": 0.2, "co2": 0.1},
            },
            "jobs": [
                {
                    "job_id": "sap_case",
                    "model_path": "models/case.xml",
                    "profiles": "profiles.json",
                    "supports": "supports.json",
                    "loads": "loads.json",
                    "input_format": "sap_xml",
                }
            ],
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            batch_path = Path(tmpdir) / "jobs.json"
            batch_path.write_text(json.dumps(payload), encoding="utf-8")
            specs = load_job_specs_from_json(batch_path)

        self.assertEqual(len(specs), 1)
        spec = specs[0]
        self.assertEqual(spec.job_id, "sap_case")
        self.assertEqual(spec.input_format, "sap_xml")
        self.assertEqual(spec.population, 50)
        self.assertEqual(spec.parallel_workers, 4)
        self.assertAlmostEqual(spec.objective_weights["cost"], 0.2)

    def test_persistent_cache_reuses_fitness_across_instances(self) -> None:
        """SQLite fitness cache should be reusable between FitnessFunction instances."""
        problem = self._build_problem()
        genes = np.array([0], dtype=np.int64)

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "fitness_cache.sqlite"

            first_fitness = FitnessFunction(problem, persistent_cache_path=cache_path)
            score_a = first_fitness.evaluate(genes)

            second_fitness = FitnessFunction(problem, persistent_cache_path=cache_path)
            score_b = second_fitness.evaluate(genes)

        self.assertAlmostEqual(score_a, score_b)
        self.assertEqual(second_fitness.cache_stats()["persistent_cache_hits"], 1)

    def test_diagnostics_generate_sensitivity_and_reliability(self) -> None:
        """Diagnostics should produce bounded reliability and ranked sensitivity."""
        problem = self._build_problem()
        genes = np.array([0], dtype=np.int64)

        diagnostics = DesignDiagnostics(problem)
        sensitivity = diagnostics.sensitivity_by_element(genes, top_k=1)
        reliability = diagnostics.monte_carlo_reliability(genes, samples=6, seed=123)

        self.assertEqual(len(sensitivity), 1)
        self.assertEqual(reliability.sample_count, 6)
        self.assertGreaterEqual(reliability.failure_probability, 0.0)
        self.assertLessEqual(reliability.failure_probability, 1.0)


if __name__ == "__main__":
    unittest.main()
