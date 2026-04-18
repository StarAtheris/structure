"""HTTP API v1 service for PyStructCheck."""

from __future__ import annotations

import argparse
import json
import logging
import re
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version as package_version
from threading import Lock
from time import perf_counter
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .catalogs import LocalProfileCatalog
from .checks import Bolt, CheckerFactory, Material, Plate, Weld
from .checks import ColumnBasePlate, EndPlateConnection
from .materials import SteelMaterialLibrary
from .member_batch import MemberBatchInputError, load_member_batch_runtime_profile, run_member_batch
from .models import SteelMaterialModel
from .units import UnitSystem, parse_unit_system, unit_set_for, ureg

PACKAGE_NAME = "pystructcheck"
API_VERSION = "v1"
CONTRACT_VERSION = "2026-04-v1"
SUPPORTED_CONTRACT_VERSIONS = (CONTRACT_VERSION,)
MEMBER_UNIT_CHECKS = (
    "tension",
    "compression",
    "flexure_shear",
    "combined_axial_flexure",
)

API_LOGGER = logging.getLogger("pystructcheck.api")
_API_METRICS_LOCK = Lock()
_API_METRICS: dict[str, Any] = {
    "started_at_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    "started_perf": perf_counter(),
    "total_requests": 0,
    "total_errors": 0,
    "total_latency_ms": 0.0,
    "endpoints": {},
}


class ApiModel(BaseModel):
    """Base model using strict payload validation semantics."""

    model_config = ConfigDict(extra="forbid")


class HealthResponse(ApiModel):
    """Health-check response payload."""

    status: str
    service: str
    api_version: str
    contract_version: str
    timestamp_utc: str


class VersionResponse(ApiModel):
    """Service and package version response payload."""

    package: str
    package_version: str
    api_version: str
    contract_version: str
    supported_contract_versions: list[str]


class MemberBatchApiRequest(ApiModel):
    """Request body for member-batch endpoint."""

    contract_version: str = CONTRACT_VERSION
    payload: dict[str, Any]
    unit_system: UnitSystem | str = UnitSystem.SI.value
    include_alternate: bool = True
    profile_source: str | None = None
    chunk_size: int | None = None
    max_workers: int = 1
    run_id: str | None = None
    use_runtime_profile: bool = False
    runtime_profile_source: str | None = None


class MemberCheckApiRequest(ApiModel):
    """Request body for unitary member-check endpoint."""

    contract_version: str = CONTRACT_VERSION
    code_name: str | None = None
    unit_system: UnitSystem | str = UnitSystem.SI.value
    include_alternate: bool = True
    case_id: str = "member-case-1"
    material: str | dict[str, Any] = "A36"
    member: dict[str, Any]
    demand: dict[str, Any]
    profile: str | None = None
    profile_source: str | None = None
    run_id: str | None = None


class CheckApiRequest(ApiModel):
    """Request body for unitary connection-check endpoint."""

    contract_version: str = CONTRACT_VERSION
    code_name: str | None = None
    unit_system: UnitSystem | str = UnitSystem.SI.value
    include_alternate: bool = True
    inputs: dict[str, Any] = Field(default_factory=dict)


class ApiExecutionResponse(ApiModel):
    """Common execution response envelope."""

    success: bool
    message: str
    api_version: str
    contract_version: str
    correlation_id: str | None = None
    result: dict[str, Any] | None = None


class ChecksDiscoveryResponse(ApiModel):
    """Discovery response for API checks and contract metadata."""

    api_version: str
    contract_version: str
    supported_contract_versions: list[str]
    available_connection_checks: list[str]
    available_member_checks: list[str]
    member_check_endpoint: str
    member_batch_endpoint: str
    metrics_endpoint: str


class ApiErrorDetail(ApiModel):
    """Normalized API error detail."""

    code: str
    message: str
    details: Any | None = None


class ApiErrorResponse(ApiModel):
    """Standardized API error envelope."""

    success: bool = False
    api_version: str = API_VERSION
    contract_version: str = CONTRACT_VERSION
    correlation_id: str | None = None
    error: ApiErrorDetail


