"""Unit tests for generative pipeline utility and CLI branches."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from pystructcheck.generative_pipeline import (
    FitnessReport,
    GAResult,
    GenerativeBatchRunner,
    GenerativeDesignEngine,
    GenerativeDesignProblem,
    OptimizationJobResult,
    OptimizationJobSpec,
    ParsedWireframeModel,
    ReliabilityReport,
    SectionProfile3D,
    SensitivityEntry,
    _convert_loads,
    _convert_supports,
    _load_mapping_json,
    _normalize_input_format,
    _reliability_to_payload,
    _sensitivity_entries_to_payload,
    _write_json_document,
    build_audit_report,
    load_job_specs_from_json,
    load_profiles_from_json,
    run_cli,
)


class _FakeFitness:
    def cache_stats(self) -> dict[str, int]:
        return {"persistent_cache_hits": 0, "persistent_cache_misses": 0}


def _sample_profile() -> SectionProfile3D:
    return SectionProfile3D(
        name="SAMPLE",
        area=0.01,
        inertia_y=1.0e-5,
        inertia_z=1.0e-5,
        torsional_constant=1.0e-5,
        section_modulus_y=1.0e-4,
        section_modulus_z=1.0e-4,
        density=7850.0,
        yield_stress=355.0e6,
    )


def _sample_problem() -> GenerativeDesignProblem:
    nodes = np.array([[0.0, 0.0, 0.0], [3.0, 0.0, 0.0]], dtype=np.float64)
    connectivity = np.array([[0, 1]], dtype=np.int64)
    return GenerativeDesignProblem(
        node_coordinates=nodes,
        connectivity=connectivity,
        profiles=(_sample_profile(),),
        supports={0: (True, True, True, True, True, True)},
        nodal_loads={1: (0.0, -1000.0, 0.0, 0.0, 0.0, 0.0)},
        deflection_limit_ratio=360.0,
    )


def _sample_report() -> FitnessReport:
    return FitnessReport(
        total_weight=100.0,
        total_cost=120.0,
        total_co2=80.0,
        objective_score=90.0,
        displacement_penalty=0.0,
        yielding_penalty=0.0,
        constraint_violation_score=0.0,
        fitness_score=90.0,
        max_displacement=0.001,
        allowable_displacement=0.01,
        max_utilization_ratio=0.5,
    )


def _sample_result() -> GAResult:
    return GAResult(
        best_genes=np.array([0], dtype=np.int64),
        best_fitness=90.0,
        history_best=[90.0],
        history_mean=[95.0],
        runtime_seconds=0.15,
        evaluations=6,
    )


def _sample_parsed(traceability: dict[str, object] | None = None) -> ParsedWireframeModel:
    nodes = np.array([[0.0, 0.0, 0.0], [3.0, 0.0, 0.0]], dtype=np.float64)
    connectivity = np.array([[0, 1]], dtype=np.int64)
    return ParsedWireframeModel(
        node_coordinates=nodes,
        connectivity=connectivity,
        nodes=[],
        elements=[],
        traceability=traceability,
    )


class GenerativePipelineUtilityTest(unittest.TestCase):
    """Validate pure utility helpers without running full optimization."""

    def test_normalize_input_format_validates_values(self) -> None:
        self.assertEqual(_normalize_input_format("DXF"), "dxf")
        self.assertEqual(_normalize_input_format("sap_xml"), "sap_xml")

        with self.assertRaisesRegex(ValueError, "Unsupported input format"):
            _normalize_input_format("txt")

    def test_write_json_document_creates_nested_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            nested = Path(tmp_dir) / "nested" / "reports" / "output.json"
            _write_json_document({"status": "ok"}, nested)

            self.assertTrue(nested.exists())
            self.assertEqual(json.loads(nested.read_text(encoding="utf-8"))["status"], "ok")

    def test_load_profiles_from_json_validates_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            valid = root / "profiles.json"
            invalid = root / "invalid.json"
            malformed = root / "malformed.json"

            valid.write_text(
                json.dumps(
                    [
                        {
                            "name": "W200",
                            "area": 0.01,
                            "inertia_y": 1.0e-5,
                            "inertia_z": 1.0e-5,
                            "torsional_constant": 1.0e-5,
                            "section_modulus_y": 1.0e-4,
                            "section_modulus_z": 1.0e-4,
                            "density": 7850.0,
                            "yield_stress": 355.0e6,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            invalid.write_text(json.dumps({"name": "bad"}), encoding="utf-8")
            malformed.write_text(json.dumps(["bad"]), encoding="utf-8")

            profiles = load_profiles_from_json(valid)
            self.assertEqual(len(profiles), 1)
            self.assertEqual(profiles[0].name, "W200")

            with self.assertRaisesRegex(ValueError, "non-empty JSON list"):
                load_profiles_from_json(invalid)

            with self.assertRaisesRegex(ValueError, "must be an object"):
                load_profiles_from_json(malformed)

    def test_mapping_and_converter_helpers_validate_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            mapping_path = Path(tmp_dir) / "supports.json"
            mapping_path.write_text(json.dumps({"0": [True, True, True, True, True, True]}), encoding="utf-8")
            mapping = _load_mapping_json(mapping_path)

        supports = _convert_supports(mapping)
        self.assertIn(0, supports)

        loads = _convert_loads({"1": [0.0, -1.0, 0.0, 0.0, 0.0, 0.0]})
        self.assertIn(1, loads)

        with self.assertRaisesRegex(ValueError, "6 booleans"):
            _convert_supports({"0": [True]})

        with self.assertRaisesRegex(ValueError, "6 numeric values"):
            _convert_loads({"1": [0.0]})

    def test_payload_helpers_serialize_dataclasses(self) -> None:
        entries = [
            SensitivityEntry(
                element_index=0,
                current_profile_index=1,
                suggested_profile_index=2,
                delta_fitness=-10.0,
            )
        ]
        reliability = ReliabilityReport(
            sample_count=5,
            failure_count=1,
            failure_probability=0.2,
            mean_max_displacement=0.003,
            mean_max_utilization_ratio=0.8,
        )

        payload_entries = _sensitivity_entries_to_payload(entries)
        payload_reliability = _reliability_to_payload(reliability)

        self.assertEqual(payload_entries[0]["element_index"], 0)
        self.assertAlmostEqual(payload_reliability["failure_probability"], 0.2)


class GenerativePipelineBatchAndAuditTest(unittest.TestCase):
    """Validate audit reporting and job-spec parsing branches."""

    def test_build_audit_report_includes_optional_payloads(self) -> None:
        report = build_audit_report(
            input_format="dxf",
            model_path="model.dxf",
            result=_sample_result(),
            problem=_sample_problem(),
            report=_sample_report(),
            parsed=_sample_parsed(traceability={"source": "dxf"}),
            cache_stats={"persistent_cache_hits": 2},
            diagnostics={"reliability": {"failure_probability": 0.1}},
        )

        self.assertEqual(report["input_format"], "dxf")
        self.assertIn("traceability", report)
        self.assertIn("cache_stats", report)
        self.assertIn("diagnostics", report)

    def test_load_job_specs_supports_list_and_defaults_object(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            list_payload = root / "jobs_list.json"
            object_payload = root / "jobs_object.json"
            invalid_payload = root / "jobs_invalid.json"

            list_payload.write_text(
                json.dumps(
                    [
                        {
                            "model_path": "model.dxf",
                            "profiles": "profiles.json",
                            "supports": "supports.json",
                            "loads": "loads.json",
                        }
                    ]
                ),
                encoding="utf-8",
            )

            object_payload.write_text(
                json.dumps(
                    {
                        "defaults": {"population": 20, "input_format": "dxf"},
                        "jobs": [
                            {
                                "job_id": "job-a",
                                "model_path": "model.dxf",
                                "profiles": "profiles.json",
                                "supports": "supports.json",
                                "loads": "loads.json",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            invalid_payload.write_text(
                json.dumps(
                    {
                        "jobs": [
                            {
                                "job_id": "bad",
                                "model_path": "model.dxf",
                                "profiles": "profiles.json",
                                "supports": "supports.json",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            list_specs = load_job_specs_from_json(list_payload)
            object_specs = load_job_specs_from_json(object_payload)

            self.assertEqual(len(list_specs), 1)
            self.assertEqual(list_specs[0].job_id, "job-001")
            self.assertEqual(object_specs[0].population, 20)

            with self.assertRaisesRegex(ValueError, "missing required keys"):
                load_job_specs_from_json(invalid_payload)


class GenerativeBatchRunnerTest(unittest.TestCase):
    """Validate queue runner behavior without expensive solving."""

    def test_run_jobs_rejects_empty_input(self) -> None:
        runner = GenerativeBatchRunner(max_parallel_jobs=1)
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            runner.run_jobs([])

    def test_run_jobs_parallel_preserves_result_order(self) -> None:
        specs = [
            OptimizationJobSpec(
                job_id="A",
                model_path="m1.dxf",
                profiles_path="profiles.json",
                supports_path="supports.json",
                loads_path="loads.json",
            ),
            OptimizationJobSpec(
                job_id="B",
                model_path="m2.dxf",
                profiles_path="profiles.json",
                supports_path="supports.json",
                loads_path="loads.json",
            ),
        ]
        runner = GenerativeBatchRunner(max_parallel_jobs=2)

        def fake_execute(job: OptimizationJobSpec, *, quiet: bool) -> OptimizationJobResult:
            return OptimizationJobResult(
                job_id=job.job_id,
                success=True,
                runtime_seconds=0.1,
                best_fitness=1.0,
                output_path=None,
            )

        with patch.object(runner, "_execute_job", side_effect=fake_execute):
            results = runner.run_jobs(specs, quiet=True)

        self.assertEqual([item.job_id for item in results], ["A", "B"])

    def test_execute_job_returns_failure_payload_on_exception(self) -> None:
        runner = GenerativeBatchRunner(max_parallel_jobs=1)
        spec = OptimizationJobSpec(
            job_id="ERR",
            model_path="m1.dxf",
            profiles_path="profiles.json",
            supports_path="supports.json",
            loads_path="loads.json",
        )

        with patch("pystructcheck.generative_pipeline.load_profiles_from_json", side_effect=RuntimeError("boom")):
            result = runner._execute_job(spec, quiet=True)

        self.assertFalse(result.success)
        self.assertIn("boom", result.error or "")

    def test_execute_job_success_path_writes_outputs(self) -> None:
        runner = GenerativeBatchRunner(max_parallel_jobs=1)

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            spec = OptimizationJobSpec(
                job_id="OK",
                model_path="model.dxf",
                profiles_path="profiles.json",
                supports_path="supports.json",
                loads_path="loads.json",
                output_path=str(root / "result.json"),
                traceability_output=str(root / "traceability.json"),
                audit_output=str(root / "audit.json"),
            )

            fake_return = (
                _sample_result(),
                _sample_problem(),
                _sample_report(),
                _sample_parsed(traceability={"source_format": "dxf"}),
                _FakeFitness(),
            )

            with patch("pystructcheck.generative_pipeline.load_profiles_from_json", return_value=[_sample_profile()]):
                with patch("pystructcheck.generative_pipeline._load_mapping_json", side_effect=[{"0": [1, 1, 1, 1, 1, 1]}, {"1": [0, -1, 0, 0, 0, 0]}]):
                    with patch("pystructcheck.generative_pipeline._convert_supports", return_value={0: (True, True, True, True, True, True)}):
                        with patch("pystructcheck.generative_pipeline._convert_loads", return_value={1: (0.0, -1.0, 0.0, 0.0, 0.0, 0.0)}):
                            with patch.object(GenerativeDesignEngine, "optimize_from_model_file", return_value=fake_return):
                                result = runner._execute_job(spec, quiet=True)

            self.assertTrue(result.success)
            self.assertTrue((root / "result.json").exists())
            self.assertTrue((root / "traceability.json").exists())
            self.assertTrue((root / "audit.json").exists())


class GenerativePipelineCliTest(unittest.TestCase):
    """Validate CLI contract branches with mocked orchestration dependencies."""

    def test_run_cli_batch_mode_returns_nonzero_on_failed_jobs(self) -> None:
        fake_results = [
            OptimizationJobResult(
                job_id="ok",
                success=True,
                runtime_seconds=0.1,
                best_fitness=10.0,
                output_path=None,
            ),
            OptimizationJobResult(
                job_id="err",
                success=False,
                runtime_seconds=0.2,
                best_fitness=None,
                output_path=None,
                error="failed",
            ),
        ]

        with patch.object(GenerativeBatchRunner, "run_jobs_from_json", return_value=fake_results):
            with patch("pystructcheck.generative_pipeline._write_json_document") as write_mock:
                exit_code = run_cli(["--batch-jobs", "jobs.json", "--output", "batch_report.json", "--quiet"])

        self.assertEqual(exit_code, 1)
        write_mock.assert_called_once()

    def test_run_cli_single_mode_writes_reports_and_returns_zero(self) -> None:
        fake_return = (
            _sample_result(),
            _sample_problem(),
            _sample_report(),
            _sample_parsed(traceability={"source_format": "dxf"}),
            _FakeFitness(),
        )

        diagnostics_entries = [
            SensitivityEntry(
                element_index=0,
                current_profile_index=0,
                suggested_profile_index=0,
                delta_fitness=0.0,
            )
        ]
        diagnostics_reliability = ReliabilityReport(
            sample_count=3,
            failure_count=0,
            failure_probability=0.0,
            mean_max_displacement=0.001,
            mean_max_utilization_ratio=0.6,
        )

        with patch("pystructcheck.generative_pipeline.load_profiles_from_json", return_value=[_sample_profile()]):
            with patch("pystructcheck.generative_pipeline._load_mapping_json", side_effect=[{"0": [1, 1, 1, 1, 1, 1]}, {"1": [0, -1, 0, 0, 0, 0]}]):
                with patch("pystructcheck.generative_pipeline._convert_supports", return_value={0: (True, True, True, True, True, True)}):
                    with patch("pystructcheck.generative_pipeline._convert_loads", return_value={1: (0.0, -1.0, 0.0, 0.0, 0.0, 0.0)}):
                        with patch.object(GenerativeDesignEngine, "optimize_from_model_file", return_value=fake_return):
                            with patch("pystructcheck.generative_pipeline.DesignDiagnostics") as diagnostics_cls:
                                diagnostics = diagnostics_cls.return_value
                                diagnostics.sensitivity_by_element.return_value = diagnostics_entries
                                diagnostics.monte_carlo_reliability.return_value = diagnostics_reliability

                                with patch("pystructcheck.generative_pipeline._write_json_document") as write_mock:
                                    exit_code = run_cli(
                                        [
                                            "--model-path",
                                            "model.dxf",
                                            "--input-format",
                                            "dxf",
                                            "--profiles",
                                            "profiles.json",
                                            "--supports",
                                            "supports.json",
                                            "--loads",
                                            "loads.json",
                                            "--traceability-output",
                                            "traceability.json",
                                            "--audit-output",
                                            "audit.json",
                                            "--output",
                                            "optimization.json",
                                            "--sensitivity-top-k",
                                            "1",
                                            "--reliability-samples",
                                            "3",
                                            "--quiet",
                                        ]
                                    )

        self.assertEqual(exit_code, 0)
        self.assertGreaterEqual(write_mock.call_count, 3)


if __name__ == "__main__":
    unittest.main()
