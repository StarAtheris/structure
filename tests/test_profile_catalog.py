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


if __name__ == "__main__":
    unittest.main()
