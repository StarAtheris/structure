"""Batch execution utilities for member checks driven by JSON payloads."""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

from .catalogs import LocalProfileCatalog
from .codes import get_code
from .materials import SteelMaterialLibrary
from .members import (
    CombinedAxialFlexureChecker,
    CompressionMember,
    CompressionMemberChecker,
    FlexureShearChecker,
    FlexureShearMember,
    TensionMember,
    TensionMemberChecker,
)
from .models import SteelMaterialModel
from .results import VerificationResult
from .units import UnitSystem, UnitSystemLike, parse_unit_system, unit_set_for, ureg

BATCH_LOGGER = logging.getLogger("pystructcheck.batch")


class MemberBatchInputError(ValueError):
    """Raised when JSON payload format is invalid for member batch execution."""


class MemberBatchTimeoutError(TimeoutError):
    """Raised when batch execution exceeds configured runtime budget."""


@dataclass(frozen=True, slots=True)
class MemberBatchCaseResult:
    """Single case execution result for batch workflows."""

    case_id: str
    check: str
    success: bool
    passes: bool | None
    demand_capacity_ratio: float | None
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _PreparedCase:
    """Normalized case container preserving source order for batch reporting."""

    index: int
    case_data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _ChunkExecutionMetrics:
    """Execution settings and derived metrics for batch chunk processing."""

    total_cases: int
    chunk_size: int
    total_chunks: int
    max_workers: int


@dataclass(frozen=True, slots=True)
class BatchRuntimeProfile:
    """Recommended execution controls sourced from benchmark artifacts."""

    chunk_size: int
    max_workers: int
    source: str
    generated_at_utc: str | None = None


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _normalize_timeout_seconds(raw_timeout: float | None) -> float | None:
    if raw_timeout is None:
        return None

    timeout = float(raw_timeout)
    if timeout <= 0.0:
        raise MemberBatchInputError("max_duration_seconds must be > 0 when provided.")
    return timeout


def _enforce_timeout(*, started_perf: float, max_duration_seconds: float | None) -> None:
    if max_duration_seconds is None:
        return

    elapsed_seconds = perf_counter() - started_perf
    if elapsed_seconds <= max_duration_seconds:
        return

    raise MemberBatchTimeoutError(
        "Batch execution exceeded timeout "
        f"({max_duration_seconds:.3f}s, elapsed {elapsed_seconds:.3f}s)."
    )


def _normalize_run_id(run_id: str | None) -> str:
    if run_id is not None:
        normalized = run_id.strip()
        if normalized:
            return normalized
    return str(uuid4())


def _default_runtime_profile_path() -> Path:
    return Path(__file__).resolve().parent / "data" / "member_batch_runtime_profile.json"


