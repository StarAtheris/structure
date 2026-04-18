"""Dedicated CLI for member checks with JSON batch execution."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .catalogs import LocalProfileCatalog
from .member_batch import MemberBatchInputError, load_member_batch_runtime_profile, run_member_batch
from .units import UnitSystem


def build_parser() -> argparse.ArgumentParser:
    """Build parser for member batch workflows."""
    parser = argparse.ArgumentParser(
        description=(
            "Run member verification batches (tension/compression/flexure_shear) from JSON input."
        )
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Path to JSON file with batch cases.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional output path to store full JSON results.",
    )
    parser.add_argument(
        "--profile-source",
        default=None,
        help=(
            "Optional profile catalog path (.csv/.json or directory). "
            "Used to autofill member fields from profile designation when available."
        ),
    )
    parser.add_argument(
        "--unit-system",
        choices=(UnitSystem.SI.value, UnitSystem.US.value),
        default=UnitSystem.SI.value,
        help="Default unit system for numeric inputs (si or us).",
    )
    parser.add_argument(
        "--single-system-report",
        action="store_true",
        help="If provided, do not include alternate-system conversions in outputs.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress per-case lines and print only summary.",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=None,
        help="Optional batch chunk size for large payload processing.",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=1,
        help="Maximum worker threads used per chunk (>=1).",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Optional run identifier used for traceability and structured logs.",
    )
    parser.add_argument(
        "--use-runtime-profile",
        action="store_true",
        help="Apply recommended chunk_size/max_workers from benchmark runtime profile.",
    )
    parser.add_argument(
        "--runtime-profile-source",
        default=None,
        help="Optional path to runtime profile JSON file. Defaults to packaged profile.",
    )
    return parser


def _load_json(path: str | Path) -> dict[str, Any]:
    input_path = Path(path)
    return json.loads(input_path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    """Execute member batch checks from JSON payload."""
    args = build_parser().parse_args(argv)

    try:
        payload = _load_json(args.input)
        profile_catalog = LocalProfileCatalog.from_path(args.profile_source) if args.profile_source else None
        resolved_chunk_size = args.chunk_size
        resolved_max_workers = args.max_workers
        if args.use_runtime_profile:
            runtime_profile = load_member_batch_runtime_profile(args.runtime_profile_source)
            if resolved_chunk_size is None:
                resolved_chunk_size = runtime_profile.chunk_size
            if args.max_workers == 1:
                resolved_max_workers = runtime_profile.max_workers

        report = run_member_batch(
            payload,
            unit_system=args.unit_system,
            include_alternate=not args.single_system_report,
            profile_catalog=profile_catalog,
            chunk_size=resolved_chunk_size,
            max_workers=resolved_max_workers,
            run_id=args.run_id,
        )
    except FileNotFoundError:
        print(f"Input file not found: {args.input}")
        return 2
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON payload: {exc}")
        return 2
    except MemberBatchInputError as exc:
        print(f"Invalid batch input: {exc}")
        return 2

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        "Batch summary: "
        f"total={report['total_cases']}, "
        f"executed={report['executed_cases']}, "
        f"failed={report['failed_cases']}, "
        f"passing={report['passing_cases']}, "
        f"not_passing={report['not_passing_cases']}"
    )

    if not args.quiet:
        for case in report["cases"]:
            if case["success"]:
                status = "PASS" if case["passes"] else "NOT-PASS"
                print(
                    f"[{status}] {case['id']} ({case['check']}), "
                    f"DCR={case['demand_capacity_ratio']:.4f}, "
                    f"governing={case['limit_state_reached']}"
                )
            else:
                print(f"[ERROR] {case['id']} ({case['check']}): {case['error']}")

    return 1 if report["failed_cases"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
