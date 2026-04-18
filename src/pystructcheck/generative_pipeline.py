"""Generative design pipeline for enterprise structural optimization.

This module provides a full workflow for:
1) BIM/CAD parsing (DXF, IFC, SAP/ETABS-like XML) with traceability.
2) Constraint-aware fitness evaluation using Enterprise3DSolver.
3) Parallelized and cached GA optimization with queue-based batch execution.
4) Multi-objective support (weight, cost, CO2), reliability and sensitivity diagnostics.
5) Auditable JSON reports for governance and reproducibility.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import importlib
import importlib.util
import json
import sqlite3
import threading
import time
import xml.etree.ElementTree as et
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence, overload

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

ezdxf: Any
if importlib.util.find_spec("ezdxf") is not None:  # pragma: no cover - optional dependency path
    ezdxf = importlib.import_module("ezdxf")
else:  # pragma: no cover - optional dependency path
    ezdxf = None

ifcopenshell: Any
if importlib.util.find_spec("ifcopenshell") is not None:  # pragma: no cover - optional dependency path
    ifcopenshell = importlib.import_module("ifcopenshell")
else:  # pragma: no cover - optional dependency path
    ifcopenshell = None

from .enterprise3d import Enterprise3DSolver, FrameElement3D, Node3D


Vector6Tuple = tuple[float, float, float, float, float, float]
Bool6Tuple = tuple[bool, bool, bool, bool, bool, bool]
ObjectiveWeights = Mapping[str, float]
_SUPPORTED_INPUT_FORMATS = {"dxf", "ifc", "sap_xml"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _normalize_input_format(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in _SUPPORTED_INPUT_FORMATS:
        supported = ", ".join(sorted(_SUPPORTED_INPUT_FORMATS))
        raise ValueError(f"Unsupported input format '{value}'. Use one of: {supported}")
    return normalized


def _write_json_document(payload: Mapping[str, Any], output_path: str | Path) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


@dataclass(frozen=True, slots=True)
class SectionProfile3D:
    """Section/material package used as GA gene options.

    Units expected by default:
    - area: m^2
    - inertia_y, inertia_z, torsional_constant: m^4
    - section_modulus_y, section_modulus_z: m^3
    - density: kg/m^3
    - yield_stress: Pa
    - elastic_modulus, shear_modulus: Pa
    - cost_per_kg: monetary units / kg
    - co2_per_kg: kgCO2e / kg
    """

    name: str
    area: float
    inertia_y: float
    inertia_z: float
    torsional_constant: float
    section_modulus_y: float
    section_modulus_z: float
    density: float
    yield_stress: float
    elastic_modulus: float = 210.0e9
    shear_modulus: float = 80.0e9
    cost_per_kg: float = 0.0
    co2_per_kg: float = 0.0

    def __post_init__(self) -> None:
        if self.area <= 0.0:
            raise ValueError("area must be positive.")
        if self.inertia_y <= 0.0:
            raise ValueError("inertia_y must be positive.")
        if self.inertia_z <= 0.0:
            raise ValueError("inertia_z must be positive.")
        if self.torsional_constant <= 0.0:
            raise ValueError("torsional_constant must be positive.")
        if self.section_modulus_y <= 0.0:
            raise ValueError("section_modulus_y must be positive.")
        if self.section_modulus_z <= 0.0:
            raise ValueError("section_modulus_z must be positive.")
        if self.density <= 0.0:
            raise ValueError("density must be positive.")
        if self.yield_stress <= 0.0:
            raise ValueError("yield_stress must be positive.")
        if self.elastic_modulus <= 0.0:
            raise ValueError("elastic_modulus must be positive.")
        if self.shear_modulus <= 0.0:
            raise ValueError("shear_modulus must be positive.")
        if self.cost_per_kg < 0.0:
            raise ValueError("cost_per_kg must be >= 0.")
        if self.co2_per_kg < 0.0:
            raise ValueError("co2_per_kg must be >= 0.")


@dataclass(frozen=True, slots=True)
class ParsedWireframeModel:
    """Topology extracted from BIM/CAD sources with traceability metadata."""

    node_coordinates: NDArray[np.float64]
    connectivity: NDArray[np.int64]
    nodes: list[Node3D]
    elements: list[FrameElement3D]
    traceability: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class GenerativeDesignProblem:
    """Optimization problem definition for the GA engine."""

    node_coordinates: NDArray[np.float64]
    connectivity: NDArray[np.int64]
    profiles: tuple[SectionProfile3D, ...]
    supports: Mapping[int, Bool6Tuple]
    nodal_loads: Mapping[int, Vector6Tuple]
    deflection_limit_ratio: float = 360.0
    penalty_scale: float = 1.0e12
    penalty_factor: float = 1.0e15
    geometric_iterations: int = 1
    objective_weights: ObjectiveWeights = field(
        default_factory=lambda: {"weight": 1.0, "cost": 0.0, "co2": 0.0}
    )

    def __post_init__(self) -> None:
        if self.node_coordinates.ndim != 2 or self.node_coordinates.shape[1] != 3:
            raise ValueError("node_coordinates must have shape (n, 3).")
        if self.connectivity.ndim != 2 or self.connectivity.shape[1] != 2:
            raise ValueError("connectivity must have shape (m, 2).")
        if len(self.profiles) == 0:
            raise ValueError("profiles must not be empty.")
        if self.deflection_limit_ratio <= 0.0:
            raise ValueError("deflection_limit_ratio must be positive.")
        if self.penalty_scale <= 0.0:
            raise ValueError("penalty_scale must be positive.")
        if self.penalty_factor <= 0.0:
            raise ValueError("penalty_factor must be positive.")
        if self.geometric_iterations <= 0:
            raise ValueError("geometric_iterations must be >= 1.")

        node_count = int(self.node_coordinates.shape[0])
        for node_index, restraints in self.supports.items():
            idx = int(node_index)
            if idx < 0 or idx >= node_count:
                raise ValueError(f"Support node index out of bounds: {idx}")
            if len(restraints) != 6:
                raise ValueError("Each support must contain 6 boolean flags.")

        for node_index, loads in self.nodal_loads.items():
            idx = int(node_index)
            if idx < 0 or idx >= node_count:
                raise ValueError(f"Load node index out of bounds: {idx}")
            if len(loads) != 6:
                raise ValueError("Each nodal load must contain 6 values.")

        normalized_weights = {"weight": 0.0, "cost": 0.0, "co2": 0.0}
        for key, value in self.objective_weights.items():
            if key not in normalized_weights:
                continue
            normalized_weights[key] = float(value)

        if any(weight < 0.0 for weight in normalized_weights.values()):
            raise ValueError("objective weights must be non-negative.")
        if sum(normalized_weights.values()) <= 0.0:
            raise ValueError("At least one objective weight must be > 0.")

        object.__setattr__(self, "objective_weights", normalized_weights)

    @property
    def element_count(self) -> int:
        return int(self.connectivity.shape[0])

    @property
    def reference_length(self) -> float:
        start = self.node_coordinates[self.connectivity[:, 0]]
        end = self.node_coordinates[self.connectivity[:, 1]]
        lengths = np.linalg.norm(end - start, axis=1)
        return float(np.max(lengths))


@dataclass(frozen=True, slots=True)
class FitnessReport:
    """Detailed fitness breakdown for diagnostics and reporting."""

    total_weight: float
    total_cost: float
    total_co2: float
    objective_score: float
    displacement_penalty: float
    yielding_penalty: float
    constraint_violation_score: float
    fitness_score: float
    max_displacement: float
    allowable_displacement: float
    max_utilization_ratio: float


@dataclass(frozen=True, slots=True)
class GAResult:
    """Optimization result from the genetic algorithm."""

    best_genes: NDArray[np.int64]
    best_fitness: float
    history_best: list[float]
    history_mean: list[float]
    runtime_seconds: float = 0.0
    evaluations: int = 0


@dataclass(frozen=True, slots=True)
class SensitivityEntry:
    """Single-element sensitivity result around a selected design."""

    element_index: int
    current_profile_index: int
    suggested_profile_index: int
    delta_fitness: float


@dataclass(frozen=True, slots=True)
class ReliabilityReport:
    """Monte Carlo reliability estimate for a deterministic design."""

    sample_count: int
    failure_count: int
    failure_probability: float
    mean_max_displacement: float
    mean_max_utilization_ratio: float


@dataclass(frozen=True, slots=True)
class OptimizationJobSpec:
    """Batch queue job definition for multi-project optimization."""

    job_id: str
    model_path: str
    profiles_path: str
    supports_path: str
    loads_path: str
    input_format: str = "dxf"
    output_path: str | None = None
    layer: str = "Estructura_Principal"
    merge_tolerance: float = 0.001
    population: int = 100
    generations: int = 50
    mutation_rate: float = 0.10
    parallel_workers: int = 1
    seed: int | None = None
    objective_weights: ObjectiveWeights = field(
        default_factory=lambda: {"weight": 1.0, "cost": 0.0, "co2": 0.0}
    )
    cache_path: str | None = None
    traceability_output: str | None = None
    audit_output: str | None = None
    reliability_samples: int = 0
    sensitivity_top_k: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_format", _normalize_input_format(self.input_format))
        if self.merge_tolerance <= 0.0:
            raise ValueError("merge_tolerance must be positive.")
        if self.population <= 2:
            raise ValueError("population must be > 2.")
        if self.generations <= 0:
            raise ValueError("generations must be positive.")
        if not 0.0 <= self.mutation_rate <= 1.0:
            raise ValueError("mutation_rate must be in [0, 1].")
        if self.parallel_workers <= 0:
            raise ValueError("parallel_workers must be >= 1.")
        if self.reliability_samples < 0:
            raise ValueError("reliability_samples must be >= 0.")
        if self.sensitivity_top_k < 0:
            raise ValueError("sensitivity_top_k must be >= 0.")

        weights = {"weight": 0.0, "cost": 0.0, "co2": 0.0}
        for key, value in self.objective_weights.items():
            if key in weights:
                weights[key] = float(value)
        if any(v < 0.0 for v in weights.values()):
            raise ValueError("objective weights must be non-negative.")
        if sum(weights.values()) <= 0.0:
            raise ValueError("At least one objective weight must be > 0.")
        object.__setattr__(self, "objective_weights", weights)


@dataclass(frozen=True, slots=True)
class OptimizationJobResult:
    """Batch queue execution result."""

    job_id: str
    success: bool
    runtime_seconds: float
    best_fitness: float | None
    output_path: str | None
    error: str | None = None


class PersistentGenomeCache:
    """SQLite-backed persistent cache for genome fitness reports."""

    def __init__(self, cache_path: str | Path) -> None:
        self.cache_path = Path(cache_path)
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._initialize()

    def _initialize(self) -> None:
        with closing(sqlite3.connect(str(self.cache_path))) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS genome_fitness_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                )
                """
            )
            connection.commit()

    def get(self, cache_key: str) -> FitnessReport | None:
        with self._lock:
            with closing(sqlite3.connect(str(self.cache_path))) as connection:
                row = connection.execute(
                    "SELECT payload_json FROM genome_fitness_cache WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
        if row is None:
            return None
        payload = json.loads(str(row[0]))
        return FitnessFunction.payload_to_report(payload)

    def set(self, cache_key: str, report: FitnessReport) -> None:
        payload_json = json.dumps(FitnessFunction.report_to_payload(report), separators=(",", ":"))
        with self._lock:
            with closing(sqlite3.connect(str(self.cache_path))) as connection:
                connection.execute(
                    """
                    INSERT INTO genome_fitness_cache (cache_key, payload_json, updated_at_utc)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key)
                    DO UPDATE SET payload_json=excluded.payload_json, updated_at_utc=excluded.updated_at_utc
                    """,
                    (cache_key, payload_json, _utc_now_iso()),
                )
                connection.commit()


class BIM_Parser:
    """Parse BIM/CAD wireframe data into solver-ready topology with traceability."""

    def parse_model(
        self,
        file_path: str | Path,
        *,
        input_format: str,
        target_layer: str = "Estructura_Principal",
        merge_tolerance: float = 0.001,
        default_profile: SectionProfile3D | None = None,
    ) -> ParsedWireframeModel:
        normalized_format = _normalize_input_format(input_format)
        if normalized_format == "dxf":
            return self.parse_dxf_wireframe(
                file_path,
                target_layer=target_layer,
                merge_tolerance=merge_tolerance,
                default_profile=default_profile,
            )
        if normalized_format == "ifc":
            return self.parse_ifc_wireframe(
                file_path,
                merge_tolerance=merge_tolerance,
                default_profile=default_profile,
            )
        return self.parse_sap_xml_wireframe(
            file_path,
            merge_tolerance=merge_tolerance,
            default_profile=default_profile,
        )

    def parse_wireframe(
        self,
        file_path: str | Path,
        *,
        target_layer: str = "Estructura_Principal",
        merge_tolerance: float = 0.001,
        default_profile: SectionProfile3D | None = None,
    ) -> ParsedWireframeModel:
        """Backward-compatible DXF parser alias."""
        return self.parse_dxf_wireframe(
            file_path,
            target_layer=target_layer,
            merge_tolerance=merge_tolerance,
            default_profile=default_profile,
        )

    def parse_dxf_wireframe(
        self,
        file_path: str | Path,
        *,
        target_layer: str = "Estructura_Principal",
        merge_tolerance: float = 0.001,
        default_profile: SectionProfile3D | None = None,
    ) -> ParsedWireframeModel:
        if ezdxf is None:
            raise RuntimeError("ezdxf is required for DXF parsing. Install with: pip install ezdxf")
        if merge_tolerance <= 0.0:
            raise ValueError("merge_tolerance must be positive.")

        profile = default_profile or self._default_profile()
        dxf_doc = ezdxf.readfile(str(file_path))
        modelspace = dxf_doc.modelspace()

        raw_points: list[NDArray[np.float64]] = []
        raw_connectivity: list[tuple[int, int]] = []
        source_node_ids: list[str] = []
        source_element_ids: list[str] = []

        for entity in modelspace:
            if entity.dxftype() != "LINE":
                continue
            if str(entity.dxf.layer) != target_layer:
                continue

            source_id = str(getattr(entity.dxf, "handle", "LINE"))
            start = np.array([entity.dxf.start.x, entity.dxf.start.y, entity.dxf.start.z], dtype=np.float64)
            end = np.array([entity.dxf.end.x, entity.dxf.end.y, entity.dxf.end.z], dtype=np.float64)

            start_idx = len(raw_points)
            raw_points.append(start)
            source_node_ids.append(f"{source_id}:start")

            end_idx = len(raw_points)
            raw_points.append(end)
            source_node_ids.append(f"{source_id}:end")

            raw_connectivity.append((start_idx, end_idx))
            source_element_ids.append(source_id)

        if not raw_connectivity:
            raise ValueError(f"No LINE entities found in layer '{target_layer}'.")

        return self._build_parsed_model(
            raw_points=np.asarray(raw_points, dtype=np.float64),
            raw_connectivity=np.asarray(raw_connectivity, dtype=np.int64),
            source_node_ids=source_node_ids,
            source_element_ids=source_element_ids,
            profile=profile,
            merge_tolerance=merge_tolerance,
            source_format="dxf",
            source_file=file_path,
        )

    def parse_ifc_wireframe(
        self,
        file_path: str | Path,
        *,
        merge_tolerance: float = 0.001,
        default_profile: SectionProfile3D | None = None,
    ) -> ParsedWireframeModel:
        if ifcopenshell is None:
            raise RuntimeError("ifcopenshell is required for IFC parsing. Install with: pip install ifcopenshell")
        if merge_tolerance <= 0.0:
            raise ValueError("merge_tolerance must be positive.")

        profile = default_profile or self._default_profile()
        ifc_model = ifcopenshell.open(str(file_path))

        raw_points: list[NDArray[np.float64]] = []
        raw_connectivity: list[tuple[int, int]] = []
        source_node_ids: list[str] = []
        source_element_ids: list[str] = []

        for polyline in ifc_model.by_type("IfcPolyline"):
            points: list[NDArray[np.float64]] = []
            for point in getattr(polyline, "Points", []):
                coords = list(getattr(point, "Coordinates", []))
                if len(coords) < 2:
                    continue
                if len(coords) == 2:
                    coords.append(0.0)
                points.append(np.asarray(coords[:3], dtype=np.float64))

            if len(points) >= 2:
                self._append_polyline_segments(
                    points,
                    raw_points=raw_points,
                    raw_connectivity=raw_connectivity,
                    source_node_ids=source_node_ids,
                    source_element_ids=source_element_ids,
                    source_prefix=f"ifc_polyline:{polyline.id()}",
                )

        for indexed_curve in ifc_model.by_type("IfcIndexedPolyCurve"):
            coord_list = getattr(getattr(indexed_curve, "Points", None), "CoordList", None)
            if not coord_list:
                continue

            points = []
            for coords in coord_list:
                if len(coords) < 2:
                    continue
                row = [float(coords[0]), float(coords[1]), float(coords[2]) if len(coords) >= 3 else 0.0]
                points.append(np.asarray(row, dtype=np.float64))

            if len(points) >= 2:
                self._append_polyline_segments(
                    points,
                    raw_points=raw_points,
                    raw_connectivity=raw_connectivity,
                    source_node_ids=source_node_ids,
                    source_element_ids=source_element_ids,
                    source_prefix=f"ifc_indexed_curve:{indexed_curve.id()}",
                )

        if not raw_connectivity:
            raise ValueError("No polyline geometry found in IFC model for wireframe parsing.")

        return self._build_parsed_model(
            raw_points=np.asarray(raw_points, dtype=np.float64),
            raw_connectivity=np.asarray(raw_connectivity, dtype=np.int64),
            source_node_ids=source_node_ids,
            source_element_ids=source_element_ids,
            profile=profile,
            merge_tolerance=merge_tolerance,
            source_format="ifc",
            source_file=file_path,
        )

    def parse_sap_xml_wireframe(
        self,
        file_path: str | Path,
        *,
        merge_tolerance: float = 0.001,
        default_profile: SectionProfile3D | None = None,
    ) -> ParsedWireframeModel:
        if merge_tolerance <= 0.0:
            raise ValueError("merge_tolerance must be positive.")

        profile = default_profile or self._default_profile()
        root = et.parse(Path(file_path)).getroot()

        node_tags = {"Node", "Joint", "Point", "JointCoord", "PointObj"}
        frame_tags = {"Frame", "Element", "Member", "FrameObj", "LineElement"}

        nodes: dict[str, NDArray[np.float64]] = {}
        for element in root.iter():
            tag = element.tag.rsplit("}", maxsplit=1)[-1]
            if tag not in node_tags:
                continue

            node_id = self._find_first_attr(element, ["id", "ID", "name", "Name", "joint", "Joint", "point", "Point"])
            x = self._find_first_float_attr(element, ["x", "X", "x_coord", "XCoord"])
            y = self._find_first_float_attr(element, ["y", "Y", "y_coord", "YCoord"])
            z = self._find_first_float_attr(element, ["z", "Z", "z_coord", "ZCoord"])
            if node_id is None or x is None or y is None or z is None:
                continue
            nodes[str(node_id)] = np.asarray([x, y, z], dtype=np.float64)

        if not nodes:
            raise ValueError("No nodes with coordinates found in SAP/ETABS XML file.")

        node_id_to_raw: dict[str, int] = {}
        raw_points: list[NDArray[np.float64]] = []
        source_node_ids: list[str] = []
        for node_id, coords in nodes.items():
            node_id_to_raw[node_id] = len(raw_points)
            raw_points.append(coords)
            source_node_ids.append(node_id)

        raw_connectivity: list[tuple[int, int]] = []
        source_element_ids: list[str] = []

        for element in root.iter():
            tag = element.tag.rsplit("}", maxsplit=1)[-1]
            if tag not in frame_tags:
                continue

            element_id = self._find_first_attr(element, ["id", "ID", "name", "Name", "label", "Label"]) or f"elem_{len(raw_connectivity)}"
            node_i = self._find_first_attr(element, ["i", "I", "ni", "NodeI", "JointI", "i_end", "IEnd"])
            node_j = self._find_first_attr(element, ["j", "J", "nj", "NodeJ", "JointJ", "j_end", "JEnd"])

            if node_i is None or node_j is None:
                continue

            i_key = str(node_i)
            j_key = str(node_j)
            if i_key not in node_id_to_raw or j_key not in node_id_to_raw:
                continue

            raw_connectivity.append((node_id_to_raw[i_key], node_id_to_raw[j_key]))
            source_element_ids.append(str(element_id))

        if not raw_connectivity:
            raise ValueError("No frame/member connectivity found in SAP/ETABS XML file.")

        return self._build_parsed_model(
            raw_points=np.asarray(raw_points, dtype=np.float64),
            raw_connectivity=np.asarray(raw_connectivity, dtype=np.int64),
            source_node_ids=source_node_ids,
            source_element_ids=source_element_ids,
            profile=profile,
            merge_tolerance=merge_tolerance,
            source_format="sap_xml",
            source_file=file_path,
        )

    @overload
    def merge_nodes(
        self,
        points: NDArray[np.float64],
        connectivity: NDArray[np.int64],
        *,
        tolerance: float,
        return_point_mapping: Literal[False] = False,
    ) -> tuple[NDArray[np.float64], NDArray[np.int64]]: ...

    @overload
    def merge_nodes(
        self,
        points: NDArray[np.float64],
        connectivity: NDArray[np.int64],
        *,
        tolerance: float,
        return_point_mapping: Literal[True],
    ) -> tuple[NDArray[np.float64], NDArray[np.int64], NDArray[np.int64]]: ...

    def merge_nodes(
        self,
        points: NDArray[np.float64],
        connectivity: NDArray[np.int64],
        *,
        tolerance: float,
        return_point_mapping: bool = False,
    ) -> (
        tuple[NDArray[np.float64], NDArray[np.int64]]
        | tuple[NDArray[np.float64], NDArray[np.int64], NDArray[np.int64]]
    ):
        """Merge points closer than tolerance and remap connectivity.

        Uses KDTree neighborhood search + union-find clustering.
        """
        if tolerance <= 0.0:
            raise ValueError("tolerance must be positive.")
        if points.ndim != 2 or points.shape[1] != 3:
            raise ValueError("points must have shape (n, 3).")
        if connectivity.ndim != 2 or connectivity.shape[1] != 2:
            raise ValueError("connectivity must have shape (m, 2).")
        if points.shape[0] == 0:
            raise ValueError("points must not be empty.")

        point_count = int(points.shape[0])
        parent = np.arange(point_count, dtype=np.int64)

        def find(node: int) -> int:
            while parent[node] != node:
                parent[node] = parent[parent[node]]
                node = int(parent[node])
            return node

        def union(a: int, b: int) -> None:
            root_a = find(a)
            root_b = find(b)
            if root_a == root_b:
                return
            if root_a < root_b:
                parent[root_b] = root_a
            else:
                parent[root_a] = root_b

        tree = cKDTree(points)
        for i, j in tree.query_pairs(r=tolerance):
            union(int(i), int(j))

        groups: dict[int, list[int]] = {}
        for idx in range(point_count):
            root = find(idx)
            groups.setdefault(root, []).append(idx)

        merged_points_list: list[NDArray[np.float64]] = []
        root_to_new: dict[int, int] = {}
        for new_idx, root in enumerate(sorted(groups)):
            coords = points[np.asarray(groups[root], dtype=np.int64)]
            centroid = np.mean(coords, axis=0)
            merged_points_list.append(centroid)
            root_to_new[root] = new_idx

        point_to_merged = np.empty(point_count, dtype=np.int64)
        for idx in range(point_count):
            point_to_merged[idx] = root_to_new[find(idx)]

        merged_connectivity_list: list[tuple[int, int]] = []
        seen: set[tuple[int, int]] = set()
        for raw_start, raw_end in connectivity:
            start = int(point_to_merged[int(raw_start)])
            end = int(point_to_merged[int(raw_end)])
            if start == end:
                continue
            key = (start, end) if start < end else (end, start)
            if key in seen:
                continue
            seen.add(key)
            merged_connectivity_list.append((start, end))

        if not merged_connectivity_list:
            raise ValueError("All elements collapsed after node merge. Reduce tolerance.")

        merged_points = np.asarray(merged_points_list, dtype=np.float64)
        merged_connectivity = np.asarray(merged_connectivity_list, dtype=np.int64)
        if return_point_mapping:
            return merged_points, merged_connectivity, point_to_merged
        return merged_points, merged_connectivity

    def write_traceability_manifest(self, parsed_model: ParsedWireframeModel, output_path: str | Path) -> None:
        if parsed_model.traceability is None:
            raise ValueError("Parsed model does not contain traceability metadata.")
        _write_json_document(parsed_model.traceability, output_path)

    def _default_profile(self) -> SectionProfile3D:
        return SectionProfile3D(
            name="DEFAULT",
            area=0.01,
            inertia_y=8.333e-6,
            inertia_z=8.333e-6,
            torsional_constant=2.0e-5,
            section_modulus_y=8.0e-5,
            section_modulus_z=8.0e-5,
            density=7850.0,
            yield_stress=355.0e6,
            cost_per_kg=0.0,
            co2_per_kg=0.0,
        )

    def _append_polyline_segments(
        self,
        points: Sequence[NDArray[np.float64]],
        *,
        raw_points: list[NDArray[np.float64]],
        raw_connectivity: list[tuple[int, int]],
        source_node_ids: list[str],
        source_element_ids: list[str],
        source_prefix: str,
    ) -> None:
        for local_index in range(len(points) - 1):
            start_idx = len(raw_points)
            raw_points.append(points[local_index])
            source_node_ids.append(f"{source_prefix}:n{local_index}")

            end_idx = len(raw_points)
            raw_points.append(points[local_index + 1])
            source_node_ids.append(f"{source_prefix}:n{local_index + 1}")

            raw_connectivity.append((start_idx, end_idx))
            source_element_ids.append(f"{source_prefix}:e{local_index}")

    def _build_parsed_model(
        self,
        *,
        raw_points: NDArray[np.float64],
        raw_connectivity: NDArray[np.int64],
        source_node_ids: Sequence[str],
        source_element_ids: Sequence[str],
        profile: SectionProfile3D,
        merge_tolerance: float,
        source_format: str,
        source_file: str | Path,
    ) -> ParsedWireframeModel:
        merged_points, merged_connectivity, point_to_merged = self.merge_nodes(
            raw_points,
            raw_connectivity,
            tolerance=merge_tolerance,
            return_point_mapping=True,
        )

        nodes = [Node3D(float(p[0]), float(p[1]), float(p[2])) for p in merged_points]

        elements: list[FrameElement3D] = []
        for pair in merged_connectivity:
            i, j = int(pair[0]), int(pair[1])
            elements.append(
                FrameElement3D(
                    node_i=nodes[i],
                    node_j=nodes[j],
                    area=profile.area,
                    elastic_modulus=profile.elastic_modulus,
                    shear_modulus=profile.shear_modulus,
                    inertia_y=profile.inertia_y,
                    inertia_z=profile.inertia_z,
                    torsional_constant=profile.torsional_constant,
                )
            )

        source_node_map: dict[str, int] = {}
        for raw_index, source_id in enumerate(source_node_ids):
            source_node_map[str(source_id)] = int(point_to_merged[raw_index])

        source_element_map: dict[str, int] = {}
        seen_connectivity: dict[tuple[int, int], int] = {}
        for source_index, pair in enumerate(raw_connectivity):
            start = int(point_to_merged[int(pair[0])])
            end = int(point_to_merged[int(pair[1])])
            if start == end:
                continue
            key = (start, end) if start < end else (end, start)
            if key in seen_connectivity:
                continue
            merged_element_index = len(seen_connectivity)
            seen_connectivity[key] = merged_element_index
            source_element_map[str(source_element_ids[source_index])] = merged_element_index

        traceability = {
            "source_format": source_format,
            "source_file": str(source_file),
            "created_at_utc": _utc_now_iso(),
            "merge_tolerance": float(merge_tolerance),
            "raw_point_count": int(raw_points.shape[0]),
            "raw_element_count": int(raw_connectivity.shape[0]),
            "merged_node_count": int(merged_points.shape[0]),
            "merged_element_count": int(merged_connectivity.shape[0]),
            "source_node_to_merged_node": source_node_map,
            "source_element_to_merged_element": source_element_map,
        }

        return ParsedWireframeModel(
            node_coordinates=merged_points,
            connectivity=merged_connectivity,
            nodes=nodes,
            elements=elements,
            traceability=traceability,
        )

    def _find_first_attr(self, element: et.Element, candidates: Sequence[str]) -> str | None:
        for key in candidates:
            if key in element.attrib and str(element.attrib[key]).strip() != "":
                return str(element.attrib[key])
        return None

    def _find_first_float_attr(self, element: et.Element, candidates: Sequence[str]) -> float | None:
        value = self._find_first_attr(element, candidates)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError:
            return None


class FitnessFunction:
    """Evaluate GA individuals with solver-informed constraints and caching."""

    def __init__(
        self,
        problem: GenerativeDesignProblem,
        *,
        persistent_cache_path: str | Path | None = None,
    ) -> None:
        self.problem = problem
        self._cache: dict[tuple[int, ...], FitnessReport] = {}
        self._cache_lock = threading.Lock()
        self._persistent_cache = (
            PersistentGenomeCache(persistent_cache_path) if persistent_cache_path is not None else None
        )
        self._problem_signature = self._build_problem_signature()

        self.memory_cache_hits = 0
        self.persistent_cache_hits = 0
        self.cache_writes = 0

    @staticmethod
    def report_to_payload(report: FitnessReport) -> dict[str, float]:
        return {
            "total_weight": report.total_weight,
            "total_cost": report.total_cost,
            "total_co2": report.total_co2,
            "objective_score": report.objective_score,
            "displacement_penalty": report.displacement_penalty,
            "yielding_penalty": report.yielding_penalty,
            "constraint_violation_score": report.constraint_violation_score,
            "fitness_score": report.fitness_score,
            "max_displacement": report.max_displacement,
            "allowable_displacement": report.allowable_displacement,
            "max_utilization_ratio": report.max_utilization_ratio,
        }

    @staticmethod
    def payload_to_report(payload: Mapping[str, Any]) -> FitnessReport:
        return FitnessReport(
            total_weight=float(payload.get("total_weight", 0.0)),
            total_cost=float(payload.get("total_cost", 0.0)),
            total_co2=float(payload.get("total_co2", 0.0)),
            objective_score=float(payload.get("objective_score", 0.0)),
            displacement_penalty=float(payload.get("displacement_penalty", 0.0)),
            yielding_penalty=float(payload.get("yielding_penalty", 0.0)),
            constraint_violation_score=float(payload.get("constraint_violation_score", 0.0)),
            fitness_score=float(payload.get("fitness_score", 0.0)),
            max_displacement=float(payload.get("max_displacement", 0.0)),
            allowable_displacement=float(payload.get("allowable_displacement", 0.0)),
            max_utilization_ratio=float(payload.get("max_utilization_ratio", 0.0)),
        )

    def cache_stats(self) -> dict[str, int]:
        return {
            "memory_cache_hits": self.memory_cache_hits,
            "persistent_cache_hits": self.persistent_cache_hits,
            "cache_writes": self.cache_writes,
            "memory_cache_size": len(self._cache),
        }

    def evaluate(self, genes: NDArray[np.int64]) -> float:
        return self.evaluate_report(genes).fitness_score

    def evaluate_report(self, genes: NDArray[np.int64]) -> FitnessReport:
        if genes.shape != (self.problem.element_count,):
            raise ValueError("genes length must match number of elements.")

        gene_key = tuple(int(x) for x in genes.tolist())

        with self._cache_lock:
            cached = self._cache.get(gene_key)
        if cached is not None:
            self.memory_cache_hits += 1
            return cached

        persistent_key = self._cache_key_for_genes(gene_key)
        if self._persistent_cache is not None:
            persisted = self._persistent_cache.get(persistent_key)
            if persisted is not None:
                with self._cache_lock:
                    self._cache[gene_key] = persisted
                self.persistent_cache_hits += 1
                return persisted

        try:
            report = self._evaluate_uncached(gene_key)
        except Exception:
            report = self._failure_penalty_report()

        with self._cache_lock:
            self._cache[gene_key] = report

        if self._persistent_cache is not None:
            self._persistent_cache.set(persistent_key, report)
        self.cache_writes += 1

        return report

    def _build_problem_signature(self) -> str:
        hasher = sha256()
        hasher.update(self.problem.node_coordinates.astype(np.float64).tobytes())
        hasher.update(self.problem.connectivity.astype(np.int64).tobytes())

        for profile in self.problem.profiles:
            hasher.update(
                repr(
                    (
                        profile.name,
                        profile.area,
                        profile.inertia_y,
                        profile.inertia_z,
                        profile.torsional_constant,
                        profile.section_modulus_y,
                        profile.section_modulus_z,
                        profile.density,
                        profile.yield_stress,
                        profile.elastic_modulus,
                        profile.shear_modulus,
                        profile.cost_per_kg,
                        profile.co2_per_kg,
                    )
                ).encode("utf-8")
            )

        for node_idx in sorted(self.problem.supports):
            hasher.update(repr((node_idx, tuple(self.problem.supports[node_idx]))).encode("utf-8"))

        for node_idx in sorted(self.problem.nodal_loads):
            hasher.update(repr((node_idx, tuple(self.problem.nodal_loads[node_idx]))).encode("utf-8"))

        for key in sorted(self.problem.objective_weights):
            hasher.update(repr((key, self.problem.objective_weights[key])).encode("utf-8"))

        hasher.update(repr(self.problem.deflection_limit_ratio).encode("utf-8"))
        hasher.update(repr(self.problem.penalty_scale).encode("utf-8"))
        hasher.update(repr(self.problem.penalty_factor).encode("utf-8"))
        hasher.update(repr(self.problem.geometric_iterations).encode("utf-8"))
        return hasher.hexdigest()

    def _cache_key_for_genes(self, genes: tuple[int, ...]) -> str:
        hasher = sha256()
        hasher.update(self._problem_signature.encode("utf-8"))
        hasher.update(np.asarray(genes, dtype=np.int64).tobytes())
        return hasher.hexdigest()

    def _failure_penalty_report(self) -> FitnessReport:
        massive_penalty = self.problem.penalty_scale * 1.0e6
        return FitnessReport(
            total_weight=0.0,
            total_cost=0.0,
            total_co2=0.0,
            objective_score=0.0,
            displacement_penalty=massive_penalty,
            yielding_penalty=0.0,
            constraint_violation_score=massive_penalty,
            fitness_score=massive_penalty,
            max_displacement=float("inf"),
            allowable_displacement=0.0,
            max_utilization_ratio=float("inf"),
        )

    def _build_solver(self, genes: tuple[int, ...]) -> tuple[Enterprise3DSolver, list[SectionProfile3D]]:
        solver = Enterprise3DSolver(
            penalty_factor=self.problem.penalty_factor,
            use_geometric_stiffness=self.problem.geometric_iterations > 1,
        )

        nodes = [
            Node3D(float(coord[0]), float(coord[1]), float(coord[2]))
            for coord in self.problem.node_coordinates
        ]

        for node_index, restraints in self.problem.supports.items():
            nodes[int(node_index)].set_restraints(restraints)

        for node_index, loads in self.problem.nodal_loads.items():
            nodes[int(node_index)].set_loads(loads)

        selected_profiles: list[SectionProfile3D] = []
        for element_index, pair in enumerate(self.problem.connectivity):
            profile_index = int(genes[element_index])
            profile = self.problem.profiles[profile_index]
            selected_profiles.append(profile)

            i, j = int(pair[0]), int(pair[1])
            solver.add_element(
                FrameElement3D(
                    node_i=nodes[i],
                    node_j=nodes[j],
                    area=profile.area,
                    elastic_modulus=profile.elastic_modulus,
                    shear_modulus=profile.shear_modulus,
                    inertia_y=profile.inertia_y,
                    inertia_z=profile.inertia_z,
                    torsional_constant=profile.torsional_constant,
                )
            )

        return solver, selected_profiles

    def _compute_objective_terms(self, genes: tuple[int, ...]) -> tuple[float, float, float]:
        start = self.problem.node_coordinates[self.problem.connectivity[:, 0]]
        end = self.problem.node_coordinates[self.problem.connectivity[:, 1]]
        lengths = np.linalg.norm(end - start, axis=1)

        total_weight = 0.0
        total_cost = 0.0
        total_co2 = 0.0

        for idx, length in enumerate(lengths):
            profile = self.problem.profiles[int(genes[idx])]
            element_weight = float(length) * profile.area * profile.density
            total_weight += element_weight
            total_cost += element_weight * profile.cost_per_kg
            total_co2 += element_weight * profile.co2_per_kg

        return total_weight, total_cost, total_co2

    def _evaluate_uncached(self, genes: tuple[int, ...]) -> FitnessReport:
        solver, selected_profiles = self._build_solver(genes)
        solver.solve(geometric_iterations=self.problem.geometric_iterations)

        total_weight, total_cost, total_co2 = self._compute_objective_terms(genes)
        weights = self.problem.objective_weights
        objective_score = (
            weights.get("weight", 0.0) * total_weight
            + weights.get("cost", 0.0) * total_cost
            + weights.get("co2", 0.0) * total_co2
        )

        assert solver.global_displacements is not None
        nodal_displacements = solver.global_displacements.reshape((-1, 6))[:, :3]
        displacement_norm = np.linalg.norm(nodal_displacements, axis=1)

        free_mask = np.ones(len(displacement_norm), dtype=bool)
        for node_index, restraints in self.problem.supports.items():
            if all(bool(value) for value in restraints[:3]):
                free_mask[int(node_index)] = False

        max_displacement = float(np.max(displacement_norm[free_mask])) if np.any(free_mask) else 0.0
        allowable_displacement = self.problem.reference_length / self.problem.deflection_limit_ratio

        displacement_penalty = 0.0
        if allowable_displacement <= 0.0:
            displacement_penalty = self.problem.penalty_scale
        else:
            displacement_ratio = max_displacement / allowable_displacement
            if displacement_ratio > 1.0:
                displacement_penalty = self.problem.penalty_scale * (displacement_ratio - 1.0) ** 2

        yielding_penalty = 0.0
        max_utilization_ratio = 0.0

        for element_index, element_forces in enumerate(solver.recover_internal_forces()):
            profile = selected_profiles[element_index]
            f_local = element_forces.local_end_forces

            axial = max(abs(float(f_local[0])), abs(float(f_local[6])))
            shear = max(
                abs(float(f_local[1])),
                abs(float(f_local[2])),
                abs(float(f_local[7])),
                abs(float(f_local[8])),
            )
            moment_y = max(abs(float(f_local[4])), abs(float(f_local[10])))
            moment_z = max(abs(float(f_local[5])), abs(float(f_local[11])))

            axial_ratio = axial / (profile.yield_stress * profile.area)
            shear_ratio = shear / (0.6 * profile.yield_stress * profile.area)
            moment_y_ratio = moment_y / (profile.yield_stress * profile.section_modulus_y)
            moment_z_ratio = moment_z / (profile.yield_stress * profile.section_modulus_z)

            utilization = max(axial_ratio, shear_ratio, moment_y_ratio, moment_z_ratio)
            max_utilization_ratio = max(max_utilization_ratio, utilization)

            if utilization > 1.0:
                yielding_penalty += self.problem.penalty_scale * (utilization - 1.0) ** 2

        constraint_violation_score = displacement_penalty + yielding_penalty
        fitness_score = objective_score + constraint_violation_score

        return FitnessReport(
            total_weight=total_weight,
            total_cost=total_cost,
            total_co2=total_co2,
            objective_score=objective_score,
            displacement_penalty=displacement_penalty,
            yielding_penalty=yielding_penalty,
            constraint_violation_score=constraint_violation_score,
            fitness_score=fitness_score,
            max_displacement=max_displacement,
            allowable_displacement=allowable_displacement,
            max_utilization_ratio=max_utilization_ratio,
        )


class GeneticOptimizer:
    """Genetic algorithm with optional parallel fitness evaluation."""

    def __init__(
        self,
        *,
        population_size: int = 100,
        generations: int = 50,
        mutation_rate: float = 0.10,
        crossover_rate: float = 0.85,
        elitism: int = 2,
        tournament_size: int = 3,
        seed: int | None = None,
        parallel_workers: int = 1,
    ) -> None:
        if population_size <= 2:
            raise ValueError("population_size must be > 2.")
        if generations <= 0:
            raise ValueError("generations must be positive.")
        if not 0.0 <= mutation_rate <= 1.0:
            raise ValueError("mutation_rate must be in [0, 1].")
        if not 0.0 <= crossover_rate <= 1.0:
            raise ValueError("crossover_rate must be in [0, 1].")
        if elitism < 0 or elitism >= population_size:
            raise ValueError("elitism must be in [0, population_size).")
        if tournament_size < 2:
            raise ValueError("tournament_size must be >= 2.")
        if parallel_workers <= 0:
            raise ValueError("parallel_workers must be >= 1.")

        self.population_size = population_size
        self.generations = generations
        self.mutation_rate = mutation_rate
        self.crossover_rate = crossover_rate
        self.elitism = elitism
        self.tournament_size = tournament_size
        self.parallel_workers = parallel_workers
        self.rng = np.random.default_rng(seed)

    def optimize(
        self,
        problem: GenerativeDesignProblem,
        *,
        fitness_function: FitnessFunction | None = None,
        verbose: bool = False,
    ) -> GAResult:
        fitness = fitness_function or FitnessFunction(problem)

        gene_count = problem.element_count
        profile_count = len(problem.profiles)
        population = self._initialize_population(gene_count=gene_count, profile_count=profile_count)

        history_best: list[float] = []
        history_mean: list[float] = []
        best_fitness = float("inf")
        best_genes = population[0].copy()
        evaluations = 0
        start_time = time.perf_counter()

        executor: ThreadPoolExecutor | None = None
        if self.parallel_workers > 1:
            executor = ThreadPoolExecutor(max_workers=self.parallel_workers)

        try:
            for generation in range(self.generations):
                scores = self._score_population(population, fitness, executor=executor)
                evaluations += population.shape[0]

                order = np.argsort(scores)
                population = population[order]
                scores = scores[order]

                generation_best = float(scores[0])
                generation_mean = float(np.mean(scores))
                history_best.append(generation_best)
                history_mean.append(generation_mean)

                if generation_best < best_fitness:
                    best_fitness = generation_best
                    best_genes = population[0].copy()

                if verbose:
                    print(
                        f"Generation {generation + 1:03d}/{self.generations:03d} | "
                        f"best={generation_best:.6e} | mean={generation_mean:.6e}"
                    )

                next_population = [population[idx].copy() for idx in range(self.elitism)]

                while len(next_population) < self.population_size:
                    parent_a = self._tournament_select(population, scores)
                    parent_b = self._tournament_select(population, scores)

                    child_a, child_b = self._crossover(parent_a, parent_b)
                    self._mutate(child_a, profile_count=profile_count)
                    self._mutate(child_b, profile_count=profile_count)

                    next_population.append(child_a)
                    if len(next_population) < self.population_size:
                        next_population.append(child_b)

                population = np.asarray(next_population, dtype=np.int64)
        finally:
            if executor is not None:
                executor.shutdown(wait=True)

        runtime_seconds = time.perf_counter() - start_time
        return GAResult(
            best_genes=best_genes,
            best_fitness=best_fitness,
            history_best=history_best,
            history_mean=history_mean,
            runtime_seconds=runtime_seconds,
            evaluations=evaluations,
        )

    def _score_population(
        self,
        population: NDArray[np.int64],
        fitness: FitnessFunction,
        *,
        executor: ThreadPoolExecutor | None,
    ) -> NDArray[np.float64]:
        if executor is None:
            return np.asarray([fitness.evaluate(individual) for individual in population], dtype=np.float64)

        futures = [executor.submit(fitness.evaluate, individual.copy()) for individual in population]
        scores = [float(future.result()) for future in futures]
        return np.asarray(scores, dtype=np.float64)

    def _initialize_population(self, *, gene_count: int, profile_count: int) -> NDArray[np.int64]:
        return self.rng.integers(
            low=0,
            high=profile_count,
            size=(self.population_size, gene_count),
            dtype=np.int64,
        )

    def _tournament_select(
        self,
        population: NDArray[np.int64],
        scores: NDArray[np.float64],
    ) -> NDArray[np.int64]:
        contenders = self.rng.integers(0, population.shape[0], size=self.tournament_size, dtype=np.int64)
        local_best = int(contenders[np.argmin(scores[contenders])])
        return population[local_best].copy()

    def _crossover(
        self,
        parent_a: NDArray[np.int64],
        parent_b: NDArray[np.int64],
    ) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
        if parent_a.size <= 1 or self.rng.random() > self.crossover_rate:
            return parent_a.copy(), parent_b.copy()

        point = int(self.rng.integers(1, parent_a.size))
        child_a = np.concatenate((parent_a[:point], parent_b[point:])).astype(np.int64)
        child_b = np.concatenate((parent_b[:point], parent_a[point:])).astype(np.int64)
        return child_a, child_b

    def _mutate(self, individual: NDArray[np.int64], *, profile_count: int) -> None:
        mutation_mask = self.rng.random(individual.size) < self.mutation_rate
        mutation_count = int(np.count_nonzero(mutation_mask))
        if mutation_count == 0:
            return
        individual[mutation_mask] = self.rng.integers(0, profile_count, size=mutation_count, dtype=np.int64)


class DesignDiagnostics:
    """Sensitivity and reliability diagnostics for a selected GA design."""

    def __init__(
        self,
        problem: GenerativeDesignProblem,
        *,
        fitness_function: FitnessFunction | None = None,
    ) -> None:
        self.problem = problem
        self.fitness = fitness_function or FitnessFunction(problem)

    def sensitivity_by_element(
        self,
        genes: NDArray[np.int64],
        *,
        top_k: int | None = None,
    ) -> list[SensitivityEntry]:
        baseline = self.fitness.evaluate(genes)
        profile_count = len(self.problem.profiles)
        entries: list[SensitivityEntry] = []

        for element_index in range(self.problem.element_count):
            current_profile = int(genes[element_index])
            best_profile = current_profile
            best_delta = float("inf")

            for candidate_profile in range(profile_count):
                if candidate_profile == current_profile:
                    continue
                candidate_genes = genes.copy()
                candidate_genes[element_index] = candidate_profile
                candidate_fitness = self.fitness.evaluate(candidate_genes)
                delta = candidate_fitness - baseline

                if delta < best_delta:
                    best_delta = delta
                    best_profile = candidate_profile

            entries.append(
                SensitivityEntry(
                    element_index=element_index,
                    current_profile_index=current_profile,
                    suggested_profile_index=best_profile,
                    delta_fitness=best_delta,
                )
            )

        entries.sort(key=lambda item: item.delta_fitness)
        if top_k is not None and top_k > 0:
            return entries[:top_k]
        return entries

    def monte_carlo_reliability(
        self,
        genes: NDArray[np.int64],
        *,
        samples: int = 200,
        load_cov: float = 0.10,
        yield_cov: float = 0.05,
        material_cov: float = 0.03,
        seed: int | None = None,
    ) -> ReliabilityReport:
        if samples <= 0:
            raise ValueError("samples must be positive.")
        if load_cov < 0.0 or yield_cov < 0.0 or material_cov < 0.0:
            raise ValueError("cov values must be non-negative.")

        rng = np.random.default_rng(seed)
        failure_count = 0
        displacement_samples: list[float] = []
        utilization_samples: list[float] = []

        for _ in range(samples):
            perturbed_problem = self._build_perturbed_problem(
                rng,
                load_cov=load_cov,
                yield_cov=yield_cov,
                material_cov=material_cov,
            )
            sample_fitness = FitnessFunction(perturbed_problem)
            sample_report = sample_fitness.evaluate_report(genes)

            displacement_samples.append(sample_report.max_displacement)
            utilization_samples.append(sample_report.max_utilization_ratio)

            failed = (
                sample_report.max_displacement > sample_report.allowable_displacement
                or sample_report.max_utilization_ratio > 1.0
            )
            if failed:
                failure_count += 1

        failure_probability = failure_count / samples
        return ReliabilityReport(
            sample_count=samples,
            failure_count=failure_count,
            failure_probability=failure_probability,
            mean_max_displacement=float(np.mean(np.asarray(displacement_samples, dtype=np.float64))),
            mean_max_utilization_ratio=float(np.mean(np.asarray(utilization_samples, dtype=np.float64))),
        )

    def _build_perturbed_problem(
        self,
        rng: np.random.Generator,
        *,
        load_cov: float,
        yield_cov: float,
        material_cov: float,
    ) -> GenerativeDesignProblem:
        perturbed_loads: dict[int, Vector6Tuple] = {}
        for node_idx, load in self.problem.nodal_loads.items():
            load_array = np.asarray(load, dtype=np.float64)
            factors = np.clip(rng.normal(loc=1.0, scale=load_cov, size=6), 0.10, 3.0)
            perturbed_load = tuple(float(load_array[i] * factors[i]) for i in range(6))
            perturbed_loads[int(node_idx)] = perturbed_load  # type: ignore[assignment]

        perturbed_profiles: list[SectionProfile3D] = []
        for profile in self.problem.profiles:
            yield_scale = max(float(rng.normal(loc=1.0, scale=yield_cov)), 0.20)
            elastic_scale = max(float(rng.normal(loc=1.0, scale=material_cov)), 0.20)
            shear_scale = max(float(rng.normal(loc=1.0, scale=material_cov)), 0.20)

            perturbed_profiles.append(
                SectionProfile3D(
                    name=profile.name,
                    area=profile.area,
                    inertia_y=profile.inertia_y,
                    inertia_z=profile.inertia_z,
                    torsional_constant=profile.torsional_constant,
                    section_modulus_y=profile.section_modulus_y,
                    section_modulus_z=profile.section_modulus_z,
                    density=profile.density,
                    yield_stress=profile.yield_stress * yield_scale,
                    elastic_modulus=profile.elastic_modulus * elastic_scale,
                    shear_modulus=profile.shear_modulus * shear_scale,
                    cost_per_kg=profile.cost_per_kg,
                    co2_per_kg=profile.co2_per_kg,
                )
            )

        return GenerativeDesignProblem(
            node_coordinates=self.problem.node_coordinates,
            connectivity=self.problem.connectivity,
            profiles=tuple(perturbed_profiles),
            supports=self.problem.supports,
            nodal_loads=perturbed_loads,
            deflection_limit_ratio=self.problem.deflection_limit_ratio,
            penalty_scale=self.problem.penalty_scale,
            penalty_factor=self.problem.penalty_factor,
            geometric_iterations=self.problem.geometric_iterations,
            objective_weights=self.problem.objective_weights,
        )


class GenerativeDesignEngine:
    """Orchestrator linking parser, fitness, GA and diagnostics."""

    def __init__(
        self,
        *,
        parser: BIM_Parser | None = None,
        optimizer: GeneticOptimizer | None = None,
    ) -> None:
        self.parser = parser or BIM_Parser()
        self.optimizer = optimizer or GeneticOptimizer(
            population_size=100,
            generations=50,
            mutation_rate=0.10,
        )

    def parse_model(
        self,
        *,
        model_path: str | Path,
        input_format: str,
        target_layer: str = "Estructura_Principal",
        merge_tolerance: float = 0.001,
    ) -> ParsedWireframeModel:
        return self.parser.parse_model(
            model_path,
            input_format=input_format,
            target_layer=target_layer,
            merge_tolerance=merge_tolerance,
        )

    def build_problem_from_parsed(
        self,
        *,
        parsed: ParsedWireframeModel,
        profiles: Sequence[SectionProfile3D],
        supports: Mapping[int, Bool6Tuple],
        nodal_loads: Mapping[int, Vector6Tuple],
        deflection_limit_ratio: float = 360.0,
        penalty_scale: float = 1.0e12,
        penalty_factor: float = 1.0e15,
        geometric_iterations: int = 1,
        objective_weights: ObjectiveWeights | None = None,
    ) -> GenerativeDesignProblem:
        return GenerativeDesignProblem(
            node_coordinates=parsed.node_coordinates,
            connectivity=parsed.connectivity,
            profiles=tuple(profiles),
            supports=supports,
            nodal_loads=nodal_loads,
            deflection_limit_ratio=deflection_limit_ratio,
            penalty_scale=penalty_scale,
            penalty_factor=penalty_factor,
            geometric_iterations=geometric_iterations,
            objective_weights=objective_weights or {"weight": 1.0, "cost": 0.0, "co2": 0.0},
        )

    def optimize_problem(
        self,
        problem: GenerativeDesignProblem,
        *,
        fitness_function: FitnessFunction | None = None,
        persistent_cache_path: str | Path | None = None,
        verbose: bool = False,
    ) -> tuple[GAResult, FitnessReport, FitnessFunction]:
        fitness = fitness_function or FitnessFunction(problem, persistent_cache_path=persistent_cache_path)
        result = self.optimizer.optimize(problem, fitness_function=fitness, verbose=verbose)
        report = fitness.evaluate_report(result.best_genes)
        return result, report, fitness

    def optimize_from_model_file(
        self,
        *,
        model_path: str | Path,
        input_format: str,
        profiles: Sequence[SectionProfile3D],
        supports: Mapping[int, Bool6Tuple],
        nodal_loads: Mapping[int, Vector6Tuple],
        target_layer: str = "Estructura_Principal",
        merge_tolerance: float = 0.001,
        deflection_limit_ratio: float = 360.0,
        penalty_scale: float = 1.0e12,
        penalty_factor: float = 1.0e15,
        geometric_iterations: int = 1,
        objective_weights: ObjectiveWeights | None = None,
        persistent_cache_path: str | Path | None = None,
        verbose: bool = True,
    ) -> tuple[GAResult, GenerativeDesignProblem, FitnessReport, ParsedWireframeModel, FitnessFunction]:
        parsed = self.parse_model(
            model_path=model_path,
            input_format=input_format,
            target_layer=target_layer,
            merge_tolerance=merge_tolerance,
        )

        problem = self.build_problem_from_parsed(
            parsed=parsed,
            profiles=profiles,
            supports=supports,
            nodal_loads=nodal_loads,
            deflection_limit_ratio=deflection_limit_ratio,
            penalty_scale=penalty_scale,
            penalty_factor=penalty_factor,
            geometric_iterations=geometric_iterations,
            objective_weights=objective_weights,
        )

        result, report, fitness = self.optimize_problem(
            problem,
            persistent_cache_path=persistent_cache_path,
            verbose=verbose,
        )
        return result, problem, report, parsed, fitness

    def optimize_from_dxf(
        self,
        *,
        dxf_path: str | Path,
        profiles: Sequence[SectionProfile3D],
        supports: Mapping[int, Bool6Tuple],
        nodal_loads: Mapping[int, Vector6Tuple],
        target_layer: str = "Estructura_Principal",
        merge_tolerance: float = 0.001,
        deflection_limit_ratio: float = 360.0,
        penalty_scale: float = 1.0e12,
        penalty_factor: float = 1.0e15,
        geometric_iterations: int = 1,
        objective_weights: ObjectiveWeights | None = None,
        persistent_cache_path: str | Path | None = None,
        verbose: bool = True,
    ) -> tuple[GAResult, GenerativeDesignProblem, FitnessReport]:
        """Backward-compatible DXF entry point."""
        result, problem, report, _parsed, _fitness = self.optimize_from_model_file(
            model_path=dxf_path,
            input_format="dxf",
            profiles=profiles,
            supports=supports,
            nodal_loads=nodal_loads,
            target_layer=target_layer,
            merge_tolerance=merge_tolerance,
            deflection_limit_ratio=deflection_limit_ratio,
            penalty_scale=penalty_scale,
            penalty_factor=penalty_factor,
            geometric_iterations=geometric_iterations,
            objective_weights=objective_weights,
            persistent_cache_path=persistent_cache_path,
            verbose=verbose,
        )
        return result, problem, report


def load_profiles_from_json(file_path: str | Path) -> list[SectionProfile3D]:
    data = json.loads(Path(file_path).read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError("Profile file must be a non-empty JSON list.")

    profiles: list[SectionProfile3D] = []
    for row in data:
        if not isinstance(row, Mapping):
            raise ValueError("Each profile entry must be an object.")
        profiles.append(
            SectionProfile3D(
                name=str(row["name"]),
                area=float(row["area"]),
                inertia_y=float(row["inertia_y"]),
                inertia_z=float(row["inertia_z"]),
                torsional_constant=float(row["torsional_constant"]),
                section_modulus_y=float(row["section_modulus_y"]),
                section_modulus_z=float(row["section_modulus_z"]),
                density=float(row.get("density", 7850.0)),
                yield_stress=float(row.get("yield_stress", 355.0e6)),
                elastic_modulus=float(row.get("elastic_modulus", 210.0e9)),
                shear_modulus=float(row.get("shear_modulus", 80.0e9)),
                cost_per_kg=float(row.get("cost_per_kg", 0.0)),
                co2_per_kg=float(row.get("co2_per_kg", 0.0)),
            )
        )
    return profiles


def _load_mapping_json(path: str | Path) -> Mapping[str, Sequence[float | bool]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError(f"Expected JSON object at {path}")
    return data


def _convert_supports(raw: Mapping[str, Sequence[float | bool]]) -> dict[int, Bool6Tuple]:
    supports: dict[int, Bool6Tuple] = {}
    for key, values in raw.items():
        if len(values) != 6:
            raise ValueError("Each support definition must contain 6 booleans.")
        supports[int(key)] = tuple(bool(value) for value in values)  # type: ignore[assignment]
    return supports


def _convert_loads(raw: Mapping[str, Sequence[float | bool]]) -> dict[int, Vector6Tuple]:
    loads: dict[int, Vector6Tuple] = {}
    for key, values in raw.items():
        if len(values) != 6:
            raise ValueError("Each load definition must contain 6 numeric values.")
        loads[int(key)] = tuple(float(value) for value in values)  # type: ignore[assignment]
    return loads


def _fitness_report_to_dict(report: FitnessReport) -> dict[str, float]:
    return FitnessFunction.report_to_payload(report)


def _sensitivity_entries_to_payload(entries: Sequence[SensitivityEntry]) -> list[dict[str, Any]]:
    return [
        {
            "element_index": entry.element_index,
            "current_profile_index": entry.current_profile_index,
            "suggested_profile_index": entry.suggested_profile_index,
            "delta_fitness": entry.delta_fitness,
        }
        for entry in entries
    ]


def _reliability_to_payload(report: ReliabilityReport) -> dict[str, Any]:
    return {
        "sample_count": report.sample_count,
        "failure_count": report.failure_count,
        "failure_probability": report.failure_probability,
        "mean_max_displacement": report.mean_max_displacement,
        "mean_max_utilization_ratio": report.mean_max_utilization_ratio,
    }


def build_audit_report(
    *,
    input_format: str,
    model_path: str | Path,
    result: GAResult,
    problem: GenerativeDesignProblem,
    report: FitnessReport,
    parsed: ParsedWireframeModel | None,
    cache_stats: Mapping[str, int] | None = None,
    diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    audit: dict[str, Any] = {
        "generated_at_utc": _utc_now_iso(),
        "input_format": input_format,
        "model_path": str(model_path),
        "problem": {
            "node_count": int(problem.node_coordinates.shape[0]),
            "element_count": problem.element_count,
            "profile_count": len(problem.profiles),
            "objective_weights": dict(problem.objective_weights),
            "deflection_limit_ratio": problem.deflection_limit_ratio,
            "penalty_scale": problem.penalty_scale,
            "penalty_factor": problem.penalty_factor,
            "geometric_iterations": problem.geometric_iterations,
        },
        "optimization": {
            "best_fitness": result.best_fitness,
            "best_genes": result.best_genes.tolist(),
            "runtime_seconds": result.runtime_seconds,
            "evaluations": result.evaluations,
            "history_best": result.history_best,
            "history_mean": result.history_mean,
        },
        "fitness_report": _fitness_report_to_dict(report),
    }

    if parsed is not None and parsed.traceability is not None:
        audit["traceability"] = parsed.traceability
    if cache_stats is not None:
        audit["cache_stats"] = dict(cache_stats)
    if diagnostics is not None:
        audit["diagnostics"] = dict(diagnostics)
    return audit


def load_job_specs_from_json(file_path: str | Path) -> list[OptimizationJobSpec]:
    data = json.loads(Path(file_path).read_text(encoding="utf-8"))
    defaults: Mapping[str, Any] = {}

    if isinstance(data, Mapping):
        raw_jobs = data.get("jobs", [])
        defaults_value = data.get("defaults", {})
        if isinstance(defaults_value, Mapping):
            defaults = defaults_value
    elif isinstance(data, list):
        raw_jobs = data
    else:
        raise ValueError("Batch jobs file must be a JSON list or object with 'jobs'.")

    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise ValueError("Batch jobs file must include a non-empty 'jobs' list.")

    specs: list[OptimizationJobSpec] = []
    for index, row in enumerate(raw_jobs, start=1):
        if not isinstance(row, Mapping):
            raise ValueError("Each batch job entry must be a JSON object.")

        merged: dict[str, Any] = dict(defaults)
        merged.update(dict(row))

        job_id = str(merged.get("job_id", f"job-{index:03d}"))
        required_keys = ["model_path", "profiles", "supports", "loads"]
        missing = [key for key in required_keys if key not in merged]
        if missing:
            raise ValueError(f"Job '{job_id}' missing required keys: {', '.join(missing)}")

        objective_weights = merged.get("objective_weights", {"weight": 1.0, "cost": 0.0, "co2": 0.0})
        if not isinstance(objective_weights, Mapping):
            raise ValueError(f"Job '{job_id}' objective_weights must be an object.")

        specs.append(
            OptimizationJobSpec(
                job_id=job_id,
                model_path=str(merged["model_path"]),
                profiles_path=str(merged["profiles"]),
                supports_path=str(merged["supports"]),
                loads_path=str(merged["loads"]),
                input_format=str(merged.get("input_format", "dxf")),
                output_path=str(merged["output"]) if merged.get("output") is not None else None,
                layer=str(merged.get("layer", "Estructura_Principal")),
                merge_tolerance=float(merged.get("merge_tolerance", 0.001)),
                population=int(merged.get("population", 100)),
                generations=int(merged.get("generations", 50)),
                mutation_rate=float(merged.get("mutation_rate", 0.10)),
                parallel_workers=int(merged.get("parallel_workers", 1)),
                seed=int(merged["seed"]) if merged.get("seed") is not None else None,
                objective_weights={
                    "weight": float(objective_weights.get("weight", 1.0)),
                    "cost": float(objective_weights.get("cost", 0.0)),
                    "co2": float(objective_weights.get("co2", 0.0)),
                },
                cache_path=str(merged["cache_path"]) if merged.get("cache_path") is not None else None,
                traceability_output=(
                    str(merged["traceability_output"]) if merged.get("traceability_output") is not None else None
                ),
                audit_output=str(merged["audit_output"]) if merged.get("audit_output") is not None else None,
                reliability_samples=int(merged.get("reliability_samples", 0)),
                sensitivity_top_k=int(merged.get("sensitivity_top_k", 0)),
            )
        )

    return specs


class GenerativeBatchRunner:
    """Queue runner for multi-project optimization workloads."""

    def __init__(self, *, max_parallel_jobs: int = 1) -> None:
        if max_parallel_jobs <= 0:
            raise ValueError("max_parallel_jobs must be >= 1.")
        self.max_parallel_jobs = max_parallel_jobs

    def run_jobs(self, job_specs: Sequence[OptimizationJobSpec], *, quiet: bool = False) -> list[OptimizationJobResult]:
        if not job_specs:
            raise ValueError("job_specs must not be empty.")

        if self.max_parallel_jobs == 1:
            return [self._execute_job(job, quiet=quiet) for job in job_specs]

        ordered: list[OptimizationJobResult | None] = [None] * len(job_specs)
        with ThreadPoolExecutor(max_workers=self.max_parallel_jobs) as executor:
            future_to_index = {
                executor.submit(self._execute_job, job, quiet=quiet): index
                for index, job in enumerate(job_specs)
            }
            for future in as_completed(future_to_index):
                index = future_to_index[future]
                ordered[index] = future.result()

        return [result for result in ordered if result is not None]

    def run_jobs_from_json(self, file_path: str | Path, *, quiet: bool = False) -> list[OptimizationJobResult]:
        job_specs = load_job_specs_from_json(file_path)
        return self.run_jobs(job_specs, quiet=quiet)

    def _execute_job(self, job: OptimizationJobSpec, *, quiet: bool) -> OptimizationJobResult:
        start_time = time.perf_counter()
        try:
            profiles = load_profiles_from_json(job.profiles_path)
            supports = _convert_supports(_load_mapping_json(job.supports_path))
            loads = _convert_loads(_load_mapping_json(job.loads_path))

            optimizer = GeneticOptimizer(
                population_size=job.population,
                generations=job.generations,
                mutation_rate=job.mutation_rate,
                seed=job.seed,
                parallel_workers=job.parallel_workers,
            )

            engine = GenerativeDesignEngine(optimizer=optimizer)
            result, problem, report, parsed, fitness = engine.optimize_from_model_file(
                model_path=job.model_path,
                input_format=job.input_format,
                profiles=profiles,
                supports=supports,
                nodal_loads=loads,
                target_layer=job.layer,
                merge_tolerance=job.merge_tolerance,
                objective_weights=job.objective_weights,
                persistent_cache_path=job.cache_path,
                verbose=not quiet,
            )

            diagnostics_payload: dict[str, Any] = {}
            if job.sensitivity_top_k > 0 or job.reliability_samples > 0:
                diagnostics = DesignDiagnostics(problem, fitness_function=fitness)
                if job.sensitivity_top_k > 0:
                    sensitivity = diagnostics.sensitivity_by_element(
                        result.best_genes,
                        top_k=job.sensitivity_top_k,
                    )
                    diagnostics_payload["sensitivity"] = _sensitivity_entries_to_payload(sensitivity)
                if job.reliability_samples > 0:
                    reliability = diagnostics.monte_carlo_reliability(
                        result.best_genes,
                        samples=job.reliability_samples,
                        seed=job.seed,
                    )
                    diagnostics_payload["reliability"] = _reliability_to_payload(reliability)

            output_payload: dict[str, Any] = {
                "job_id": job.job_id,
                "input_format": job.input_format,
                "model_path": job.model_path,
                "elements": problem.element_count,
                "best_fitness": result.best_fitness,
                "best_genes": result.best_genes.tolist(),
                "runtime_seconds": result.runtime_seconds,
                "evaluations": result.evaluations,
                "fitness_report": _fitness_report_to_dict(report),
                "history_best": result.history_best,
                "history_mean": result.history_mean,
                "cache_stats": fitness.cache_stats(),
            }
            if parsed.traceability is not None:
                output_payload["traceability"] = parsed.traceability
            if diagnostics_payload:
                output_payload["diagnostics"] = diagnostics_payload

            if job.output_path is not None:
                _write_json_document(output_payload, job.output_path)

            if job.traceability_output is not None and parsed.traceability is not None:
                _write_json_document(parsed.traceability, job.traceability_output)

            if job.audit_output is not None:
                audit_payload = build_audit_report(
                    input_format=job.input_format,
                    model_path=job.model_path,
                    result=result,
                    problem=problem,
                    report=report,
                    parsed=parsed,
                    cache_stats=fitness.cache_stats(),
                    diagnostics=diagnostics_payload if diagnostics_payload else None,
                )
                _write_json_document(audit_payload, job.audit_output)

            runtime_seconds = time.perf_counter() - start_time
            return OptimizationJobResult(
                job_id=job.job_id,
                success=True,
                runtime_seconds=runtime_seconds,
                best_fitness=result.best_fitness,
                output_path=job.output_path,
                error=None,
            )

        except Exception as exc:
            runtime_seconds = time.perf_counter() - start_time
            return OptimizationJobResult(
                job_id=job.job_id,
                success=False,
                runtime_seconds=runtime_seconds,
                best_fitness=None,
                output_path=job.output_path,
                error=str(exc),
            )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run enterprise GA-based structural optimization from DXF/IFC/SAP XML models."
    )

    parser.add_argument("--batch-jobs", default=None, help="Path to batch jobs JSON for queue execution.")
    parser.add_argument("--max-parallel-jobs", type=int, default=1, help="Max concurrent jobs in batch mode.")

    parser.add_argument("--dxf", default=None, help="Legacy alias for --model-path in DXF mode.")
    parser.add_argument("--model-path", default=None, help="Path to model file (DXF/IFC/SAP XML).")
    parser.add_argument(
        "--input-format",
        default="dxf",
        choices=sorted(_SUPPORTED_INPUT_FORMATS),
        help="Input model format for --model-path.",
    )

    parser.add_argument("--profiles", required=False, help="Path to JSON profile database.")
    parser.add_argument(
        "--supports",
        required=False,
        help="Path to JSON support map: {node_index: [Ux,Uy,Uz,Rx,Ry,Rz] bools}.",
    )
    parser.add_argument(
        "--loads",
        required=False,
        help="Path to JSON nodal loads: {node_index: [Fx,Fy,Fz,Mx,My,Mz]}.",
    )

    parser.add_argument("--layer", default="Estructura_Principal", help="DXF layer name.")
    parser.add_argument("--merge-tolerance", type=float, default=0.001, help="Node merge tolerance in meters.")
    parser.add_argument("--mutation-rate", type=float, default=0.10, help="GA mutation probability.")
    parser.add_argument("--population", type=int, default=100, help="GA population size.")
    parser.add_argument("--generations", type=int, default=50, help="GA generation count.")
    parser.add_argument("--parallel-workers", type=int, default=1, help="Parallel fitness workers per project.")
    parser.add_argument("--seed", type=int, default=None, help="Random seed for reproducibility.")

    parser.add_argument("--objective-weight", type=float, default=1.0, help="Weight objective coefficient.")
    parser.add_argument("--objective-cost", type=float, default=0.0, help="Cost objective coefficient.")
    parser.add_argument("--objective-co2", type=float, default=0.0, help="CO2 objective coefficient.")

    parser.add_argument("--cache-path", default=None, help="Optional SQLite cache file for persistent fitness cache.")
    parser.add_argument("--traceability-output", default=None, help="Optional JSON traceability output path.")
    parser.add_argument("--audit-output", default=None, help="Optional JSON audit report output path.")
    parser.add_argument("--sensitivity-top-k", type=int, default=0, help="Top-k sensitivity entries to report.")
    parser.add_argument("--reliability-samples", type=int, default=0, help="Monte Carlo reliability sample count.")

    parser.add_argument("--output", default=None, help="Optional output JSON report path.")
    parser.add_argument("--quiet", action="store_true", help="Suppress per-generation logs.")
    return parser


def run_cli(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.batch_jobs:
        runner = GenerativeBatchRunner(max_parallel_jobs=args.max_parallel_jobs)
        results = runner.run_jobs_from_json(args.batch_jobs, quiet=args.quiet)

        failed = [result for result in results if not result.success]
        payload = {
            "generated_at_utc": _utc_now_iso(),
            "batch_jobs_file": args.batch_jobs,
            "total_jobs": len(results),
            "successful_jobs": len(results) - len(failed),
            "failed_jobs": len(failed),
            "jobs": [
                {
                    "job_id": result.job_id,
                    "success": result.success,
                    "runtime_seconds": result.runtime_seconds,
                    "best_fitness": result.best_fitness,
                    "output_path": result.output_path,
                    "error": result.error,
                }
                for result in results
            ],
        }

        print(
            "Batch optimization summary: "
            f"total={payload['total_jobs']}, "
            f"successful={payload['successful_jobs']}, "
            f"failed={payload['failed_jobs']}"
        )

        if args.output:
            _write_json_document(payload, args.output)

        return 1 if failed else 0

    model_path = args.model_path or args.dxf
    if model_path is None:
        parser.error("Provide --model-path (or legacy --dxf) for single-project mode.")
    if args.profiles is None:
        parser.error("Provide --profiles for single-project mode.")
    if args.supports is None:
        parser.error("Provide --supports for single-project mode.")
    if args.loads is None:
        parser.error("Provide --loads for single-project mode.")

    profiles = load_profiles_from_json(args.profiles)
    supports = _convert_supports(_load_mapping_json(args.supports))
    loads = _convert_loads(_load_mapping_json(args.loads))

    objective_weights = {
        "weight": float(args.objective_weight),
        "cost": float(args.objective_cost),
        "co2": float(args.objective_co2),
    }

    optimizer = GeneticOptimizer(
        population_size=args.population,
        generations=args.generations,
        mutation_rate=args.mutation_rate,
        seed=args.seed,
        parallel_workers=args.parallel_workers,
    )

    engine = GenerativeDesignEngine(optimizer=optimizer)
    result, problem, report, parsed, fitness = engine.optimize_from_model_file(
        model_path=model_path,
        input_format=args.input_format,
        profiles=profiles,
        supports=supports,
        nodal_loads=loads,
        target_layer=args.layer,
        merge_tolerance=args.merge_tolerance,
        objective_weights=objective_weights,
        persistent_cache_path=args.cache_path,
        verbose=not args.quiet,
    )

    diagnostics_payload: dict[str, Any] = {}
    if args.sensitivity_top_k > 0 or args.reliability_samples > 0:
        diagnostics = DesignDiagnostics(problem, fitness_function=fitness)
        if args.sensitivity_top_k > 0:
            sensitivity = diagnostics.sensitivity_by_element(result.best_genes, top_k=args.sensitivity_top_k)
            diagnostics_payload["sensitivity"] = _sensitivity_entries_to_payload(sensitivity)
        if args.reliability_samples > 0:
            reliability = diagnostics.monte_carlo_reliability(
                result.best_genes,
                samples=args.reliability_samples,
                seed=args.seed,
            )
            diagnostics_payload["reliability"] = _reliability_to_payload(reliability)

    output_payload: dict[str, Any] = {
        "input_format": args.input_format,
        "model_path": str(model_path),
        "elements": problem.element_count,
        "best_fitness": result.best_fitness,
        "best_genes": result.best_genes.tolist(),
        "runtime_seconds": result.runtime_seconds,
        "evaluations": result.evaluations,
        "objective_weights": dict(problem.objective_weights),
        "fitness_report": _fitness_report_to_dict(report),
        "history_best": result.history_best,
        "history_mean": result.history_mean,
        "cache_stats": fitness.cache_stats(),
    }

    if parsed.traceability is not None:
        output_payload["traceability"] = parsed.traceability
    if diagnostics_payload:
        output_payload["diagnostics"] = diagnostics_payload

    print(
        "Optimization summary: "
        f"best_fitness={result.best_fitness:.6e}, "
        f"objective={report.objective_score:.6e}, "
        f"penalty={report.constraint_violation_score:.6e}, "
        f"elements={problem.element_count}, "
        f"runtime={result.runtime_seconds:.2f}s"
    )

    if args.traceability_output and parsed.traceability is not None:
        _write_json_document(parsed.traceability, args.traceability_output)

    if args.audit_output:
        audit_payload = build_audit_report(
            input_format=args.input_format,
            model_path=model_path,
            result=result,
            problem=problem,
            report=report,
            parsed=parsed,
            cache_stats=fitness.cache_stats(),
            diagnostics=diagnostics_payload if diagnostics_payload else None,
        )
        _write_json_document(audit_payload, args.audit_output)

    if args.output:
        _write_json_document(output_payload, args.output)

    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())

