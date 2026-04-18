"""Unit tests for profile catalog loaders."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from pystructcheck.catalogs import LocalProfileCatalog


class LocalProfileCatalogTest(unittest.TestCase):
    """Validate CSV/JSON loading and section retrieval."""

    def test_from_csv_and_get(self) -> None:
        """CSV rows should load into Section models with units."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            csv_path = Path(tmp_dir) / "profiles.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["designation", "profile_family", "area_mm2", "depth_mm", "source"],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "designation": "PHR200x75",
                        "profile_family": "PHR",
                        "area_mm2": "2650",
                        "depth_mm": "200",
                        "source": "Local",
                    }
                )

            catalog = LocalProfileCatalog.from_csv(csv_path)
            section = catalog.get("phr200x75")

            self.assertEqual(section.profile_family, "PHR")
            self.assertEqual(round(section.area.to("mm^2").magnitude, 3), 2650.0)
            self.assertEqual(round(section.depth.to("mm").magnitude, 3), 200.0)
            self.assertEqual(section.metadata["source"], "Local")

    def test_from_json(self) -> None:
        """JSON array should parse into internal section dictionary."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            json_path = Path(tmp_dir) / "profiles.json"
            payload = [
                {
                    "designation": "IPE300",
                    "profile_family": "IPE",
                    "area_mm2": 5380,
                    "depth_mm": 300,
                    "country": "CO",
                }
            ]
            json_path.write_text(json.dumps(payload), encoding="utf-8")

            catalog = LocalProfileCatalog.from_json(json_path)
            section = catalog.get("IPE300")

            self.assertEqual(section.profile_family, "IPE")
            self.assertEqual(round(section.area.to("mm^2").magnitude, 3), 5380.0)
            self.assertEqual(section.metadata["country"], "CO")

    def test_default_catalog_contains_baseline_entries(self) -> None:
        """Packaged baseline catalog should include AISC and local samples."""
        catalog = LocalProfileCatalog.default()
        designations = [item.designation for item in catalog.all_sections()]

        self.assertIn("W12x26", designations)
        self.assertIn("L4x4x3/8", designations)
        self.assertIn("C9x13.4", designations)
        self.assertIn("PHR200x75", designations)
        self.assertIn("SW300x150x8x12", designations)

    def test_merge_allows_identical_duplicates_and_rejects_conflicts(self) -> None:
        """Merge should tolerate identical duplicates but reject conflicting definitions."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            same_a = root / "same_a.csv"
            same_b = root / "same_b.csv"
            conflict = root / "conflict.csv"

            same_content = (
                "designation,profile_family,area_mm2,depth_mm\n"
                "W10x12,W,2300,260\n"
            )
            same_a.write_text(same_content, encoding="utf-8")
            same_b.write_text(same_content, encoding="utf-8")
            conflict.write_text(
                "designation,profile_family,area_mm2,depth_mm\n"
                "W10x12,W,2100,260\n",
                encoding="utf-8",
            )

            catalog_same = LocalProfileCatalog.merge(
                LocalProfileCatalog.from_csv(same_a),
                LocalProfileCatalog.from_csv(same_b),
            )
            self.assertIn("W10X12", catalog_same.sections)

            with self.assertRaisesRegex(ValueError, "Duplicated profile designation"):
                LocalProfileCatalog.merge(
                    LocalProfileCatalog.from_csv(same_a),
                    LocalProfileCatalog.from_csv(conflict),
                )

    def test_from_path_directory_merges_json_and_csv(self) -> None:
        """Directory loading should merge all supported catalog files."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "a.csv").write_text(
                "designation,profile_family,area_mm2,depth_mm\nPHR100x50,PHR,1400,100\n",
                encoding="utf-8",
            )
            (root / "b.json").write_text(
                json.dumps(
                    [
                        {
                            "designation": "IPE200",
                            "profile_family": "IPE",
                            "area_mm2": 3200,
                            "depth_mm": 200,
                        }
                    ]
                ),
                encoding="utf-8",
            )

            merged = LocalProfileCatalog.from_path(root)

            self.assertIn("PHR100X50", merged.sections)
            self.assertIn("IPE200", merged.sections)

    def test_from_path_rejects_unsupported_extension_and_empty_directory(self) -> None:
        """Unsupported files or empty catalogs should raise clear errors."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            unsupported = root / "profiles.txt"
            unsupported.write_text("not-a-catalog", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Unsupported catalog format"):
                LocalProfileCatalog.from_path(unsupported)

            empty_catalog_dir = root / "empty"
            empty_catalog_dir.mkdir(parents=True, exist_ok=True)
            with self.assertRaisesRegex(ValueError, "No .csv or .json catalog files found"):
                LocalProfileCatalog.from_path(empty_catalog_dir)

    def test_from_json_rejects_invalid_shapes(self) -> None:
        """JSON parser should fail for non-list payloads and non-object entries."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            invalid_top_level = root / "invalid_top_level.json"
            invalid_entry = root / "invalid_entry.json"

            invalid_top_level.write_text(json.dumps({"a": 1}), encoding="utf-8")
            invalid_entry.write_text(json.dumps(["bad-entry"]), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "must be a list"):
                LocalProfileCatalog.from_json(invalid_top_level)

            with self.assertRaisesRegex(ValueError, "must be an object"):
                LocalProfileCatalog.from_json(invalid_entry)


if __name__ == "__main__":
    unittest.main()
