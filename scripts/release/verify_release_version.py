from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_PATH = PROJECT_ROOT / "pyproject.toml"
CHANGELOG_PATH = PROJECT_ROOT / "CHANGELOG.md"


def _read_project_version() -> str:
    payload = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    project = payload.get("project", {})
    version = str(project.get("version", "")).strip()
    if not version:
        raise ValueError("project.version is missing in pyproject.toml")
    if not SEMVER_PATTERN.match(version):
        raise ValueError(f"project.version '{version}' is not valid SemVer")
    return version


def _normalize_tag(raw_tag: str) -> str:
    tag = raw_tag.strip()
    if tag.startswith("refs/tags/"):
        tag = tag[len("refs/tags/") :]
    return tag


def _changelog_contains(version: str) -> bool:
    if not CHANGELOG_PATH.exists():
        return False
    content = CHANGELOG_PATH.read_text(encoding="utf-8")
    return f"## [{version}]" in content


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate release version consistency between pyproject, tag and changelog."
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="Tag to validate (examples: v1.2.3, refs/tags/v1.2.3).",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    version = _read_project_version()

    if not _changelog_contains(version):
        print(f"ERROR: CHANGELOG.md does not contain entry for version {version}")
        return 2

    if args.tag is None:
        print(f"OK: project.version={version}")
        return 0

    tag = _normalize_tag(args.tag)
    if not tag.startswith("v"):
        print(f"ERROR: tag '{tag}' must start with 'v'")
        return 2

    tag_version = tag[1:]
    if tag_version != version:
        print(
            "ERROR: tag/version mismatch: "
            f"tag={tag} -> {tag_version}, project.version={version}"
        )
        return 2

    print(f"OK: release metadata is consistent (tag={tag}, version={version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