class ApiMetricsResponse(ApiModel):
    """Runtime observability snapshot for simple operational dashboards."""

    api_version: str
    contract_version: str
    timestamp_utc: str
    runtime: dict[str, Any]
    endpoints: dict[str, dict[str, Any]]


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _resolve_package_version() -> str:
    try:
        return package_version(PACKAGE_NAME)
    except PackageNotFoundError:
        return "unknown"


def _request_correlation_id(request: Request) -> str | None:
    raw = getattr(request.state, "correlation_id", None)
    if isinstance(raw, str):
        normalized = raw.strip()
        if normalized:
            return normalized
    return None


def _log_api_event(event: str, **fields: Any) -> None:
    payload: dict[str, Any] = {
        "event": event,
        "timestamp_utc": _now_utc_iso(),
        **fields,
    }
    API_LOGGER.info(json.dumps(payload, sort_keys=True, default=str))


def _record_api_metrics(*, path: str, status_code: int, latency_ms: float) -> None:
    with _API_METRICS_LOCK:
        _API_METRICS["total_requests"] += 1
        _API_METRICS["total_latency_ms"] += latency_ms
        if status_code >= 400:
            _API_METRICS["total_errors"] += 1

        endpoints = _API_METRICS["endpoints"]
        endpoint_stats = endpoints.setdefault(
            path,
            {
                "requests": 0,
                "errors": 0,
                "total_latency_ms": 0.0,
                "max_latency_ms": 0.0,
            },
        )
        endpoint_stats["requests"] += 1
        endpoint_stats["total_latency_ms"] += latency_ms
        endpoint_stats["max_latency_ms"] = max(endpoint_stats["max_latency_ms"], latency_ms)
        if status_code >= 400:
            endpoint_stats["errors"] += 1


def _api_metrics_snapshot() -> dict[str, Any]:
    now_perf = perf_counter()
    with _API_METRICS_LOCK:
        started_perf = float(_API_METRICS["started_perf"])
        uptime_seconds = max(0.0, now_perf - started_perf)
        total_requests = int(_API_METRICS["total_requests"])
        total_errors = int(_API_METRICS["total_errors"])
        total_latency_ms = float(_API_METRICS["total_latency_ms"])

        avg_latency_ms = (total_latency_ms / total_requests) if total_requests > 0 else 0.0
        throughput_rps = (total_requests / uptime_seconds) if uptime_seconds > 0 else 0.0
        error_rate_percent = (total_errors * 100.0 / total_requests) if total_requests > 0 else 0.0

        endpoint_snapshot: dict[str, dict[str, Any]] = {}
        for endpoint, stats in dict(_API_METRICS["endpoints"]).items():
            requests = int(stats["requests"])
            errors = int(stats["errors"])
            endpoint_total_latency = float(stats["total_latency_ms"])
            endpoint_snapshot[endpoint] = {
                "requests": requests,
                "errors": errors,
                "error_rate_percent": round((errors * 100.0 / requests) if requests > 0 else 0.0, 3),
                "avg_latency_ms": round((endpoint_total_latency / requests) if requests > 0 else 0.0, 3),
                "max_latency_ms": round(float(stats["max_latency_ms"]), 3),
            }

        return {
            "runtime": {
                "started_at_utc": str(_API_METRICS["started_at_utc"]),
                "uptime_seconds": round(uptime_seconds, 3),
                "total_requests": total_requests,
                "total_errors": total_errors,
                "error_rate_percent": round(error_rate_percent, 3),
                "avg_latency_ms": round(avg_latency_ms, 3),
                "throughput_rps": round(throughput_rps, 3),
            },
            "endpoints": endpoint_snapshot,
        }


def _api_http_exception(
    *,
    status_code: int,
    code: str,
    message: str,
    details: Any | None = None,
) -> HTTPException:
    detail: dict[str, Any] = {
        "code": code,
        "message": message,
    }
    if details is not None:
        detail["details"] = details
    return HTTPException(status_code=status_code, detail=detail)


