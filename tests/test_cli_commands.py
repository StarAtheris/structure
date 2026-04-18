"""Unit tests for command-line interfaces."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from pystructcheck import cli, member_cli


class MainCliCommandTest(unittest.TestCase):
    """Validate top-level pystructcheck CLI behavior."""

    def test_list_materials_prints_known_grades(self) -> None:
        output = io.StringIO()
        with patch("sys.argv", ["pystructcheck", "--list-materials"]):
            with redirect_stdout(output):
                cli.main()

        text = output.getvalue()
        self.assertIn("A36", text)
        self.assertIn("A992", text)

    def test_bolted_shear_execution_prints_summary(self) -> None:
        output = io.StringIO()
        args = [
            "pystructcheck",
            "--check",
            "bolted_shear",
            "--unit-system",
            "si",
            "--single-system-report",
            "--profile",
            "W12x26",
        ]

        with patch("sys.argv", args):
            with redirect_stdout(output):
                cli.main()

        text = output.getvalue()
        self.assertIn("Section context", text)
        self.assertIn("DCR:", text)


class MemberCliCommandTest(unittest.TestCase):
    """Validate member batch CLI workflow and error handling."""

    def _write_payload(self, directory: Path) -> Path:
        payload = {
            "cases": [
                {
                    "id": "T-CLI-01",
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
            ]
        }
        input_path = directory / "payload.json"
        input_path.write_text(json.dumps(payload), encoding="utf-8")
        return input_path

    def test_member_cli_runs_valid_payload_and_writes_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            input_path = self._write_payload(root)
            output_path = root / "result.json"

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                exit_code = member_cli.main(
                    [
                        "--input",
                        str(input_path),
                        "--output",
                        str(output_path),
                        "--quiet",
                    ]
                )

            self.assertEqual(exit_code, 0)
            self.assertTrue(output_path.exists())
            self.assertIn("Batch summary", stdout.getvalue())

    def test_member_cli_returns_error_for_missing_input(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = member_cli.main(["--input", "missing-file.json"])

        self.assertEqual(exit_code, 2)
        self.assertIn("Input file not found", stdout.getvalue())

    def test_member_cli_returns_error_for_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            bad_json_path = Path(tmp_dir) / "bad.json"
            bad_json_path.write_text("{invalid-json", encoding="utf-8")

            stdout = io.StringIO()
            with redirect_stdout(stdout):
                exit_code = member_cli.main(["--input", str(bad_json_path)])

            self.assertEqual(exit_code, 2)
            self.assertIn("Invalid JSON payload", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
