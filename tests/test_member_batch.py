"""Unit tests for JSON-driven member batch execution."""

from __future__ import annotations

import unittest

from pystructcheck import run_member_batch
from pystructcheck.member_batch import MemberBatchTimeoutError, load_member_batch_runtime_profile


class MemberBatchExecutionTest(unittest.TestCase):
    """Validate batch input execution and result aggregation."""

    def test_batch_runs_multiple_member_checks(self) -> None:
        """A valid mixed batch should execute all cases without runtime errors."""
        payload = {
            "code": "aisc360-16",
            "cases": [
                {
                    "id": "T-01",
                    "check": "tension",
                    "material": "A36",
                    "member": {
                        "gross_area": 3000,
                        "net_area": 2600,
                        "effective_net_factor": 0.9,
                    },
                    "demand": {"tensile_demand": 350},
                },
                {
                    "id": "C-01",
                    "check": "compression",
                    "material": "A992",
                    "member": {
                        "area": 7000,
                        "k_length": 3000,
                        "radius_of_gyration": 70,
                    },
                    "demand": {"axial_demand": 900},
                },
                {
                    "id": "F-01",
                    "check": "flexure_shear",
                    "material": "A992",
                    "member": {
                        "section_family": "C",
                        "plastic_modulus": 1.2e6,
                        "elastic_section_modulus": 1.0e6,
                        "radius_of_gyration_y": 38,
                        "unbraced_length": 3200,
                        "web_area": 4600,
                        "c_b": 1.1,
                        "flange_slenderness": 9.0,
                        "web_slenderness": 72.0,
                    },
                    "demand": {
                        "moment_demand": 140,
                        "shear_demand": 350,
                    },
                },
            ],
        }

        report = run_member_batch(payload, unit_system="si")

        self.assertEqual(report["total_cases"], 3)
        self.assertEqual(report["failed_cases"], 0)
        self.assertEqual(report["executed_cases"], 3)
        self.assertEqual(len(report["cases"]), 3)
        self.assertTrue(all(item["success"] for item in report["cases"]))
        self.assertIn("run_id", report["execution"])
        self.assertGreaterEqual(report["execution"]["duration_ms"], 0.0)
        self.assertGreaterEqual(report["execution"]["throughput_cases_per_sec"], 0.0)

    def test_batch_accepts_explicit_run_id(self) -> None:
        """Explicit run_id should propagate into execution metadata for reproducibility."""
        payload = {
            "cases": [
                {
                    "id": "T-RUNID-01",
                    "check": "tension",
                    "material": "A36",
                    "member": {
                        "gross_area": 3000,
                        "net_area": 2600,
                        "effective_net_factor": 0.9,
                    },
                    "demand": {"tensile_demand": 350},
                }
            ]
        }

        report = run_member_batch(payload, unit_system="si", run_id="RUN-OBS-001")

        self.assertEqual(report["execution"]["run_id"], "RUN-OBS-001")
        self.assertEqual(report["execution"]["correlation_id"], "RUN-OBS-001")

    def test_batch_captures_case_error(self) -> None:
        """Invalid check type should be reported as failed case, not crash batch."""
        payload = {
            "cases": [
                {
                    "id": "X-01",
                    "check": "invalid_check",
                    "material": "A36",
                    "member": {"gross_area": 3000, "net_area": 2500},
                    "demand": {"tensile_demand": 200},
                }
            ]
        }

        report = run_member_batch(payload)

        self.assertEqual(report["total_cases"], 1)
        self.assertEqual(report["failed_cases"], 1)
        self.assertFalse(report["cases"][0]["success"])
        self.assertIn("Unsupported check", report["cases"][0]["error"])

    def test_batch_supports_combined_check_and_aliases(self) -> None:
        """Alias normalization should support combined axial-flexure and material name variants."""
        payload = {
            "cases": [
                {
                    "id": "PM-01",
                    "check": "combined axial flexure",
                    "profile": "W14x30",
                    "material": "A572_Gr50",
                    "member": {
                        "area": 5680,
                        "k_length": 3200,
                        "radius_of_gyration": 72,
                        "plastic_modulus_z": 1.25e6,
                        "section_modulus_z": 1.02e6,
                        "radius_of_gyration_y": 40,
                        "unbraced_length": 3600,
                        "web_area": 4900,
                        "flange_slenderness": 8.5,
                        "web_slenderness": 70,
                    },
                    "demand": {
                        "pu": 900,
                        "moment_z": 120,
                        "moment_y": 40,
                    },
                }
            ]
        }

        report = run_member_batch(payload, unit_system="si")

        self.assertEqual(report["total_cases"], 1)
        self.assertEqual(report["failed_cases"], 0)
        self.assertTrue(report["cases"][0]["success"])
        self.assertEqual(report["cases"][0]["check"], "combined_axial_flexure")

    def test_batch_autofills_area_from_profile_catalog(self) -> None:
        """Compression case should infer missing area from profile designation when catalog data is available."""
        payload = {
            "payload": {
                "cases": [
                    {
                        "id": "C-PROFILE-01",
                        "check": "compression",
                        "profile": "W12x26",
                        "material": "A992",
                        "member": {
                            "k_length": 3000,
                            "radius_of_gyration": 70,
                        },
                        "demand": {
                            "axial_demand": 900,
                        },
                    }
                ]
            }
        }

        report = run_member_batch(payload, unit_system="si")

        self.assertEqual(report["total_cases"], 1)
        self.assertEqual(report["failed_cases"], 0)
        self.assertTrue(report["cases"][0]["success"])

    def test_batch_chunked_concurrency_preserves_order(self) -> None:
        """Chunked concurrent execution should keep deterministic order and aggregate counts."""
        payload = {
            "cases": [
                {
                    "id": "T-01",
                    "check": "tension",
                    "material": "A36",
                    "member": {
                        "gross_area": 3000,
                        "net_area": 2600,
                        "effective_net_factor": 0.9,
                    },
                    "demand": {"tensile_demand": 350},
                },
                {
                    "id": "C-01",
                    "check": "compression",
                    "material": "A992",
                    "member": {
                        "area": 7000,
                        "k_length": 3000,
                        "radius_of_gyration": 70,
                    },
                    "demand": {"axial_demand": 900},
                },
                {
                    "id": "X-01",
                    "check": "invalid_check",
                    "material": "A36",
                    "member": {"gross_area": 3000, "net_area": 2500},
                    "demand": {"tensile_demand": 200},
                },
                {
                    "id": "F-01",
                    "check": "flexure_shear",
                    "material": "A992",
                    "member": {
                        "section_family": "C",
                        "plastic_modulus": 1.2e6,
                        "elastic_section_modulus": 1.0e6,
                        "radius_of_gyration_y": 38,
                        "unbraced_length": 3200,
                        "web_area": 4600,
                        "c_b": 1.1,
                        "flange_slenderness": 9.0,
                        "web_slenderness": 72.0,
                    },
                    "demand": {
                        "moment_demand": 140,
                        "shear_demand": 350,
                    },
                },
            ]
        }

        baseline = run_member_batch(payload, unit_system="si")
        scaled = run_member_batch(payload, unit_system="si", chunk_size=2, max_workers=2)

        self.assertEqual(scaled["total_cases"], baseline["total_cases"])
        self.assertEqual(scaled["failed_cases"], baseline["failed_cases"])
        self.assertEqual(scaled["passing_cases"], baseline["passing_cases"])
        self.assertEqual(scaled["not_passing_cases"], baseline["not_passing_cases"])

        self.assertEqual([c["id"] for c in scaled["cases"]], [c["id"] for c in baseline["cases"]])
        self.assertEqual([c["check"] for c in scaled["cases"]], [c["check"] for c in baseline["cases"]])
        self.assertEqual([c["success"] for c in scaled["cases"]], [c["success"] for c in baseline["cases"]])

        self.assertEqual(scaled["execution"]["chunk_size"], 2)
        self.assertEqual(scaled["execution"]["max_workers"], 2)
        self.assertEqual(scaled["execution"]["total_chunks"], 2)

    def test_batch_rejects_invalid_scaling_controls(self) -> None:
        """Scaling controls should validate worker and chunk constraints."""
        payload = {
            "cases": [
                {
                    "id": "T-01",
                    "check": "tension",
                    "material": "A36",
                    "member": {
                        "gross_area": 3000,
                        "net_area": 2600,
                        "effective_net_factor": 0.9,
                    },
                    "demand": {"tensile_demand": 350},
                }
            ]
        }

        with self.assertRaisesRegex(ValueError, "max_workers must be >= 1"):
            run_member_batch(payload, max_workers=0)

        with self.assertRaisesRegex(ValueError, "chunk_size must be >= 1"):
            run_member_batch(payload, chunk_size=0)

    def test_batch_timeout_raises_when_runtime_budget_is_exceeded(self) -> None:
        """A tiny runtime budget should abort execution with timeout error."""
        payload = {
            "cases": [
                {
                    "id": "T-TIMEOUT-01",
                    "check": "tension",
                    "material": "A36",
                    "member": {
                        "gross_area": 3000,
                        "net_area": 2600,
                        "effective_net_factor": 0.9,
                    },
                    "demand": {"tensile_demand": 350},
                }
            ]
        }

        with self.assertRaisesRegex(MemberBatchTimeoutError, "exceeded timeout"):
            run_member_batch(payload, max_duration_seconds=1e-9)

    def test_runtime_profile_loader_returns_valid_controls(self) -> None:
        """Packaged runtime profile should provide positive chunk/worker controls."""
        profile = load_member_batch_runtime_profile()

        self.assertGreaterEqual(profile.chunk_size, 1)
        self.assertGreaterEqual(profile.max_workers, 1)
        self.assertIn("member_batch_runtime_profile.json", profile.source)


if __name__ == "__main__":
    unittest.main()