def _build_success_response(
    *,
    message: str,
    result: dict[str, Any],
    correlation_id: str | None = None,
) -> ApiExecutionResponse:
    return ApiExecutionResponse(
        success=True,
        message=message,
        api_version=API_VERSION,
        contract_version=CONTRACT_VERSION,
        correlation_id=correlation_id,
        result=result,
    )


def _build_error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: Any | None = None,
    correlation_id: str | None = None,
) -> JSONResponse:
    payload = ApiErrorResponse(
        correlation_id=correlation_id,
        error=ApiErrorDetail(
            code=code,
            message=message,
            details=details,
        )
    )
    response = JSONResponse(status_code=status_code, content=payload.model_dump())
    if correlation_id:
        response.headers["X-Correlation-ID"] = correlation_id
    return response


def _ensure_contract_version(contract_version: str) -> None:
    normalized = contract_version.strip()
    if normalized in SUPPORTED_CONTRACT_VERSIONS:
        return

    raise _api_http_exception(
        status_code=422,
        code="PSC-CONTRACT-001",
        message=(
            f"Unsupported contract_version '{contract_version}'. "
            f"Supported values: {', '.join(SUPPORTED_CONTRACT_VERSIONS)}."
        ),
        details={
            "supported_contract_versions": list(SUPPORTED_CONTRACT_VERSIONS),
        },
    )


def _require_mapping(raw: Any, *, name: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"'{name}' must be an object.")
    return raw


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and value.strip() == ""


def _to_quantity(raw: Any, *, default_unit: str, field_name: str):
    if isinstance(raw, (int, float)):
        return float(raw) * ureg(default_unit)

    if isinstance(raw, str):
        try:
            return ureg.Quantity(raw)
        except Exception as exc:
            raise ValueError(f"Invalid quantity string for '{field_name}': {raw}") from exc

    if isinstance(raw, dict):
        if "value" not in raw or "unit" not in raw:
            raise ValueError(f"Quantity object for '{field_name}' must define 'value' and 'unit'.")
        return float(raw["value"]) * ureg(str(raw["unit"]))

    raise ValueError(
        f"Unsupported quantity format for '{field_name}'. Use number, string or {{value, unit}} object."
    )


