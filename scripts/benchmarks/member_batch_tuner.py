"""Benchmark-driven tuner for member batch execution controls.

Evaluates a matrix of chunk_size and max_workers values, then exports:
- a comparison report with candidate runtimes,
- a runtime profile JSON with recommended controls for production paths.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.benchmarks.member_batch_10k import run_benchmark


def _parse_int_csv(raw: str, *, name: str) -> list[int]:
    values: list[int] = []
    for token in raw.split(","):
        normalized = token.strip()
        if not normalized:
            continue
        try:
            value = int(normalized)
        except ValueError as exc:
            raise ValueError(f"{name} contains non-integer value: '{normalized}'") from exc
        if value < 1:
            raise ValueError(f"{name} values must be >= 1.")
        values.append(value)

    if not values:
        raise ValueError(f"{name} must contain at least one integer.")
    return values


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _candidate_key(item: dict[str, Any]) -> tuple[bool, float, float, int, int]:
    # Prefer candidates that meet target; then lower elapsed and higher throughput.
    return (
        not bool(item["target_met"]),
        float(item["avg_elapsed_ms"]),
        -float(item["avg_throughput_cases_per_sec"]),
        int(item["chunk_size"]),
        int(item["max_workers"]),
    )


def run_tuning(
    *,
    total_cases: int,
    repeats: int,
    chunk_sizes: list[int],
    max_workers_options: list[int],
    unit_system: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    candidates: list[dict[str, Any]] = []

    for chunk_size in chunk_sizes:
        for max_workers in max_workers_options:
            benchmark = run_benchmark(
                total_cases=total_cases,
                repeats=repeats,
                chunk_size=chunk_size,
                max_workers=max_workers,
                unit_system=unit_system,
            )
            summary = benchmark["summary"]
            candidates.append(
                {
                    "chunk_size": chunk_size,
                    "max_workers": max_workers,
                    "avg_elapsed_ms": float(summary["avg_elapsed_ms"]),
                    "avg_throughput_cases_per_sec": float(summary["avg_throughput_cases_per_sec"]),
                    "target_met": bool(summary["target_met"]),
                }
            )

    ordered_candidates = sorted(candidates, key=_candidate_key)
    best = ordered_candidates[0]

    tuning_report = {
        "generated_at_utc": _now_utc_iso(),
        "basis": {
            "cases": total_cases,
            "repeats": repeats,
            "unit_system": unit_system,
            "target_runtime_ms": 120000.0,
        },
        "candidate_count": len(ordered_candidates),
        "recommended": {
            "chunk_size": int(best["chunk_size"]),
            "max_workers": int(best["max_workers"]),
        },
        "best_candidate": best,
        "candidates": ordered_candidates,
    }

    runtime_profile = {
        "profile_version": "2026-04-v1",
        "generated_at_utc": tuning_report["generated_at_utc"],
        "basis": tuning_report["basis"],
        "recommended": tuning_report["recommended"],
        "best_candidate": tuning_report["best_candidate"],
        "report_artifact": "scripts/benchmarks/results/member_batch_tuning_matrix.json",
    }

    return tuning_report, runtime_profile


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Tune member batch chunk_size/max_workers from benchmark matrix.")
    parser.add_argument("--cases", type=int, default=10000, help="Total synthetic cases per candidate.")
    parser.add_argument("--repeats", type=int, default=1, help="Benchmark repetitions per candidate.")
    parser.add_argument(
        "--chunk-sizes",
        default="250,500,1000",
        help="Comma-separated chunk sizes to test.",
    )
    parser.add_argument(
        "--max-workers-options",
        default="1,2,4",
        help="Comma-separated max_workers values to test.",
    )
    parser.add_argument("--unit-system", default="si", choices=["si", "us"], help="Unit system for synthetic payload.")
    parser.add_argument(
        "--output",
        default="scripts/benchmarks/results/member_batch_tuning_matrix.json",
        help="Path to tuning matrix JSON output.",
    )
    parser.add_argument(
        "--profile-output",
        default="src/pystructcheck/data/member_batch_runtime_profile.json",
        help="Path to runtime profile JSON output.",
    )
    return parser


def _write_json(path: str | Path, payload: dict[str, Any]) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> int:
    args = build_parser().parse_args()
    chunk_sizes = _parse_int_csv(args.chunk_sizes, name="chunk-sizes")
    max_workers_options = _parse_int_csv(args.max_workers_options, name="max-workers-options")

    tuning_report, runtime_profile = run_tuning(
        total_cases=args.cases,
        repeats=args.repeats,
        chunk_sizes=chunk_sizes,
        max_workers_options=max_workers_options,
        unit_system=args.unit_system,
    )

    _write_json(args.output, tuning_report)
    _write_json(args.profile_output, runtime_profile)

    print(json.dumps({
        "recommended": runtime_profile["recommended"],
        "output": args.output,
        "profile_output": args.profile_output,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
