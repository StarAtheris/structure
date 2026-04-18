"""Unit tests for API v1 service endpoints."""

from __future__ import annotations

import importlib.util
import unittest

FASTAPI_AVAILABLE = importlib.util.find_spec("fastapi") is not None


@unittest.skipUnless(FASTAPI_AVAILABLE, "fastapi is not installed")
class ApiV1ServiceTest(unittest.TestCase):
    """Validate API v1 health/version and verification endpoints."""

    @classmethod
    def setUpClass(cls) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        cls.client = TestClient(create_app())

    def test_health_endpoint_returns_ok(self) -> None:
        response = self.client.get("/api/v1/health", headers={"X-Correlation-ID": "health-corr-001"})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["api_version"], "v1")
        self.assertEqual(payload["contract_version"], "2026-04-v1")
        self.assertEqual(response.headers.get("x-correlation-id"), "health-corr-001")

    def test_version_endpoint_returns_package_metadata(self) -> None:
        response = self.client.get("/api/v1/version")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["package"], "pystructcheck")
        self.assertIn("package_version", payload)
        self.assertEqual(payload["contract_version"], "2026-04-v1")
        self.assertIn("2026-04-v1", payload["supported_contract_versions"])

    def test_checks_endpoint_includes_member_scope(self) -> None:
        response = self.client.get("/api/v1/checks")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("available_connection_checks", payload)
        self.assertIn("available_member_checks", payload)
        self.assertIn("moment_connection", payload["available_connection_checks"])
        self.assertIn("base_plate", payload["available_connection_checks"])
        self.assertIn("tension", payload["available_member_checks"])
        self.assertEqual(payload["member_check_endpoint"], "/api/v1/member-checks/{check_type}")
        self.assertEqual(payload["metrics_endpoint"], "/api/v1/metrics")
        self.assertEqual(payload["contract_version"], "2026-04-v1")
        self.assertIn("2026-04-v1", payload["supported_contract_versions"])

    def test_metrics_endpoint_returns_runtime_snapshot(self) -> None:
        self.client.get("/api/v1/health", headers={"X-Correlation-ID": "metrics-seed-001"})
        response = self.client.get("/api/v1/metrics", headers={"X-Correlation-ID": "metrics-read-001"})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["api_version"], "v1")
        self.assertIn("runtime", payload)
        self.assertIn("endpoints", payload)
        self.assertGreaterEqual(payload["runtime"]["total_requests"], 2)
        self.assertIn("/api/v1/health", payload["endpoints"])
        self.assertEqual(response.headers.get("x-correlation-id"), "metrics-read-001")

    def test_member_batch_endpoint_executes_payload(self) -> None:
        request_payload = {
            "payload": {
                "cases": [
                    {
                        "id": "T-API-01",
                        "check": "tension",
                        "material": "A36",
                        "member": {
                            "gross_area": 3200,
                            "net_area": 2800,
                            "effective_net_factor": 0.9,
                        },
                        "demand": {
                            "tensile_demand": 380,
                        },
                    }
                ]
            },
            "unit_system": "si",
            "include_alternate": True,
            "chunk_size": 1,
            "max_workers": 2,
        }

        response = self.client.post(
            "/api/v1/member-batch",
            json=request_payload,
            headers={"X-Correlation-ID": "batch-corr-001"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["contract_version"], "2026-04-v1")
        self.assertEqual(payload["correlation_id"], "batch-corr-001")
        self.assertEqual(payload["result"]["total_cases"], 1)
        self.assertEqual(payload["result"]["failed_cases"], 0)
        self.assertEqual(payload["result"]["execution"]["run_id"], "batch-corr-001")
        self.assertEqual(payload["result"]["execution"]["correlation_id"], "batch-corr-001")
        self.assertEqual(payload["result"]["execution"]["chunk_size"], 1)
        self.assertEqual(payload["result"]["execution"]["max_workers"], 2)
        self.assertGreater(payload["result"]["execution"]["duration_ms"], 0.0)
        self.assertEqual(response.headers.get("x-correlation-id"), "batch-corr-001")

    def test_member_batch_endpoint_rejects_invalid_scaling_controls(self) -> None:
        request_payload = {
            "payload": {
                "cases": [
                    {
                        "id": "T-API-01",
                        "check": "tension",
                        "material": "A36",
                        "member": {
                            "gross_area": 3200,
                            "net_area": 2800,
                            "effective_net_factor": 0.9,
                        },
                        "demand": {
                            "tensile_demand": 380,
                        },
                    }
                ]
            },
            "unit_system": "si",
            "max_workers": 0,
        }

        response = self.client.post(
            "/api/v1/member-batch",
            json=request_payload,
            headers={"X-Correlation-ID": "batch-corr-err-001"},
        )

        self.assertEqual(response.status_code, 422)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["correlation_id"], "batch-corr-err-001")
        self.assertEqual(payload["error"]["code"], "PSC-MEMBER-BATCH-001")
        self.assertIn("max_workers must be >= 1", payload["error"]["message"])
        self.assertEqual(response.headers.get("x-correlation-id"), "batch-corr-err-001")

    def test_member_batch_endpoint_can_use_runtime_profile(self) -> None:
        from pystructcheck.member_batch import load_member_batch_runtime_profile

        runtime_profile = load_member_batch_runtime_profile()
        request_payload = {
            "payload": {
                "cases": [
                    {
                        "id": "T-API-PROFILE-01",
                        "check": "tension",
                        "material": "A36",
                        "member": {
                            "gross_area": 3200,
                            "net_area": 2800,
                            "effective_net_factor": 0.9,
                        },
                        "demand": {
                            "tensile_demand": 380,
                        },
                    }
                ]
            },
            "unit_system": "si",
            "use_runtime_profile": True,
        }

        response = self.client.post(
            "/api/v1/member-batch",
            json=request_payload,
            headers={"X-Correlation-ID": "batch-corr-profile-001"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["result"]["execution"]["chunk_size"], runtime_profile.chunk_size)
        self.assertEqual(payload["result"]["execution"]["max_workers"], runtime_profile.max_workers)

    def test_bolted_shear_endpoint_executes_check(self) -> None:
        request_payload = {
            "unit_system": "si",
            "include_alternate": True,
            "inputs": {
                "material": "A36",
                "shear_demand": 180,
                "bolt": {
                    "diameter": 19,
                    "ultimate_strength": 825,
                    "number_of_bolts": 4,
                    "shear_planes_per_bolt": 1,
                    "threads_in_shear_plane": True,
                },
                "plate": {
                    "thickness": 10,
                    "width": 140,
                    "edge_distance": 40,
                    "bolt_spacing": 70,
                    "bolts_in_line": 2,
                },
                "deformation_considered": True,
            },
        }

        response = self.client.post(
            "/api/v1/checks/bolted_shear",
            json=request_payload,
            headers={"X-Correlation-ID": "check-corr-001"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["contract_version"], "2026-04-v1")
        self.assertEqual(payload["correlation_id"], "check-corr-001")
        self.assertIn("demand_capacity_ratio", payload["result"])
        self.assertEqual(response.headers.get("x-correlation-id"), "check-corr-001")

    def test_moment_connection_endpoint_executes_check(self) -> None:
        request_payload = {
            "unit_system": "si",
            "include_alternate": True,
            "inputs": {
                "connection": {
                    "plate_thickness": 25,
                    "bolt_row_spacing": 160,
                    "lever_arm": 300,
                },
                "moment_demand": 140,
            },
        }

        response = self.client.post(
            "/api/v1/checks/moment_connection",
            json=request_payload,
            headers={"X-Correlation-ID": "moment-corr-001"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["correlation_id"], "moment-corr-001")
        self.assertIn("demand_capacity_ratio", payload["result"])

    def test_base_plate_endpoint_executes_check(self) -> None:
        request_payload = {
            "unit_system": "si",
            "include_alternate": True,
            "inputs": {
                "base_plate": {
                    "plate_width": 350,
                    "plate_length": 400,
                    "plate_thickness": 30,
                    "anchor_diameter": 24,
                },
                "axial_demand": 1200,
                "moment_demand": 45,
                "shear_demand": 120,
            },
        }

        response = self.client.post(
            "/api/v1/checks/base_plate",
            json=request_payload,
            headers={"X-Correlation-ID": "baseplate-corr-001"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["correlation_id"], "baseplate-corr-001")
        self.assertIn("demand_capacity_ratio", payload["result"])

    def test_member_check_endpoint_executes_tension(self) -> None:
        request_payload = {
            "unit_system": "si",
            "include_alternate": True,
            "run_id": "RUN-MEMBER-001",
            "material": "A36",
            "member": {
                "gross_area": 3200,
                "net_area": 2800,
                "effective_net_factor": 0.9,
            },
            "demand": {
                "tensile_demand": 380,
            },
        }

        response = self.client.post(
            "/api/v1/member-checks/tension",
            json=request_payload,
            headers={"X-Correlation-ID": "member-corr-001"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["contract_version"], "2026-04-v1")
        self.assertEqual(payload["correlation_id"], "member-corr-001")
        self.assertEqual(payload["result"]["check"], "tension")
        self.assertEqual(payload["result"]["execution"]["run_id"], "RUN-MEMBER-001")
        self.assertIn("demand_capacity_ratio", payload["result"])
        self.assertIn("result", payload["result"])
        self.assertEqual(response.headers.get("x-correlation-id"), "member-corr-001")

    def test_member_check_endpoint_rejects_unsupported_check(self) -> None:
        request_payload = {
            "unit_system": "si",
            "material": "A36",
            "member": {
                "gross_area": 3200,
                "net_area": 2800,
            },
            "demand": {
                "tensile_demand": 200,
            },
        }

        response = self.client.post(
            "/api/v1/member-checks/invalid",
            json=request_payload,
            headers={"X-Correlation-ID": "member-corr-err-001"},
        )

        self.assertEqual(response.status_code, 422)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["correlation_id"], "member-corr-err-001")
        self.assertEqual(payload["error"]["code"], "PSC-MEMBER-CHECK-001")
        self.assertIn("Unsupported member check", payload["error"]["message"])
        self.assertEqual(response.headers.get("x-correlation-id"), "member-corr-err-001")

    def test_member_check_endpoint_rejects_unsupported_contract_version(self) -> None:
        request_payload = {
            "contract_version": "legacy-v0",
            "unit_system": "si",
            "material": "A36",
            "member": {
                "gross_area": 3200,
                "net_area": 2800,
                "effective_net_factor": 0.9,
            },
            "demand": {
                "tensile_demand": 200,
            },
        }

        response = self.client.post(
            "/api/v1/member-checks/tension",
            json=request_payload,
            headers={"X-Correlation-ID": "member-corr-contract-001"},
        )

        self.assertEqual(response.status_code, 422)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["correlation_id"], "member-corr-contract-001")
        self.assertEqual(payload["error"]["code"], "PSC-CONTRACT-001")
        self.assertIn("Unsupported contract_version", payload["error"]["message"])
        self.assertEqual(response.headers.get("x-correlation-id"), "member-corr-contract-001")

    def test_checks_endpoint_rejects_unknown_payload_fields(self) -> None:
        request_payload = {
            "unit_system": "si",
            "include_alternate": True,
            "unexpected": "value",
            "inputs": {
                "material": "A36",
                "shear_demand": 180,
                "bolt": {
                    "diameter": 19,
                    "ultimate_strength": 825,
                    "number_of_bolts": 4,
                    "shear_planes_per_bolt": 1,
                    "threads_in_shear_plane": True,
                },
                "plate": {
                    "thickness": 10,
                    "width": 140,
                    "edge_distance": 40,
                    "bolt_spacing": 70,
                    "bolts_in_line": 2,
                },
                "deformation_considered": True,
            },
        }

        response = self.client.post(
            "/api/v1/checks/bolted_shear",
            json=request_payload,
            headers={"X-Correlation-ID": "check-corr-val-001"},
        )

        self.assertEqual(response.status_code, 422)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["correlation_id"], "check-corr-val-001")
        self.assertEqual(payload["error"]["code"], "PSC-VAL-001")
        self.assertEqual(payload["error"]["message"], "Payload validation error.")
        self.assertEqual(response.headers.get("x-correlation-id"), "check-corr-val-001")


if __name__ == "__main__":
    unittest.main()