def _canonicalize_material_name(name: str) -> str:
    cleaned = re.sub(r"[_\-]+", " ", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    candidate_slug = re.sub(r"[^a-z0-9]+", "", cleaned.lower())

    for grade in SteelMaterialLibrary.available_grades():
        if re.sub(r"[^a-z0-9]+", "", grade.lower()) == candidate_slug:
            return grade

    return cleaned


def _resolve_profile_catalog(profile_source: str | None) -> LocalProfileCatalog | None:
    if _is_missing(profile_source):
        return None
    return LocalProfileCatalog.from_path(str(profile_source).strip())


def _resolve_material(raw: Any, *, default_stress_unit: str) -> Material:
    if isinstance(raw, str):
        grade = SteelMaterialLibrary.create_material(_canonicalize_material_name(raw))
        return Material(
            name=grade.name,
            fy=grade.fy,
            fu=grade.fu,
            elastic_modulus=grade.elastic_modulus,
        )

    data = _require_mapping(raw, name="inputs.material")
    if "fy" not in data and "fu" not in data and "name" in data:
        grade = SteelMaterialLibrary.create_material(_canonicalize_material_name(str(data["name"])))
        return Material(
            name=grade.name,
            fy=grade.fy,
            fu=grade.fu,
            elastic_modulus=grade.elastic_modulus,
        )

    name = str(data.get("name", "Custom steel"))
    fy = _to_quantity(data.get("fy"), default_unit=default_stress_unit, field_name="inputs.material.fy")
    fu = _to_quantity(data.get("fu"), default_unit=default_stress_unit, field_name="inputs.material.fu")
    elastic_modulus = _to_quantity(
        data.get("elastic_modulus", 200000.0),
        default_unit=default_stress_unit,
        field_name="inputs.material.elastic_modulus",
    )

    return Material(
        name=name,
        fy=fy,
        fu=fu,
        elastic_modulus=elastic_modulus,
    )


def _run_bolted_shear_check(
    *,
    request: CheckApiRequest,
    normalized_unit_system: UnitSystem,
) -> dict[str, Any]:
    units = unit_set_for(normalized_unit_system)
    inputs = _require_mapping(request.inputs, name="inputs")

    bolt_data = _require_mapping(inputs.get("bolt"), name="inputs.bolt")
    plate_data = _require_mapping(inputs.get("plate"), name="inputs.plate")

    demand_raw = inputs.get("shear_demand", inputs.get("vu"))
    if demand_raw is None:
        raise ValueError("Bolted shear check requires inputs.shear_demand (or inputs.vu).")

    material = _resolve_material(
        inputs.get("material", "A36"),
        default_stress_unit=units.stress,
    )

    bolt = Bolt(
        diameter=_to_quantity(
            bolt_data.get("diameter"),
            default_unit=units.length,
            field_name="inputs.bolt.diameter",
        ),
        ultimate_strength=_to_quantity(
            bolt_data.get("ultimate_strength"),
            default_unit=units.stress,
            field_name="inputs.bolt.ultimate_strength",
        ),
        number_of_bolts=int(bolt_data.get("number_of_bolts", 1)),
        shear_planes_per_bolt=int(bolt_data.get("shear_planes_per_bolt", 1)),
        threads_in_shear_plane=bool(bolt_data.get("threads_in_shear_plane", True)),
        hole_diameter=(
            _to_quantity(
                bolt_data.get("hole_diameter"),
                default_unit=units.length,
                field_name="inputs.bolt.hole_diameter",
            )
            if ("hole_diameter" in bolt_data and not _is_missing(bolt_data.get("hole_diameter")))
            else None
        ),
    )

    plate = Plate(
        thickness=_to_quantity(
            plate_data.get("thickness"),
            default_unit=units.length,
            field_name="inputs.plate.thickness",
        ),
        width=_to_quantity(
            plate_data.get("width"),
            default_unit=units.length,
            field_name="inputs.plate.width",
        ),
        edge_distance=_to_quantity(
            plate_data.get("edge_distance"),
            default_unit=units.length,
            field_name="inputs.plate.edge_distance",
        ),
        bolt_spacing=_to_quantity(
            plate_data.get("bolt_spacing"),
            default_unit=units.length,
            field_name="inputs.plate.bolt_spacing",
        ),
        bolts_in_line=int(plate_data.get("bolts_in_line", 1)),
    )

    checker = CheckerFactory.create("bolted_shear", code_name=request.code_name)
    result = checker.verify(
        bolt=bolt,
        plate=plate,
        material=material,
        shear_demand=_to_quantity(
            demand_raw,
            default_unit=units.force,
            field_name="inputs.shear_demand",
        ),
        deformation_considered=bool(inputs.get("deformation_considered", True)),
    )
    return result.as_dict(unit_system=normalized_unit_system, include_alternate=request.include_alternate)


def _run_welded_shear_check(
    *,
    request: CheckApiRequest,
    normalized_unit_system: UnitSystem,
) -> dict[str, Any]:
    units = unit_set_for(normalized_unit_system)
    inputs = _require_mapping(request.inputs, name="inputs")

    weld_data = _require_mapping(inputs.get("weld"), name="inputs.weld")

    demand_raw = inputs.get("shear_demand", inputs.get("vu"))
    if demand_raw is None:
        raise ValueError("Welded shear check requires inputs.shear_demand (or inputs.vu).")

    weld = Weld(
        size=_to_quantity(
            weld_data.get("size"),
            default_unit=units.length,
            field_name="inputs.weld.size",
        ),
        effective_length=_to_quantity(
            weld_data.get("effective_length"),
            default_unit=units.length,
            field_name="inputs.weld.effective_length",
        ),
        electrode_strength=_to_quantity(
            weld_data.get("electrode_strength"),
            default_unit=units.stress,
            field_name="inputs.weld.electrode_strength",
        ),
        number_of_lines=int(weld_data.get("number_of_lines", 2)),
    )

    checker = CheckerFactory.create("welded_shear", code_name=request.code_name)
    result = checker.verify(
        weld=weld,
        shear_demand=_to_quantity(
            demand_raw,
            default_unit=units.force,
            field_name="inputs.shear_demand",
        ),
    )
    return result.as_dict(unit_system=normalized_unit_system, include_alternate=request.include_alternate)


def _run_moment_connection_check(
    *,
    request: CheckApiRequest,
    normalized_unit_system: UnitSystem,
) -> dict[str, Any]:
    units = unit_set_for(normalized_unit_system)
    inputs = _require_mapping(request.inputs, name="inputs")

    connection_data = _require_mapping(
        inputs.get("connection", inputs.get("end_plate")),
        name="inputs.connection",
    )

    demand_raw = inputs.get("moment_demand", inputs.get("mu"))
    if demand_raw is None:
        raise ValueError("Moment connection check requires inputs.moment_demand (or inputs.mu).")

    connection = EndPlateConnection(
        plate_thickness=_to_quantity(
            connection_data.get("plate_thickness"),
            default_unit=units.length,
            field_name="inputs.connection.plate_thickness",
        ),
        bolt_row_spacing=_to_quantity(
            connection_data.get("bolt_row_spacing"),
            default_unit=units.length,
            field_name="inputs.connection.bolt_row_spacing",
        ),
        lever_arm=_to_quantity(
            connection_data.get("lever_arm"),
            default_unit=units.length,
            field_name="inputs.connection.lever_arm",
        ),
    )

    checker = CheckerFactory.create("moment_connection", code_name=request.code_name)
    result = checker.verify(
        connection=connection,
        moment_demand=_to_quantity(
            demand_raw,
            default_unit=units.moment,
            field_name="inputs.moment_demand",
        ),
        plate_yield_strength=_to_quantity(
            inputs.get("plate_yield_strength", 250.0),
            default_unit=units.stress,
            field_name="inputs.plate_yield_strength",
        ),
        plate_ultimate_strength=_to_quantity(
            inputs.get("plate_ultimate_strength", 400.0),
            default_unit=units.stress,
            field_name="inputs.plate_ultimate_strength",
        ),
    )
    return result.as_dict(unit_system=normalized_unit_system, include_alternate=request.include_alternate)


def _run_base_plate_check(
    *,
    request: CheckApiRequest,
    normalized_unit_system: UnitSystem,
) -> dict[str, Any]:
    units = unit_set_for(normalized_unit_system)
    inputs = _require_mapping(request.inputs, name="inputs")

    base_plate_data = _require_mapping(
        inputs.get("base_plate"),
        name="inputs.base_plate",
    )

    axial_raw = inputs.get("axial_demand", inputs.get("pu"))
    moment_raw = inputs.get("moment_demand", inputs.get("mu"))
    shear_raw = inputs.get("shear_demand", inputs.get("vu"))
    if axial_raw is None or moment_raw is None or shear_raw is None:
        raise ValueError(
            "Base plate check requires inputs.axial_demand/pu, inputs.moment_demand/mu and inputs.shear_demand/vu."
        )

    base_plate = ColumnBasePlate(
        plate_width=_to_quantity(
            base_plate_data.get("plate_width"),
            default_unit=units.length,
            field_name="inputs.base_plate.plate_width",
        ),
        plate_length=_to_quantity(
            base_plate_data.get("plate_length"),
            default_unit=units.length,
            field_name="inputs.base_plate.plate_length",
        ),
        plate_thickness=_to_quantity(
            base_plate_data.get("plate_thickness"),
            default_unit=units.length,
            field_name="inputs.base_plate.plate_thickness",
        ),
        anchor_diameter=_to_quantity(
            base_plate_data.get("anchor_diameter"),
            default_unit=units.length,
            field_name="inputs.base_plate.anchor_diameter",
        ),
    )

    anchor_lever_arm_raw = inputs.get("anchor_lever_arm")
    checker = CheckerFactory.create("base_plate", code_name=request.code_name)
    result = checker.verify(
        base_plate=base_plate,
        axial_demand=_to_quantity(
            axial_raw,
            default_unit=units.force,
            field_name="inputs.axial_demand",
        ),
        moment_demand=_to_quantity(
            moment_raw,
            default_unit=units.moment,
            field_name="inputs.moment_demand",
        ),
        shear_demand=_to_quantity(
            shear_raw,
            default_unit=units.force,
            field_name="inputs.shear_demand",
        ),
        concrete_strength=_to_quantity(
            inputs.get("concrete_strength", 28.0),
            default_unit=units.stress,
            field_name="inputs.concrete_strength",
        ),
        anchor_ultimate_strength=_to_quantity(
            inputs.get("anchor_ultimate_strength", 400.0),
            default_unit=units.stress,
            field_name="inputs.anchor_ultimate_strength",
        ),
        plate_yield_strength=_to_quantity(
            inputs.get("plate_yield_strength", 250.0),
            default_unit=units.stress,
            field_name="inputs.plate_yield_strength",
        ),
        number_of_anchors=int(inputs.get("number_of_anchors", 4)),
        anchor_lever_arm=(
            _to_quantity(
                anchor_lever_arm_raw,
                default_unit=units.length,
                field_name="inputs.anchor_lever_arm",
            )
            if not _is_missing(anchor_lever_arm_raw)
            else None
        ),
    )
    return result.as_dict(unit_system=normalized_unit_system, include_alternate=request.include_alternate)


def _run_member_unit_check(
    *,
    check_type: str,
    request: MemberCheckApiRequest,
    run_id: str | None = None,
) -> dict[str, Any]:
    normalized_case_id = request.case_id.strip() or "member-case-1"
    case_payload: dict[str, Any] = {
        "id": normalized_case_id,
        "check": check_type,
        "material": request.material,
        "member": request.member,
        "demand": request.demand,
    }

    if not _is_missing(request.code_name):
        case_payload["code"] = str(request.code_name).strip()

    if not _is_missing(request.profile):
        case_payload["profile"] = str(request.profile).strip()

    batch_report = run_member_batch(
        {"cases": [case_payload]},
        unit_system=request.unit_system,
        include_alternate=request.include_alternate,
        profile_catalog=_resolve_profile_catalog(request.profile_source),
        run_id=run_id,
    )

    raw_case_report = batch_report["cases"][0]
    case_report = _require_mapping(raw_case_report, name="batch_report.cases[0]")
    if not bool(case_report.get("success")):
        raise MemberBatchInputError(str(case_report.get("error", "Member check execution failed.")))

    return {
        "id": case_report.get("id"),
        "check": case_report.get("check"),
        "passes": case_report.get("passes"),
        "demand_capacity_ratio": case_report.get("demand_capacity_ratio"),
        "limit_state_reached": case_report.get("limit_state_reached"),
        "execution": batch_report.get("execution"),
        "result": case_report.get("result"),
    }


def create_app() -> FastAPI:
    """Build API v1 application instance."""
    app = FastAPI(
        title="PyStructCheck API",
        version=_resolve_package_version(),
        docs_url=f"/api/{API_VERSION}/docs",
        redoc_url=f"/api/{API_VERSION}/redoc",
        openapi_url=f"/api/{API_VERSION}/openapi.json",
    )

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next):
        started_perf = perf_counter()
        inbound_correlation_id = request.headers.get("X-Correlation-ID", "")
        correlation_id = inbound_correlation_id.strip() if inbound_correlation_id.strip() else str(uuid4())
        request.state.correlation_id = correlation_id

        _log_api_event(
            "request_started",
            correlation_id=correlation_id,
            method=request.method,
            path=request.url.path,
        )

        try:
            response = await call_next(request)
        except Exception as exc:
            latency_ms = (perf_counter() - started_perf) * 1000.0
            _record_api_metrics(path=request.url.path, status_code=500, latency_ms=latency_ms)
            _log_api_event(
                "request_unhandled_error",
                correlation_id=correlation_id,
                method=request.method,
                path=request.url.path,
                status_code=500,
                latency_ms=round(latency_ms, 3),
                error=str(exc),
            )
            raise

        latency_ms = (perf_counter() - started_perf) * 1000.0
        _record_api_metrics(path=request.url.path, status_code=response.status_code, latency_ms=latency_ms)
        response.headers["X-Correlation-ID"] = correlation_id
        _log_api_event(
            "request_completed",
            correlation_id=correlation_id,
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            latency_ms=round(latency_ms, 3),
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _build_error_response(
            status_code=422,
            code="PSC-VAL-001",
            message="Payload validation error.",
            details=exc.errors(),
            correlation_id=_request_correlation_id(request),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict):
            return _build_error_response(
                status_code=exc.status_code,
                code=str(detail.get("code", f"PSC-HTTP-{exc.status_code}")),
                message=str(detail.get("message", "Request failed.")),
                details=detail.get("details"),
                correlation_id=_request_correlation_id(request),
            )

        return _build_error_response(
            status_code=exc.status_code,
            code=f"PSC-HTTP-{exc.status_code}",
            message=str(detail),
            details=None,
            correlation_id=_request_correlation_id(request),
        )

    @app.get(f"/api/{API_VERSION}/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="pystructcheck-api",
            api_version=API_VERSION,
            contract_version=CONTRACT_VERSION,
            timestamp_utc=_now_utc_iso(),
        )

    @app.get(f"/api/{API_VERSION}/version", response_model=VersionResponse)
    def version() -> VersionResponse:
        return VersionResponse(
            package=PACKAGE_NAME,
            package_version=_resolve_package_version(),
            api_version=API_VERSION,
            contract_version=CONTRACT_VERSION,
            supported_contract_versions=list(SUPPORTED_CONTRACT_VERSIONS),
        )

    @app.get(f"/api/{API_VERSION}/checks", response_model=ChecksDiscoveryResponse)
    def available_checks() -> ChecksDiscoveryResponse:
        return ChecksDiscoveryResponse(
            api_version=API_VERSION,
            contract_version=CONTRACT_VERSION,
            supported_contract_versions=list(SUPPORTED_CONTRACT_VERSIONS),
            available_connection_checks=CheckerFactory.available_checks(),
            available_member_checks=list(MEMBER_UNIT_CHECKS),
            member_check_endpoint=f"/api/{API_VERSION}/member-checks/{{check_type}}",
            member_batch_endpoint=f"/api/{API_VERSION}/member-batch",
            metrics_endpoint=f"/api/{API_VERSION}/metrics",
        )

    @app.get(f"/api/{API_VERSION}/metrics", response_model=ApiMetricsResponse)
    def api_metrics() -> ApiMetricsResponse:
        snapshot = _api_metrics_snapshot()
        return ApiMetricsResponse(
            api_version=API_VERSION,
            contract_version=CONTRACT_VERSION,
            timestamp_utc=_now_utc_iso(),
            runtime=snapshot["runtime"],
            endpoints=snapshot["endpoints"],
        )

    @app.post(f"/api/{API_VERSION}/checks/{{check_type}}", response_model=ApiExecutionResponse)
    def run_connection_check(check_type: str, request: CheckApiRequest, http_request: Request) -> ApiExecutionResponse:
        _ensure_contract_version(request.contract_version)
        try:
            normalized_unit_system = parse_unit_system(request.unit_system)
        except ValueError as exc:
            raise _api_http_exception(
                status_code=422,
                code="PSC-UNIT-001",
                message=str(exc),
            ) from exc

        normalized_check = check_type.strip().lower().replace("-", "_").replace(" ", "_")
        try:
            if normalized_check == "bolted_shear":
                report = _run_bolted_shear_check(
                    request=request,
                    normalized_unit_system=normalized_unit_system,
                )
            elif normalized_check == "welded_shear":
                report = _run_welded_shear_check(
                    request=request,
                    normalized_unit_system=normalized_unit_system,
                )
            elif normalized_check == "moment_connection":
                report = _run_moment_connection_check(
                    request=request,
                    normalized_unit_system=normalized_unit_system,
                )
            elif normalized_check == "base_plate":
                report = _run_base_plate_check(
                    request=request,
                    normalized_unit_system=normalized_unit_system,
                )
            else:
                available = ", ".join(CheckerFactory.available_checks())
                raise _api_http_exception(
                    status_code=422,
                    code="PSC-CHECK-001",
                    message=f"Unsupported check '{check_type}'. Available checks: {available}.",
                    details={
                        "available_connection_checks": CheckerFactory.available_checks(),
                    },
                )
        except HTTPException:
            raise
        except (ValueError, MemberBatchInputError) as exc:
            raise _api_http_exception(
                status_code=422,
                code="PSC-CHECK-INPUT-001",
                message=str(exc),
            ) from exc

        return _build_success_response(
            message="Connection check executed.",
            result=report,
            correlation_id=_request_correlation_id(http_request),
        )

    @app.post(f"/api/{API_VERSION}/member-batch", response_model=ApiExecutionResponse)
    def execute_member_batch(request: MemberBatchApiRequest, http_request: Request) -> ApiExecutionResponse:
        _ensure_contract_version(request.contract_version)
        correlation_id = _request_correlation_id(http_request)
        try:
            resolved_chunk_size = request.chunk_size
            resolved_max_workers = request.max_workers
            if request.use_runtime_profile:
                runtime_profile = load_member_batch_runtime_profile(request.runtime_profile_source)
                if resolved_chunk_size is None:
                    resolved_chunk_size = runtime_profile.chunk_size
                if request.max_workers == 1:
                    resolved_max_workers = runtime_profile.max_workers

            report = run_member_batch(
                request.payload,
                unit_system=request.unit_system,
                include_alternate=request.include_alternate,
                profile_catalog=_resolve_profile_catalog(request.profile_source),
                chunk_size=resolved_chunk_size,
                max_workers=resolved_max_workers,
                run_id=request.run_id or correlation_id,
            )
        except (FileNotFoundError, MemberBatchInputError, ValueError) as exc:
            raise _api_http_exception(
                status_code=422,
                code="PSC-MEMBER-BATCH-001",
                message=str(exc),
            ) from exc

        return _build_success_response(
            message="Member batch executed.",
            result=report,
            correlation_id=correlation_id,
        )

    @app.post(f"/api/{API_VERSION}/member-checks/{{check_type}}", response_model=ApiExecutionResponse)
    def execute_member_check(check_type: str, request: MemberCheckApiRequest, http_request: Request) -> ApiExecutionResponse:
        _ensure_contract_version(request.contract_version)
        correlation_id = _request_correlation_id(http_request)
        normalized_check = check_type.strip().lower().replace("-", "_")
        if normalized_check not in MEMBER_UNIT_CHECKS:
            raise _api_http_exception(
                status_code=422,
                code="PSC-MEMBER-CHECK-001",
                message=(
                    f"Unsupported member check '{check_type}'. "
                    f"Available checks: {', '.join(MEMBER_UNIT_CHECKS)}."
                ),
                details={
                    "available_member_checks": list(MEMBER_UNIT_CHECKS),
                },
            )

        try:
            report = _run_member_unit_check(
                check_type=normalized_check,
                request=request,
                run_id=request.run_id or correlation_id,
            )
        except (FileNotFoundError, MemberBatchInputError, ValueError) as exc:
            raise _api_http_exception(
                status_code=422,
                code="PSC-MEMBER-CHECK-INPUT-001",
                message=str(exc),
            ) from exc

        return _build_success_response(
            message="Member check executed.",
            result=report,
            correlation_id=correlation_id,
        )

    return app


def build_api_parser() -> argparse.ArgumentParser:
    """Build parser for API server launcher."""
    parser = argparse.ArgumentParser(description="Run PyStructCheck HTTP API server.")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface for the API server.")
    parser.add_argument("--port", type=int, default=8000, help="Port for the API server.")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development.")
    return parser


def run_api_cli(argv: list[str] | None = None) -> int:
    """CLI entrypoint for starting the HTTP API service."""
    args = build_api_parser().parse_args(argv)

    try:
        import uvicorn
    except ImportError:
        print("uvicorn is required for API server. Install with: pip install -e .[api]")
        return 2

    uvicorn.run(
        "pystructcheck.api:create_app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        factory=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_api_cli())
