"""Benchmark harness for 10k member batch execution targets.

This script generates deterministic member-check payloads and evaluates batch
runtime with the current chunking and controlled concurrency implementation.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Any

from pystructcheck.member_batch import run_member_batch


def _tension_case(case_id: str) -> dict[str, Any]:
    return {
        "id": case_id,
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


def _compression_case(case_id: str) -> dict[str, Any]:
    return {
        "id": case_id,
        "check": "compression",
        "material": "A992",
        "member": {
            "area": 7000,
            "k_length": 3000,
            "radius_of_gyration": 70,
        },
        "demand": {
            "axial_demand": 900,
        },
    }


def _flexure_shear_case(case_id: str) -> dict[str, Any]:
    return {
        "id": case_id,
        "check": "flexure_shear",
        "material": "A992",
        "member": {
            "section_family": "W",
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
    }


def _combined_case(case_id: str) -> dict[str, Any]:
    return {
        "id": case_id,
        "check": "combined_axial_flexure",
        "material": "A992",
        "member": {
            "area": 7000,
            "k_length": 3000,
            "radius_of_gyration": 70,
            "section_family": "W",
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
            "axial_demand": 700,
            "moment_demand": 120,
        },
    }


def build_payload(total_cases: int) -> dict[str, Any]:
    factories = (_tension_case, _compression_case, _flexure_shear_case, _combined_case)
    cases: list[dict[str, Any]] = []
    for index in range(total_cases):
        case_id = f"B-{index + 1:05d}"
        factory = factories[index % len(factories)]
        cases.append(factory(case_id))
    return {"cases": cases}


def run_benchmark(
    *,
    total_cases: int,
    repeats: int,
    chunk_size: int,
    max_workers: int,
    unit_system: str,
) -> dict[str, Any]:
    payload = build_payload(total_cases)
    measurements: list[dict[str, Any]] = []

    for attempt in range(1, repeats + 1):
        started = perf_counter()
        report = run_member_batch(
            payload,
            unit_system=unit_system,
            include_alternate=False,
            chunk_size=chunk_size,
            max_workers=max_workers,
            run_id=f"BENCH-10K-{attempt:02d}",
        )
        elapsed_ms = (perf_counter() - started) * 1000.0
        execution = dict(report.get("execution", {}))
        throughput = float(execution.get("throughput_cases_per_sec", 0.0))
        measurements.append(
            {
                "attempt": attempt,
                "elapsed_ms": round(elapsed_ms, 3),
                "throughput_cases_per_sec": round(throughput, 3),
                "failed_cases": int(report.get("failed_cases", 0)),
                "not_passing_cases": int(report.get("not_passing_cases", 0)),
                "run_id": execution.get("run_id"),
            }
        )

    elapsed_values = [item["elapsed_ms"] for item in measurements]
    throughput_values = [item["throughput_cases_per_sec"] for item in measurements]
    target_ms = 120000.0

    return {
        "total_cases": total_cases,
        "repeats": repeats,
        "unit_system": unit_system,
        "chunk_size": chunk_size,
        "max_workers": max_workers,
        "target_runtime_ms": target_ms,
        "summary": {
            "avg_elapsed_ms": round(mean(elapsed_values), 3),
            "min_elapsed_ms": round(min(elapsed_values), 3),
            "max_elapsed_ms": round(max(elapsed_values), 3),
            "avg_throughput_cases_per_sec": round(mean(throughput_values), 3),
            "target_met": bool(min(elapsed_values) <= target_ms),
        },
        "measurements": measurements,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Benchmark member_batch runtime target for 10k cases.")
    parser.add_argument("--cases", type=int, default=10000, help="Total synthetic cases to generate.")
    parser.add_argument("--repeats", type=int, default=3, help="Number of benchmark repetitions.")
    parser.add_argument("--chunk-size", type=int, default=500, help="Batch chunk size.")
    parser.add_argument("--max-workers", type=int, default=4, help="Maximum worker threads.")
    parser.add_argument("--unit-system", default="si", choices=["si", "us"], help="Unit system for generated payload.")
    parser.add_argument("--output", default=None, help="Optional JSON output path.")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    result = run_benchmark(
        total_cases=args.cases,
        repeats=args.repeats,
        chunk_size=args.chunk_size,
        max_workers=args.max_workers,
        unit_system=args.unit_system,
    )

    print(json.dumps(result, indent=2))

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
