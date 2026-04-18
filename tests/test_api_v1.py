"""Unit tests for API v1 service endpoints."""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
        self.assertIn("error_code_matrix", payload)
        self.assertIn("member_batch", payload["error_code_matrix"])
        self.assertIn("PSC-MEMBER-BATCH-INPUT-001", payload["error_code_matrix"]["member_batch"])

    def test_metrics_endpoint_returns_runtime_snapshot(self) -> None:
        self.client.get("/api/v1/health", headers={"X-Correlation-ID": "metrics-seed-001"})
        response = self.client.get("/api/v1/metrics", headers={"X-Correlation-ID": "metrics-read-001"})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["api_version"], "v1")
        self.assertIn("runtime", payload)
        self.assertIn("endpoints", payload)
        self.assertIn("security_policy", payload)
        self.assertIn("security_profile", payload["security_policy"])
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
        self.assertEqual(payload["error"]["code"], "PSC-MEMBER-BATCH-INPUT-001")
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
@unittest.skipUnless(FASTAPI_AVAILABLE, "fastapi is not installed")
class ApiV1SecurityHardeningTest(unittest.TestCase):
    """Validate optional security controls introduced for production hardening."""

    @staticmethod
    def _mint_jwt(*, secret: str, claims: dict[str, object]) -> str:
        header = {"alg": "HS256", "typ": "JWT"}
        header_segment = base64.urlsafe_b64encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        header_segment = header_segment.rstrip(b"=").decode("ascii")
        payload_segment = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
        payload_segment = payload_segment.rstrip(b"=").decode("ascii")

        signature = hmac.new(
            secret.encode("utf-8"),
            f"{header_segment}.{payload_segment}".encode("ascii"),
            hashlib.sha256,
        ).digest()
        signature_segment = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
        return f"{header_segment}.{payload_segment}.{signature_segment}"

    @staticmethod
    def _valid_tension_batch_payload() -> dict[str, object]:
        return {
            "payload": {
                "cases": [
                    {
                        "id": "T-SEC-01",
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
        }

    @staticmethod
    def _valid_bolted_payload() -> dict[str, object]:
        return {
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

    def test_requires_api_key_when_configured(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(os.environ, {"PYSTRUCTCHECK_API_KEY": "psc-secret"}, clear=False):
            client = TestClient(create_app())

            unauthorized = client.post(
                "/api/v1/checks/bolted_shear",
                json=self._valid_bolted_payload(),
                headers={"X-Correlation-ID": "sec-auth-001"},
            )
            self.assertEqual(unauthorized.status_code, 401)
            unauthorized_payload = unauthorized.json()
            self.assertEqual(unauthorized_payload["error"]["code"], "PSC-AUTH-001")

            authorized = client.post(
                "/api/v1/checks/bolted_shear",
                json=self._valid_bolted_payload(),
                headers={
                    "X-Correlation-ID": "sec-auth-002",
                    "X-API-Key": "psc-secret",
                },
            )
            self.assertEqual(authorized.status_code, 200)

    def test_rejects_payload_larger_than_configured_limit(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(os.environ, {"PYSTRUCTCHECK_MAX_PAYLOAD_BYTES": "150"}, clear=False):
            client = TestClient(create_app())

            oversized_payload = {
                "payload": {
                    "cases": [
                        {
                            "id": "T-SEC-LARGE",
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
                "padding": "x" * 2048,
            }

            response = client.post(
                "/api/v1/member-batch",
                json=oversized_payload,
                headers={"X-Correlation-ID": "sec-size-001"},
            )

            self.assertEqual(response.status_code, 413)
            payload = response.json()
            self.assertEqual(payload["error"]["code"], "PSC-REQ-002")

    def test_metrics_exposes_production_security_profile(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_ENV": "production",
                "PYSTRUCTCHECK_API_KEY": "psc-prod-key",
            },
            clear=True,
        ):
            client = TestClient(create_app())

            response = client.get(
                "/api/v1/metrics",
                headers={
                    "X-Correlation-ID": "sec-metrics-001",
                    "X-API-Key": "psc-prod-key",
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["security_policy"]["deployment_env"], "production")
        self.assertEqual(payload["security_policy"]["security_profile"], "production")
        self.assertEqual(payload["security_policy"]["rate_limit_per_minute"], 60)

    def test_rejects_member_batch_when_case_limit_is_exceeded(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_MAX_BATCH_CASES": "1",
                "PYSTRUCTCHECK_MAX_BATCH_CHUNK_SIZE": "100",
                "PYSTRUCTCHECK_MAX_BATCH_WORKERS": "8",
            },
            clear=False,
        ):
            client = TestClient(create_app())

            payload = self._valid_tension_batch_payload()
            cases = payload["payload"]["cases"]
            self.assertIsInstance(cases, list)
            cases.append(
                {
                    "id": "T-SEC-02",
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
            )

            response = client.post(
                "/api/v1/member-batch",
                json=payload,
                headers={"X-Correlation-ID": "sec-batch-limit-001"},
            )

            self.assertEqual(response.status_code, 422)
            body = response.json()
            self.assertEqual(body["error"]["code"], "PSC-MEMBER-BATCH-LIMIT-001")

    def test_rejects_member_batch_when_worker_limit_is_exceeded(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_MAX_BATCH_CASES": "10",
                "PYSTRUCTCHECK_MAX_BATCH_CHUNK_SIZE": "10",
                "PYSTRUCTCHECK_MAX_BATCH_WORKERS": "2",
            },
            clear=False,
        ):
            client = TestClient(create_app())

            response = client.post(
                "/api/v1/member-batch",
                json={
                    **self._valid_tension_batch_payload(),
                    "max_workers": 3,
                },
                headers={"X-Correlation-ID": "sec-batch-limit-002"},
            )

            self.assertEqual(response.status_code, 422)
            body = response.json()
            self.assertEqual(body["error"]["code"], "PSC-MEMBER-BATCH-LIMIT-002")

    def test_rejects_member_batch_when_chunk_limit_is_exceeded(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_MAX_BATCH_CASES": "10",
                "PYSTRUCTCHECK_MAX_BATCH_CHUNK_SIZE": "1",
                "PYSTRUCTCHECK_MAX_BATCH_WORKERS": "4",
            },
            clear=False,
        ):
            client = TestClient(create_app())

            response = client.post(
                "/api/v1/member-batch",
                json={
                    **self._valid_tension_batch_payload(),
                    "chunk_size": 2,
                },
                headers={"X-Correlation-ID": "sec-batch-limit-003"},
            )

            self.assertEqual(response.status_code, 422)
            body = response.json()
            self.assertEqual(body["error"]["code"], "PSC-MEMBER-BATCH-LIMIT-003")

    def test_member_batch_timeout_maps_to_http_408(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app
        from pystructcheck.member_batch import MemberBatchTimeoutError

        with patch.dict(os.environ, {"PYSTRUCTCHECK_BATCH_TIMEOUT_SECONDS": "2.0"}, clear=False):
            with patch("pystructcheck.api.run_member_batch", side_effect=MemberBatchTimeoutError("slow batch")):
                client = TestClient(create_app())

                response = client.post(
                    "/api/v1/member-batch",
                    json=self._valid_tension_batch_payload(),
                    headers={"X-Correlation-ID": "sec-batch-timeout-001"},
                )

        self.assertEqual(response.status_code, 408)
        body = response.json()
        self.assertEqual(body["error"]["code"], "PSC-TIME-001")

    def test_requires_jwt_when_configured(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_API_KEY": "",
                "PYSTRUCTCHECK_JWT_SECRETS": "jwt-primary",
                "PYSTRUCTCHECK_JWT_HEADER": "Authorization",
                "PYSTRUCTCHECK_JWT_PREFIX": "Bearer",
            },
            clear=False,
        ):
            client = TestClient(create_app())

            unauthorized = client.post(
                "/api/v1/checks/bolted_shear",
                json=self._valid_bolted_payload(),
                headers={"X-Correlation-ID": "sec-jwt-001"},
            )
            self.assertEqual(unauthorized.status_code, 401)
            self.assertEqual(unauthorized.json()["error"]["code"], "PSC-AUTH-001")

            token = self._mint_jwt(
                secret="jwt-primary",
                claims={"sub": "engineer-01", "exp": 4_000_000_000},
            )
            authorized = client.post(
                "/api/v1/checks/bolted_shear",
                json=self._valid_bolted_payload(),
                headers={
                    "X-Correlation-ID": "sec-jwt-002",
                    "Authorization": f"Bearer {token}",
                },
            )
            self.assertEqual(authorized.status_code, 200)

    def test_jwt_secret_rotation_accepts_previous_secret(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_API_KEY": "",
                "PYSTRUCTCHECK_JWT_SECRETS": "jwt-new,jwt-old",
                "PYSTRUCTCHECK_JWT_HEADER": "Authorization",
                "PYSTRUCTCHECK_JWT_PREFIX": "Bearer",
            },
            clear=False,
        ):
            client = TestClient(create_app())

            legacy_token = self._mint_jwt(
                secret="jwt-old",
                claims={"sub": "engineer-legacy", "exp": 4_000_000_000},
            )
            response = client.post(
                "/api/v1/checks/bolted_shear",
                json=self._valid_bolted_payload(),
                headers={
                    "X-Correlation-ID": "sec-jwt-rotate-001",
                    "Authorization": f"Bearer {legacy_token}",
                },
            )

            self.assertEqual(response.status_code, 200)

    def test_rejects_expired_jwt(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(
            os.environ,
            {
                "PYSTRUCTCHECK_API_KEY": "",
                "PYSTRUCTCHECK_JWT_SECRETS": "jwt-primary",
                "PYSTRUCTCHECK_JWT_HEADER": "Authorization",
                "PYSTRUCTCHECK_JWT_PREFIX": "Bearer",
            },
            clear=False,
        ):
            client = TestClient(create_app())

            expired_token = self._mint_jwt(
                secret="jwt-primary",
                claims={"sub": "engineer-expired", "exp": 1},
            )
            response = client.post(
                "/api/v1/checks/bolted_shear",
                json=self._valid_bolted_payload(),
                headers={
                    "X-Correlation-ID": "sec-jwt-exp-001",
                    "Authorization": f"Bearer {expired_token}",
                },
            )

            self.assertEqual(response.status_code, 401)
            payload = response.json()
            self.assertEqual(payload["error"]["code"], "PSC-AUTH-001")
            self.assertIn("expired", str(payload["error"].get("details", {})))

    def test_rate_limit_rejects_excessive_requests(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with patch.dict(os.environ, {"PYSTRUCTCHECK_RATE_LIMIT_PER_MINUTE": "1"}, clear=False):
            client = TestClient(create_app())

            first = client.get("/api/v1/checks", headers={"X-Correlation-ID": "sec-rate-001"})
            self.assertEqual(first.status_code, 200)

            second = client.get("/api/v1/checks", headers={"X-Correlation-ID": "sec-rate-002"})
            self.assertEqual(second.status_code, 429)
            second_payload = second.json()
            self.assertEqual(second_payload["error"]["code"], "PSC-RATE-001")

    def test_rejects_runtime_profile_path_outside_allowed_roots(self) -> None:
        from fastapi.testclient import TestClient

        from pystructcheck.api import create_app

        with tempfile.TemporaryDirectory() as allowed_dir, tempfile.TemporaryDirectory() as blocked_dir:
            blocked_profile = Path(blocked_dir) / "runtime_profile.json"
            blocked_profile.write_text(
                '{"recommended": {"chunk_size": 10, "max_workers": 2}}',
                encoding="utf-8",
            )

            with patch.dict(
                os.environ,
                {"PYSTRUCTCHECK_ALLOWED_PATHS": allowed_dir},
                clear=False,
            ):
                client = TestClient(create_app())

                payload = self._valid_tension_batch_payload()
                payload["use_runtime_profile"] = True
                payload["runtime_profile_source"] = str(blocked_profile)

                response = client.post(
                    "/api/v1/member-batch",
                    json=payload,
                    headers={"X-Correlation-ID": "sec-path-001"},
                )

                self.assertEqual(response.status_code, 422)
                body = response.json()
                self.assertEqual(body["error"]["code"], "PSC-MEMBER-BATCH-INPUT-001")
                self.assertIn("outside allowed roots", body["error"]["message"])


if __name__ == "__main__":
    unittest.main()