def load_member_batch_runtime_profile(profile_source: str | None = None) -> BatchRuntimeProfile:
    """Load benchmark-driven batch scaling controls from JSON profile file."""
    profile_path = Path(profile_source).expanduser() if profile_source else _default_runtime_profile_path()

    try:
        raw = json.loads(profile_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise MemberBatchInputError(f"Runtime profile file not found: {profile_path}") from exc
    except json.JSONDecodeError as exc:
        raise MemberBatchInputError(f"Runtime profile is not valid JSON: {profile_path}") from exc

    if not isinstance(raw, dict):
        raise MemberBatchInputError("Runtime profile root must be a JSON object.")

    recommended_raw = raw.get("recommended", raw)
    if not isinstance(recommended_raw, dict):
        raise MemberBatchInputError("Runtime profile 'recommended' section must be a JSON object.")

    chunk_size_raw = recommended_raw.get("chunk_size")
    max_workers_raw = recommended_raw.get("max_workers")
    if not isinstance(chunk_size_raw, int) or chunk_size_raw < 1:
        raise MemberBatchInputError("Runtime profile chunk_size must be an integer >= 1.")
    if not isinstance(max_workers_raw, int) or max_workers_raw < 1:
        raise MemberBatchInputError("Runtime profile max_workers must be an integer >= 1.")

    generated_at_raw = raw.get("generated_at_utc")
    generated_at_utc = str(generated_at_raw) if isinstance(generated_at_raw, str) else None

    return BatchRuntimeProfile(
        chunk_size=chunk_size_raw,
        max_workers=max_workers_raw,
        source=str(profile_path),
        generated_at_utc=generated_at_utc,
    )


def _log_batch_event(*, logger: logging.Logger, event: str, **fields: Any) -> None:
    payload: dict[str, Any] = {
        "event": event,
        "timestamp_utc": _now_utc_iso(),
        **fields,
    }
    logger.info(json.dumps(payload, sort_keys=True, default=str))


_CHECK_ALIAS_BY_SLUG: dict[str, str] = {
    "tension": "tension",
    "tensile": "tension",
    "compression": "compression",
    "compressive": "compression",
    "flexureshear": "flexure_shear",
    "flexuralshear": "flexure_shear",
    "momentshear": "flexure_shear",
    "combinedaxialflexure": "combined_axial_flexure",
    "axialflexure": "combined_axial_flexure",
    "pminteraction": "combined_axial_flexure",
}


_PROFILE_METADATA_MAP: dict[str, tuple[tuple[str, ...], str]] = {
    "radius_of_gyration": (
        ("radius_of_gyration_mm", "radius_of_gyration", "r_mm", "r"),
        "mm",
    ),
    "plastic_modulus": (
        ("plastic_modulus_mm3", "plastic_modulus", "zx_mm3", "zx", "z_mm3", "z"),
        "mm^3",
    ),
    "elastic_section_modulus": (
        (
            "elastic_section_modulus_mm3",
            "elastic_section_modulus",
            "section_modulus_mm3",
            "section_modulus_z",
            "sx_mm3",
            "sx",
        ),
        "mm^3",
    ),
    "radius_of_gyration_y": (
        ("radius_of_gyration_y_mm", "radius_of_gyration_y", "ry_mm", "ry"),
        "mm",
    ),
    "web_area": (
        ("web_area_mm2", "web_area", "aw_mm2", "aw", "shear_area_mm2", "shear_area"),
        "mm^2",
    ),
    "plastic_modulus_minor": (
        ("plastic_modulus_minor_mm3", "plastic_modulus_minor", "zy_mm3", "zy"),
        "mm^3",
    ),
    "elastic_section_modulus_minor": (
        (
            "elastic_section_modulus_minor_mm3",
            "elastic_section_modulus_minor",
            "section_modulus_y",
            "sy_mm3",
            "sy",
        ),
        "mm^3",
    ),
    "radius_of_gyration_y_minor": (
        ("radius_of_gyration_y_minor_mm", "radius_of_gyration_y_minor", "ry_minor_mm", "ry_minor"),
        "mm",
    ),
    "web_area_minor": (
        ("web_area_minor_mm2", "web_area_minor", "aw_minor_mm2", "aw_minor"),
        "mm^2",
    ),
}


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and value.strip() == ""


def _pick_first(mapping: Mapping[str, Any], keys: Sequence[str]) -> Any | None:
    for key in keys:
        if key not in mapping:
            continue
        value = mapping[key]
        if _is_missing(value):
            continue
        return value
    return None


def _assign_if_missing(target: dict[str, Any], key: str, value: Any) -> None:
    if _is_missing(value):
        return
    if key not in target or _is_missing(target[key]):
        target[key] = value


def _normalize_check_name(raw: str) -> str:
    cleaned = raw.strip().lower().replace("-", "_").replace(" ", "_")
    slug = _slug(cleaned)
    return _CHECK_ALIAS_BY_SLUG.get(slug, cleaned)


def _canonicalize_material_name(name: str) -> str:
    cleaned = re.sub(r"[_\-]+", " ", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    candidate_slug = _slug(cleaned)
    for grade in SteelMaterialLibrary.available_grades():
        if _slug(grade) == candidate_slug:
            return grade
    return cleaned


def _coerce_metadata_quantity(metadata: Mapping[str, Any], aliases: Sequence[str], default_unit: str) -> Any | None:
    for alias in aliases:
        if alias not in metadata:
            continue
        raw = metadata[alias]
        if _is_missing(raw):
            continue
        if isinstance(raw, (int, float)):
            return f"{float(raw)} {default_unit}"
        return raw
    return None


def _hydrate_member_from_profile(
    *,
    case_data: Mapping[str, Any],
    member_data: Mapping[str, Any],
    profile_catalog: LocalProfileCatalog | None,
) -> dict[str, Any]:
    merged = dict(member_data)
    if profile_catalog is None:
        return merged

    raw_profile = case_data.get("profile")
    if _is_missing(raw_profile):
        return merged

    profile_name = str(raw_profile).strip()
    try:
        section = profile_catalog.get(profile_name)
    except KeyError as exc:
        if merged:
            return merged
        raise MemberBatchInputError(f"Profile '{profile_name}' not found in selected profile catalog.") from exc

    _assign_if_missing(merged, "section_family", section.profile_family)
    if section.area is not None:
        _assign_if_missing(merged, "area", f"{section.area.to('mm^2').magnitude} mm^2")

    for target_key, (aliases, default_unit) in _PROFILE_METADATA_MAP.items():
        if target_key in merged and not _is_missing(merged[target_key]):
            continue
        value = _coerce_metadata_quantity(section.metadata, aliases, default_unit)
        _assign_if_missing(merged, target_key, value)

    return merged


def _normalize_tension_fields(
    *,
    member: dict[str, Any],
    demand: dict[str, Any],
    case_data: Mapping[str, Any],
) -> None:
    _assign_if_missing(member, "gross_area", _pick_first(member, ["gross_area", "ag", "area"]))
    _assign_if_missing(member, "net_area", _pick_first(member, ["net_area", "an"]))
    _assign_if_missing(member, "effective_net_factor", _pick_first(member, ["effective_net_factor", "u"]))

    _assign_if_missing(member, "gross_area", _pick_first(case_data, ["gross_area", "ag", "area"]))
    _assign_if_missing(member, "net_area", _pick_first(case_data, ["net_area", "an"]))
    _assign_if_missing(member, "effective_net_factor", _pick_first(case_data, ["effective_net_factor", "u"]))

    _assign_if_missing(demand, "tensile_demand", _pick_first(demand, ["tensile_demand", "tu"]))
    _assign_if_missing(demand, "tensile_demand", _pick_first(case_data, ["tensile_demand", "tu"]))


def _normalize_compression_fields(
    *,
    member: dict[str, Any],
    demand: dict[str, Any],
    case_data: Mapping[str, Any],
) -> None:
    _assign_if_missing(member, "area", _pick_first(member, ["area", "ag", "gross_area", "area_mm2"]))
    _assign_if_missing(member, "k_length", _pick_first(member, ["k_length", "kl", "effective_length"]))
    _assign_if_missing(
        member,
        "radius_of_gyration",
        _pick_first(
            member,
            [
                "radius_of_gyration",
                "r",
                "ry",
                "radius_of_gyration_y",
                "rx",
                "radius_of_gyration_x",
            ],
        ),
    )

    _assign_if_missing(member, "area", _pick_first(case_data, ["area", "ag", "gross_area", "area_mm2"]))
    _assign_if_missing(member, "k_length", _pick_first(case_data, ["k_length", "kl", "effective_length"]))
    _assign_if_missing(
        member,
        "radius_of_gyration",
        _pick_first(
            case_data,
            [
                "radius_of_gyration",
                "r",
                "ry",
                "radius_of_gyration_y",
                "rx",
                "radius_of_gyration_x",
            ],
        ),
    )

    _assign_if_missing(demand, "axial_demand", _pick_first(demand, ["axial_demand", "pu", "p_u", "axial"]))
    _assign_if_missing(demand, "axial_demand", _pick_first(case_data, ["axial_demand", "pu", "p_u", "axial"]))


def _normalize_flexure_major_fields(
    *,
    member: dict[str, Any],
    demand: dict[str, Any],
    case_data: Mapping[str, Any],
) -> None:
    _assign_if_missing(member, "section_family", _pick_first(member, ["section_family", "family"]))
    _assign_if_missing(member, "section_axis", _pick_first(member, ["section_axis", "axis"]))
    _assign_if_missing(
        member,
        "plastic_modulus",
        _pick_first(member, ["plastic_modulus", "plastic_modulus_z", "plastic_modulus_major", "zx", "z_major"]),
    )
    _assign_if_missing(
        member,
        "elastic_section_modulus",
        _pick_first(
            member,
            [
                "elastic_section_modulus",
                "elastic_section_modulus_major",
                "section_modulus_z",
                "sx",
                "section_modulus_major",
            ],
        ),
    )
    _assign_if_missing(
        member,
        "radius_of_gyration_y",
        _pick_first(member, ["radius_of_gyration_y", "ry", "radius_of_gyration_minor"]),
    )
    _assign_if_missing(member, "unbraced_length", _pick_first(member, ["unbraced_length", "lb"]))
    _assign_if_missing(member, "web_area", _pick_first(member, ["web_area", "aw", "shear_area"]))
    _assign_if_missing(member, "c_b", _pick_first(member, ["c_b", "cb"]))
    _assign_if_missing(member, "c_warping", _pick_first(member, ["c_warping", "c"]))

    _assign_if_missing(member, "section_family", _pick_first(case_data, ["section_family", "family"]))
    _assign_if_missing(member, "section_axis", _pick_first(case_data, ["section_axis", "axis"]))
    _assign_if_missing(
        member,
        "plastic_modulus",
        _pick_first(case_data, ["plastic_modulus", "plastic_modulus_z", "plastic_modulus_major", "zx", "z_major"]),
    )
    _assign_if_missing(
        member,
        "elastic_section_modulus",
        _pick_first(
            case_data,
            [
                "elastic_section_modulus",
                "elastic_section_modulus_major",
                "section_modulus_z",
                "sx",
                "section_modulus_major",
            ],
        ),
    )
    _assign_if_missing(
        member,
        "radius_of_gyration_y",
        _pick_first(case_data, ["radius_of_gyration_y", "ry", "radius_of_gyration_minor"]),
    )
    _assign_if_missing(member, "unbraced_length", _pick_first(case_data, ["unbraced_length", "lb"]))
    _assign_if_missing(member, "web_area", _pick_first(case_data, ["web_area", "aw", "shear_area"]))
    _assign_if_missing(member, "c_b", _pick_first(case_data, ["c_b", "cb"]))
    _assign_if_missing(member, "c_warping", _pick_first(case_data, ["c_warping", "c"]))

    _assign_if_missing(
        demand,
        "moment_demand",
        _pick_first(demand, ["moment_demand", "mu", "moment_z", "mu_z", "moment_major"]),
    )
    _assign_if_missing(demand, "shear_demand", _pick_first(demand, ["shear_demand", "vu", "shear_y", "vu_y"]))
    _assign_if_missing(
        demand,
        "moment_demand",
        _pick_first(case_data, ["moment_demand", "mu", "moment_z", "mu_z", "moment_major"]),
    )
    _assign_if_missing(demand, "shear_demand", _pick_first(case_data, ["shear_demand", "vu", "shear_y", "vu_y"]))


def _normalize_flexure_minor_fields(
    *,
    member: dict[str, Any],
    demand: dict[str, Any],
    case_data: Mapping[str, Any],
) -> None:
    _assign_if_missing(
        member,
        "plastic_modulus_minor",
        _pick_first(member, ["plastic_modulus_minor", "plastic_modulus_y", "zy", "plastic_modulus_minor_axis"]),
    )
    _assign_if_missing(
        member,
        "elastic_section_modulus_minor",
        _pick_first(member, ["elastic_section_modulus_minor", "section_modulus_y", "sy", "elastic_section_modulus_minor_axis"]),
    )
    _assign_if_missing(
        member,
        "radius_of_gyration_y_minor",
        _pick_first(member, ["radius_of_gyration_y_minor", "ry_minor", "radius_of_gyration_x", "rx"]),
    )
    _assign_if_missing(member, "unbraced_length_minor", _pick_first(member, ["unbraced_length_minor", "lb_minor"]))
    _assign_if_missing(member, "web_area_minor", _pick_first(member, ["web_area_minor", "aw_minor", "shear_area_minor"]))
    _assign_if_missing(member, "section_family_minor", _pick_first(member, ["section_family_minor", "family_minor"]))
    _assign_if_missing(member, "section_axis_minor", _pick_first(member, ["section_axis_minor", "axis_minor"]))

    _assign_if_missing(
        member,
        "plastic_modulus_minor",
        _pick_first(case_data, ["plastic_modulus_minor", "plastic_modulus_y", "zy", "plastic_modulus_minor_axis"]),
    )
    _assign_if_missing(
        member,
        "elastic_section_modulus_minor",
        _pick_first(case_data, ["elastic_section_modulus_minor", "section_modulus_y", "sy", "elastic_section_modulus_minor_axis"]),
    )
    _assign_if_missing(
        member,
        "radius_of_gyration_y_minor",
        _pick_first(case_data, ["radius_of_gyration_y_minor", "ry_minor", "radius_of_gyration_x", "rx"]),
    )
    _assign_if_missing(member, "unbraced_length_minor", _pick_first(case_data, ["unbraced_length_minor", "lb_minor"]))
    _assign_if_missing(member, "web_area_minor", _pick_first(case_data, ["web_area_minor", "aw_minor", "shear_area_minor"]))
    _assign_if_missing(member, "section_family_minor", _pick_first(case_data, ["section_family_minor", "family_minor"]))
    _assign_if_missing(member, "section_axis_minor", _pick_first(case_data, ["section_axis_minor", "axis_minor"]))

    _assign_if_missing(
        demand,
        "moment_demand_minor",
        _pick_first(demand, ["moment_demand_minor", "mu_minor", "moment_y", "mu_y", "moment_minor"]),
    )
    _assign_if_missing(
        demand,
        "moment_demand_minor",
        _pick_first(case_data, ["moment_demand_minor", "mu_minor", "moment_y", "mu_y", "moment_minor"]),
    )


def _normalize_case_definition(
    case_data: Mapping[str, Any],
    *,
    profile_catalog: LocalProfileCatalog | None,
) -> dict[str, Any]:
    normalized = dict(case_data)
    check_name = _normalize_check_name(str(case_data.get("check", "")))
    normalized["check"] = check_name

    raw_member = case_data.get("member", {})
    member_mapping = _require_mapping(raw_member if raw_member is not None else {}, name="member")

    raw_demand = case_data.get("demand", {})
    demand_mapping = _require_mapping(raw_demand if raw_demand is not None else {}, name="demand")

    member = _hydrate_member_from_profile(
        case_data=case_data,
        member_data=member_mapping,
        profile_catalog=profile_catalog,
    )
    demand = dict(demand_mapping)

    if check_name == "tension":
        _normalize_tension_fields(member=member, demand=demand, case_data=case_data)
    elif check_name == "compression":
        _normalize_compression_fields(member=member, demand=demand, case_data=case_data)
    elif check_name == "flexure_shear":
        _normalize_flexure_major_fields(member=member, demand=demand, case_data=case_data)
    elif check_name == "combined_axial_flexure":
        _normalize_compression_fields(member=member, demand=demand, case_data=case_data)
        _normalize_flexure_major_fields(member=member, demand=demand, case_data=case_data)
        _normalize_flexure_minor_fields(member=member, demand=demand, case_data=case_data)

    normalized["member"] = member
    normalized["demand"] = demand
    return normalized


def _require_mapping(raw: Any, *, name: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise MemberBatchInputError(f"'{name}' must be an object.")
    return raw


def _to_quantity(raw: Any, *, default_unit: str, field_name: str):
    if isinstance(raw, (int, float)):
        return float(raw) * ureg(default_unit)

    if isinstance(raw, str):
        try:
            return ureg.Quantity(raw)
        except Exception as exc:  # pragma: no cover - depends on Pint parser internals
            raise MemberBatchInputError(f"Invalid quantity string for '{field_name}': {raw}") from exc

    if isinstance(raw, Mapping):
        if "value" not in raw or "unit" not in raw:
            raise MemberBatchInputError(
                f"Quantity object for '{field_name}' must define 'value' and 'unit'."
            )
        return float(raw["value"]) * ureg(str(raw["unit"]))

    raise MemberBatchInputError(
        f"Unsupported quantity format for '{field_name}'. Use number, string or {{value, unit}} object."
    )


def _resolve_material(raw: Any, *, default_stress_unit: str) -> SteelMaterialModel:
    if isinstance(raw, str):
        return SteelMaterialLibrary.create_material(_canonicalize_material_name(raw))

    data = _require_mapping(raw, name="material")
    if "fy" not in data and "fu" not in data and "name" in data:
        return SteelMaterialLibrary.create_material(_canonicalize_material_name(str(data["name"])))

    name = str(data.get("name", "Custom steel"))

    fy = _to_quantity(data.get("fy"), default_unit=default_stress_unit, field_name="material.fy")
    fu = _to_quantity(data.get("fu"), default_unit=default_stress_unit, field_name="material.fu")
    elastic_modulus_raw = data.get("elastic_modulus", 200000.0)
    elastic_modulus = _to_quantity(
        elastic_modulus_raw,
        default_unit=default_stress_unit,
        field_name="material.elastic_modulus",
    )

    return SteelMaterialModel(
        name=name,
        fy=fy,
        fu=fu,
        elastic_modulus=elastic_modulus,
    )


def _extract_strength(result: VerificationResult, preferred_key: str) -> Any:
    if preferred_key in result.design_strengths:
        return result.design_strengths[preferred_key]
    return next(iter(result.design_strengths.values()))


def _build_minor_member_data(member_data: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    minor_member = dict(member_data)
    has_minor_specific = False

    for base_key in (
        "plastic_modulus",
        "elastic_section_modulus",
        "radius_of_gyration_y",
        "unbraced_length",
        "web_area",
        "section_family",
        "section_axis",
        "r_ts",
        "torsional_constant",
        "ho_distance",
        "c_warping",
        "c_b",
        "flange_slenderness",
        "web_slenderness",
    ):
        minor_key = f"{base_key}_minor"
        if minor_key in member_data and not _is_missing(member_data[minor_key]):
            minor_member[base_key] = member_data[minor_key]
            has_minor_specific = True

    if "section_axis" not in minor_member or _is_missing(minor_member["section_axis"]):
        minor_member["section_axis"] = "minor"

    if not has_minor_specific:
        minor_member["section_axis"] = "minor"

    return minor_member, not has_minor_specific


def _run_tension_case(
    *,
    case_data: Mapping[str, Any],
    material: SteelMaterialModel,
    code_name: str | None,
    unit_system: UnitSystem,
) -> VerificationResult:
    units = unit_set_for(unit_system)
    member_data = _require_mapping(case_data.get("member"), name="member")
    demand_data = _require_mapping(case_data.get("demand"), name="demand")

    member = TensionMember(
        gross_area=_to_quantity(member_data.get("gross_area"), default_unit=units.area, field_name="member.gross_area"),
        net_area=_to_quantity(member_data.get("net_area"), default_unit=units.area, field_name="member.net_area"),
        effective_net_factor=float(member_data.get("effective_net_factor", 1.0)),
    )
    checker = TensionMemberChecker(code=get_code(code_name))

    demand_raw = demand_data.get("tensile_demand", demand_data.get("tu"))
    if demand_raw is None:
        raise MemberBatchInputError("Tension case requires demand.tensile_demand or demand.tu.")

    return checker.verify(
        member=member,
        material=material,
        tensile_demand=_to_quantity(demand_raw, default_unit=units.force, field_name="demand.tensile_demand"),
    )


def _run_compression_case(
    *,
    case_data: Mapping[str, Any],
    material: SteelMaterialModel,
    code_name: str | None,
    unit_system: UnitSystem,
) -> VerificationResult:
    units = unit_set_for(unit_system)
    member_data = _require_mapping(case_data.get("member"), name="member")
    demand_data = _require_mapping(case_data.get("demand"), name="demand")

    member = CompressionMember(
        area=_to_quantity(member_data.get("area"), default_unit=units.area, field_name="member.area"),
        k_length=_to_quantity(member_data.get("k_length"), default_unit=units.length, field_name="member.k_length"),
        radius_of_gyration=_to_quantity(
            member_data.get("radius_of_gyration"),
            default_unit=units.length,
            field_name="member.radius_of_gyration",
        ),
    )
    checker = CompressionMemberChecker(code=get_code(code_name))

    demand_raw = demand_data.get("axial_demand", demand_data.get("pu"))
    if demand_raw is None:
        raise MemberBatchInputError("Compression case requires demand.axial_demand or demand.pu.")

    return checker.verify(
        member=member,
        material=material,
        axial_demand=_to_quantity(demand_raw, default_unit=units.force, field_name="demand.axial_demand"),
    )


def _run_flexure_shear_case(
    *,
    case_data: Mapping[str, Any],
    material: SteelMaterialModel,
    code_name: str | None,
    unit_system: UnitSystem,
) -> VerificationResult:
    units = unit_set_for(unit_system)
    member_data = _require_mapping(case_data.get("member"), name="member")
    demand_data = _require_mapping(case_data.get("demand"), name="demand")

    length_cubed = f"{units.length}^3"
    length_fourth = f"{units.length}^4"

    member = FlexureShearMember(
        plastic_modulus=_to_quantity(
            member_data.get("plastic_modulus"),
            default_unit=length_cubed,
            field_name="member.plastic_modulus",
        ),
        elastic_section_modulus=_to_quantity(
            member_data.get("elastic_section_modulus"),
            default_unit=length_cubed,
            field_name="member.elastic_section_modulus",
        ),
        radius_of_gyration_y=_to_quantity(
            member_data.get("radius_of_gyration_y"),
            default_unit=units.length,
            field_name="member.radius_of_gyration_y",
        ),
        unbraced_length=_to_quantity(
            member_data.get("unbraced_length"),
            default_unit=units.length,
            field_name="member.unbraced_length",
        ),
        web_area=_to_quantity(member_data.get("web_area"), default_unit=units.area, field_name="member.web_area"),
        section_family=str(member_data.get("section_family", "W")),
        section_axis=str(member_data.get("section_axis", "major")),
        r_ts=(
            _to_quantity(member_data.get("r_ts"), default_unit=units.length, field_name="member.r_ts")
            if "r_ts" in member_data
            else None
        ),
        torsional_constant=(
            _to_quantity(
                member_data.get("torsional_constant"),
                default_unit=length_fourth,
                field_name="member.torsional_constant",
            )
            if "torsional_constant" in member_data
            else None
        ),
        ho_distance=(
            _to_quantity(member_data.get("ho_distance"), default_unit=units.length, field_name="member.ho_distance")
            if "ho_distance" in member_data
            else None
        ),
        c_warping=float(member_data.get("c_warping", 1.0)),
        c_b=float(member_data.get("c_b", 1.0)),
        flange_slenderness=(
            float(member_data["flange_slenderness"]) if "flange_slenderness" in member_data else None
        ),
        web_slenderness=(float(member_data["web_slenderness"]) if "web_slenderness" in member_data else None),
    )
    checker = FlexureShearChecker(code=get_code(code_name))

    moment_raw = demand_data.get("moment_demand", demand_data.get("mu"))
    shear_raw = demand_data.get("shear_demand", demand_data.get("vu"))
    if moment_raw is None or shear_raw is None:
        raise MemberBatchInputError(
            "Flexure/shear case requires demand.moment_demand (or mu) and demand.shear_demand (or vu)."
        )

    return checker.verify(
        member=member,
        material=material,
        moment_demand=_to_quantity(moment_raw, default_unit=units.moment, field_name="demand.moment_demand"),
        shear_demand=_to_quantity(shear_raw, default_unit=units.force, field_name="demand.shear_demand"),
    )


def _run_combined_axial_flexure_case(
    *,
    case_data: Mapping[str, Any],
    material: SteelMaterialModel,
    code_name: str | None,
    unit_system: UnitSystem,
) -> VerificationResult:
    units = unit_set_for(unit_system)
    member_data = _require_mapping(case_data.get("member"), name="member")
    demand_data = _require_mapping(case_data.get("demand"), name="demand")

    axial_raw = demand_data.get("axial_demand", demand_data.get("pu"))
    major_moment_raw = demand_data.get("moment_demand", demand_data.get("mu"))
    minor_moment_raw = demand_data.get("moment_demand_minor", demand_data.get("mu_minor"))

    if axial_raw is None or major_moment_raw is None:
        raise MemberBatchInputError(
            "Combined axial/flexure case requires demand.axial_demand (or pu) and demand.moment_demand (or mu)."
        )

    compression_result = _run_compression_case(
        case_data=case_data,
        material=material,
        code_name=code_name,
        unit_system=unit_system,
    )

    major_flex_result = _run_flexure_shear_case(
        case_data={
            "member": dict(member_data),
            "demand": {
                "moment_demand": major_moment_raw,
                "shear_demand": 0.0,
            },
        },
        material=material,
        code_name=code_name,
        unit_system=unit_system,
    )

    notes: list[str] = []
    minor_flex_result: VerificationResult | None = None
    minor_moment_demand = None
    minor_moment_strength = None

    if minor_moment_raw is not None:
        minor_member_data, used_major_fallback = _build_minor_member_data(member_data)
        if used_major_fallback:
            notes.append(
                "Minor-axis properties were not provided; major-axis flexural properties were reused for Mu,y."
            )

        minor_flex_result = _run_flexure_shear_case(
            case_data={
                "member": minor_member_data,
                "demand": {
                    "moment_demand": minor_moment_raw,
                    "shear_demand": 0.0,
                },
            },
            material=material,
            code_name=code_name,
            unit_system=unit_system,
        )
        minor_moment_demand = _to_quantity(
            minor_moment_raw,
            default_unit=units.moment,
            field_name="demand.moment_demand_minor",
        )
        minor_moment_strength = _extract_strength(minor_flex_result, "Flexural strength (phi*Mn)")

    interaction_checker = CombinedAxialFlexureChecker(code=get_code(code_name))
    combined = interaction_checker.verify(
        axial_demand=_to_quantity(axial_raw, default_unit=units.force, field_name="demand.axial_demand"),
        axial_strength=_extract_strength(compression_result, "Compression strength (phi*Pn)"),
        major_moment_demand=_to_quantity(
            major_moment_raw,
            default_unit=units.moment,
            field_name="demand.moment_demand",
        ),
        major_moment_strength=_extract_strength(major_flex_result, "Flexural strength (phi*Mn)"),
        minor_moment_demand=minor_moment_demand,
        minor_moment_strength=minor_moment_strength,
        notes=notes,
    )

    component_summary = [
        "Component check summaries:",
        f"- Compression component DCR = {compression_result.demand_capacity_ratio:.4f}",
        f"- Major flexural component DCR = {major_flex_result.demand_capacity_ratio:.4f}",
    ]
    if minor_flex_result is not None:
        component_summary.append(f"- Minor flexural component DCR = {minor_flex_result.demand_capacity_ratio:.4f}")

    return VerificationResult(
        demand_capacity_ratio=combined.demand_capacity_ratio,
        limit_state_reached=combined.limit_state_reached,
        step_by_step_report=[*combined.step_by_step_report, *component_summary],
        design_strengths=combined.design_strengths,
        demand=combined.demand,
        code=combined.code,
    )


def _validate_scaling_controls(
    *,
    total_cases: int,
    chunk_size: int | None,
    max_workers: int,
) -> _ChunkExecutionMetrics:
    if total_cases < 1:
        raise MemberBatchInputError("At least one case is required for batch execution.")

    if max_workers < 1:
        raise MemberBatchInputError("max_workers must be >= 1.")

    if chunk_size is None:
        normalized_chunk_size = total_cases
    else:
        normalized_chunk_size = int(chunk_size)
        if normalized_chunk_size < 1:
            raise MemberBatchInputError("chunk_size must be >= 1 when provided.")

    total_chunks = (total_cases + normalized_chunk_size - 1) // normalized_chunk_size
    return _ChunkExecutionMetrics(
        total_cases=total_cases,
        chunk_size=normalized_chunk_size,
        total_chunks=total_chunks,
        max_workers=max_workers,
    )


def _execute_normalized_case(
    *,
    prepared_case: _PreparedCase,
    default_code: Any,
    normalized_unit_system: UnitSystem,
    include_alternate: bool,
) -> MemberBatchCaseResult:
    normalized_case = prepared_case.case_data
    case_id = str(normalized_case.get("id", f"case-{prepared_case.index + 1}"))
    check_name = str(normalized_case.get("check", "")).strip().lower()
    case_code_name = normalized_case.get("code", default_code)

    try:
        material = _resolve_material(
            normalized_case.get("material", "A36"),
            default_stress_unit=unit_set_for(normalized_unit_system).stress,
        )

        if check_name == "tension":
            result = _run_tension_case(
                case_data=normalized_case,
                material=material,
                code_name=case_code_name,
                unit_system=normalized_unit_system,
            )
        elif check_name == "compression":
            result = _run_compression_case(
                case_data=normalized_case,
                material=material,
                code_name=case_code_name,
                unit_system=normalized_unit_system,
            )
        elif check_name == "flexure_shear":
            result = _run_flexure_shear_case(
                case_data=normalized_case,
                material=material,
                code_name=case_code_name,
                unit_system=normalized_unit_system,
            )
        elif check_name == "combined_axial_flexure":
            result = _run_combined_axial_flexure_case(
                case_data=normalized_case,
                material=material,
                code_name=case_code_name,
                unit_system=normalized_unit_system,
            )
        else:
            raise MemberBatchInputError(
                "Unsupported check "
                f"'{check_name}'. Use tension, compression, flexure_shear or combined_axial_flexure."
            )

        passes_flag = result.demand_capacity_ratio <= 1.0
        case_report = {
            "id": case_id,
            "check": check_name,
            "success": True,
            "passes": passes_flag,
            "demand_capacity_ratio": result.demand_capacity_ratio,
            "limit_state_reached": result.limit_state_reached,
            "result": result.as_dict(unit_system=normalized_unit_system, include_alternate=include_alternate),
        }
        return MemberBatchCaseResult(
            case_id=case_id,
            check=check_name,
            success=True,
            passes=passes_flag,
            demand_capacity_ratio=result.demand_capacity_ratio,
            payload=case_report,
        )

    except Exception as exc:
        error_report = {
            "id": case_id,
            "check": check_name,
            "success": False,
            "passes": None,
            "demand_capacity_ratio": None,
            "error": str(exc),
        }
        return MemberBatchCaseResult(
            case_id=case_id,
            check=check_name,
            success=False,
            passes=None,
            demand_capacity_ratio=None,
            payload=error_report,
        )


def run_member_batch(
    payload: Mapping[str, Any],
    *,
    unit_system: UnitSystemLike = UnitSystem.SI,
    include_alternate: bool = True,
    profile_catalog: LocalProfileCatalog | None = None,
    chunk_size: int | None = None,
    max_workers: int = 1,
    run_id: str | None = None,
    max_duration_seconds: float | None = None,
) -> dict[str, Any]:
    """Execute member verification cases from a JSON-compatible payload.

    Expected payload format:

    {
      "code": "aisc360-16",               # optional global default
      "cases": [
        {
          "id": "T1",
          "check": "tension|compression|flexure_shear",
          "material": "A36" | {"name": ..., "fy": ..., "fu": ...},
          "member": {...},
          "demand": {...},
          "code": "optional-case-code-override"
        }
      ]
    }

    Numbers are interpreted in the selected unit-system defaults.
    You can override units using strings (for example, "180 kN") or
    objects with ``{"value": number, "unit": "..."}``.
    """
    normalized_unit_system = parse_unit_system(unit_system)
    data = _require_mapping(payload, name="payload")

    raw_cases = data.get("cases")
    if (not isinstance(raw_cases, list) or not raw_cases) and isinstance(data.get("payload"), Mapping):
        wrapper_payload = _require_mapping(data.get("payload"), name="payload")
        raw_cases = wrapper_payload.get("cases")
        if "code" not in data and "code" in wrapper_payload:
            data = {**dict(data), "code": wrapper_payload.get("code")}

    if not isinstance(raw_cases, list) or not raw_cases:
        raise MemberBatchInputError("payload.cases must be a non-empty list.")

    active_run_id = _normalize_run_id(run_id)
    started_at_utc = _now_utc_iso()
    started_perf = perf_counter()
    normalized_timeout_seconds = _normalize_timeout_seconds(max_duration_seconds)
    _enforce_timeout(started_perf=started_perf, max_duration_seconds=normalized_timeout_seconds)

    scaling = _validate_scaling_controls(
        total_cases=len(raw_cases),
        chunk_size=chunk_size,
        max_workers=max_workers,
    )

    _log_batch_event(
        logger=BATCH_LOGGER,
        event="batch_started",
        run_id=active_run_id,
        total_cases=len(raw_cases),
        chunk_size=scaling.chunk_size,
        max_workers=scaling.max_workers,
        total_chunks=scaling.total_chunks,
    )

    default_code = data.get("code")
    active_profile_catalog = profile_catalog

    prepared_cases: list[_PreparedCase] = []

    for index, raw_case in enumerate(raw_cases):
        case_data = _require_mapping(raw_case, name=f"cases[{index}]")

        if active_profile_catalog is None and not _is_missing(case_data.get("profile")):
            active_profile_catalog = LocalProfileCatalog.default()

        normalized_case = _normalize_case_definition(
            case_data,
            profile_catalog=active_profile_catalog,
        )
        prepared_cases.append(_PreparedCase(index=index, case_data=normalized_case))

    ordered_case_results: list[MemberBatchCaseResult | None] = [None] * len(prepared_cases)

    def _process_single(prepared_case: _PreparedCase) -> tuple[int, MemberBatchCaseResult]:
        return (
            prepared_case.index,
            _execute_normalized_case(
                prepared_case=prepared_case,
                default_code=default_code,
                normalized_unit_system=normalized_unit_system,
                include_alternate=include_alternate,
            ),
        )

    if scaling.max_workers == 1:
        for chunk_index, start in enumerate(range(0, len(prepared_cases), scaling.chunk_size), start=1):
            _enforce_timeout(started_perf=started_perf, max_duration_seconds=normalized_timeout_seconds)
            chunk_started_perf = perf_counter()
            chunk = prepared_cases[start : start + scaling.chunk_size]
            chunk_results: list[MemberBatchCaseResult] = []
            for prepared_case in chunk:
                _enforce_timeout(started_perf=started_perf, max_duration_seconds=normalized_timeout_seconds)
                result_index, case_result = _process_single(prepared_case)
                ordered_case_results[result_index] = case_result
                chunk_results.append(case_result)

            chunk_duration_ms = (perf_counter() - chunk_started_perf) * 1000.0
            chunk_errors = sum(1 for item in chunk_results if not item.success)
            _log_batch_event(
                logger=BATCH_LOGGER,
                event="batch_chunk_completed",
                run_id=active_run_id,
                chunk_index=chunk_index,
                chunk_size=len(chunk_results),
                chunk_duration_ms=round(chunk_duration_ms, 3),
                chunk_errors=chunk_errors,
            )
    else:
        with ThreadPoolExecutor(max_workers=scaling.max_workers) as executor:
            for chunk_index, start in enumerate(range(0, len(prepared_cases), scaling.chunk_size), start=1):
                _enforce_timeout(started_perf=started_perf, max_duration_seconds=normalized_timeout_seconds)
                chunk_started_perf = perf_counter()
                chunk = prepared_cases[start : start + scaling.chunk_size]
                concurrent_chunk_results: list[MemberBatchCaseResult] = []
                for result_index, case_result in executor.map(_process_single, chunk):
                    _enforce_timeout(started_perf=started_perf, max_duration_seconds=normalized_timeout_seconds)
                    ordered_case_results[result_index] = case_result
                    concurrent_chunk_results.append(case_result)

                chunk_duration_ms = (perf_counter() - chunk_started_perf) * 1000.0
                chunk_errors = sum(1 for item in concurrent_chunk_results if not item.success)
                _log_batch_event(
                    logger=BATCH_LOGGER,
                    event="batch_chunk_completed",
                    run_id=active_run_id,
                    chunk_index=chunk_index,
                    chunk_size=len(concurrent_chunk_results),
                    chunk_duration_ms=round(chunk_duration_ms, 3),
                    chunk_errors=chunk_errors,
                )

    case_results = [item for item in ordered_case_results if item is not None]
    if len(case_results) != len(prepared_cases):
        raise RuntimeError("Batch execution produced incomplete case results.")

    serialized_cases = [item.payload for item in case_results]

    passed_cases = sum(1 for item in case_results if item.success and item.passes is True)
    failed_cases = sum(1 for item in case_results if not item.success)
    not_passing_cases = sum(1 for item in case_results if item.success and item.passes is False)
    finished_at_utc = _now_utc_iso()
    duration_ms = (perf_counter() - started_perf) * 1000.0
    throughput_cases_per_sec = (len(case_results) * 1000.0 / duration_ms) if duration_ms > 0.0 else 0.0
    error_rate_percent = (failed_cases * 100.0 / len(case_results)) if case_results else 0.0

    _log_batch_event(
        logger=BATCH_LOGGER,
        event="batch_completed",
        run_id=active_run_id,
        total_cases=len(case_results),
        failed_cases=failed_cases,
        duration_ms=round(duration_ms, 3),
        throughput_cases_per_sec=round(throughput_cases_per_sec, 3),
    )

    return {
        "unit_system": normalized_unit_system.value,
        "total_cases": len(case_results),
        "executed_cases": len(case_results) - failed_cases,
        "failed_cases": failed_cases,
        "passing_cases": passed_cases,
        "not_passing_cases": not_passing_cases,
        "execution": {
            "run_id": active_run_id,
            "correlation_id": active_run_id,
            "chunk_size": scaling.chunk_size,
            "max_workers": scaling.max_workers,
            "total_chunks": scaling.total_chunks,
            "started_at_utc": started_at_utc,
            "finished_at_utc": finished_at_utc,
            "duration_ms": round(duration_ms, 3),
            "throughput_cases_per_sec": round(throughput_cases_per_sec, 3),
            "error_rate_percent": round(error_rate_percent, 3),
        },
        "cases": serialized_cases,
    }
