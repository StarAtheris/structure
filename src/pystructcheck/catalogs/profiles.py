"""Local steel profile catalog loaders (JSON and CSV)."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

from ..models import Section
from ..units import ureg

_DEFAULT_PACKAGE_FILES: tuple[str, ...] = (
    "data/aisc_profiles.csv",
    "data/colombia_profiles.csv",
)


@dataclass(frozen=True, slots=True)
class LocalProfileCatalog:
    """Container for extensible local profile catalogs.

    The catalog is intentionally metadata-driven so local Colombian profile
    families (PHR, IPE, and custom sections) can be added without code changes.
    """

    sections: dict[str, Section]

    @classmethod
    def merge(cls, *catalogs: LocalProfileCatalog) -> LocalProfileCatalog:
        """Merge multiple catalogs into a single registry.

        Raises:
            ValueError: If a designation appears in more than one source.
        """
        merged: dict[str, Section] = {}
        for catalog in catalogs:
            for key, section in catalog.sections.items():
                if key in merged:
                    existing = merged[key]
                    if (
                        existing.profile_family == section.profile_family
                        and existing.area == section.area
                        and existing.depth == section.depth
                    ):
                        continue
                    raise ValueError(f"Duplicated profile designation '{key}' across merged catalogs.")
                merged[key] = section
        return cls(sections=merged)

    @classmethod
    def from_csv(cls, file_path: str | Path) -> LocalProfileCatalog:
        """Load a catalog from CSV.

        Expected columns:
            - ``designation`` (required)
            - ``profile_family`` (required)
            - ``area_mm2`` (optional)
            - ``depth_mm`` (optional)
            - any additional metadata columns

        Args:
            file_path: Path to CSV file.

        Returns:
            Loaded catalog instance.
        """
        path = Path(file_path)
        with path.open("r", encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        return cls(sections=_build_sections(rows))

    @classmethod
    def from_json(cls, file_path: str | Path) -> LocalProfileCatalog:
        """Load a catalog from JSON array."""
        path = Path(file_path)
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)

        if not isinstance(data, list):
            raise ValueError("JSON catalog must be a list of profile objects.")

        rows: list[dict[str, Any]] = []
        for entry in data:
            if not isinstance(entry, dict):
                raise ValueError("Each JSON profile entry must be an object.")
            rows.append({str(key): value for key, value in entry.items()})

        return cls(sections=_build_sections(rows))

    @classmethod
    def from_path(cls, file_path: str | Path) -> LocalProfileCatalog:
        """Load catalog choosing parser by file extension or directory content."""
        path = Path(file_path)
        if path.is_dir():
            catalogs: list[LocalProfileCatalog] = []
            for item in sorted(path.iterdir()):
                if item.suffix.lower() in {".csv", ".json"}:
                    catalogs.append(cls.from_path(item))

            if not catalogs:
                raise ValueError("No .csv or .json catalog files found in directory.")
            return cls.merge(*catalogs)

        suffix = path.suffix.lower()
        if suffix == ".csv":
            return cls.from_csv(path)
        if suffix == ".json":
            return cls.from_json(path)
        raise ValueError("Unsupported catalog format. Use .csv or .json")

    @classmethod
    def from_package_csv(cls, relative_resource_path: str) -> LocalProfileCatalog:
        """Load catalog from a package data CSV resource."""
        resource_path = files("pystructcheck").joinpath(relative_resource_path)
        with as_file(resource_path) as resolved_path:
            return cls.from_csv(resolved_path)

    @classmethod
    def default(cls) -> LocalProfileCatalog:
        """Load package-provided baseline catalogs (AISC + local Colombia)."""
        return cls.merge(*(cls.from_package_csv(path) for path in _DEFAULT_PACKAGE_FILES))

    def get(self, designation: str) -> Section:
        """Return section by designation.

        Args:
            designation: Profile designation key.

        Returns:
            The corresponding ``Section``.

        Raises:
            KeyError: If designation is not in the catalog.
        """
        normalized = designation.strip().upper()
        if normalized not in self.sections:
            available = ", ".join(sorted(self.sections.keys()))
            raise KeyError(f"Profile '{designation}' not found. Available: {available}")
        return self.sections[normalized]

    def all_sections(self) -> list[Section]:
        """Return sections sorted by designation."""
        return [self.sections[key] for key in sorted(self.sections.keys())]


def _parse_optional_float(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if text == "":
        return None
    return float(text)


def _build_sections(rows: list[dict[str, Any]]) -> dict[str, Section]:
    sections: dict[str, Section] = {}
    reserved = {"designation", "profile_family", "area_mm2", "depth_mm"}

    for row in rows:
        designation = str(row.get("designation", "")).strip()
        profile_family = str(row.get("profile_family", "")).strip()
        if not designation or not profile_family:
            raise ValueError("Each profile must define 'designation' and 'profile_family'.")

        area_value = _parse_optional_float(row.get("area_mm2"))
        depth_value = _parse_optional_float(row.get("depth_mm"))

        metadata = {
            key: value
            for key, value in row.items()
            if key not in reserved and value not in (None, "")
        }

        section = Section(
            designation=designation,
            profile_family=profile_family,
            area=(area_value * ureg.mm**2) if area_value is not None else None,
            depth=(depth_value * ureg.mm) if depth_value is not None else None,
            metadata=metadata,
        )
        sections[designation.upper()] = section

    return sections
