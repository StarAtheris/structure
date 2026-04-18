"""Unit tests for Phase 4 interoperability modules."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pystructcheck.checks import Bolt, BoltedShearChecker, Material, Plate
from pystructcheck.interoperability import CalculationMemoGenerator, SapEtabsParser
from pystructcheck.units import ureg


class SapEtabsParserTest(unittest.TestCase):
    """Validate XML and RTF parsing for analysis records."""

    def setUp(self) -> None:
        self.parser = SapEtabsParser()

    def test_parse_rtf_tabular_output(self) -> None:
        """RTF with tab-delimited table should produce analysis records."""
        rtf_content = (
            "{\\rtf1\\ansi\\deff0"
            "\\b Frame Results\\b0\\par"
            "Frame\\tabPu\\tabVu\\tabMu\\par"
            "B12\\tab-1200\\tab45.5\\tab320\\par"
            "C07\\tab-950\\tab38.2\\tab275\\par"
            "}"
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            rtf_path = Path(tmp_dir) / "sap_output.rtf"
            rtf_path.write_text(rtf_content, encoding="utf-8")

            records = self.parser.parse_rtf(rtf_path)

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].element_id, "B12")
        self.assertAlmostEqual(records[0].values["Pu"], -1200.0, places=3)
        self.assertAlmostEqual(records[1].values["Mu"], 275.0, places=3)


class CalculationMemoGeneratorTest(unittest.TestCase):
    """Validate markdown/latex generation and PDF export workflow."""

    def setUp(self) -> None:
        checker = BoltedShearChecker()
        bolt = Bolt(
            diameter=19.0 * ureg.mm,
            ultimate_strength=825.0 * ureg.MPa,
            number_of_bolts=4,
            shear_planes_per_bolt=1,
            threads_in_shear_plane=True,
        )
        plate = Plate(
            thickness=10.0 * ureg.mm,
            width=140.0 * ureg.mm,
            edge_distance=40.0 * ureg.mm,
            bolt_spacing=70.0 * ureg.mm,
            bolts_in_line=2,
        )
        material = Material(name="A36", fy=250.0 * ureg.MPa, fu=400.0 * ureg.MPa)
        self.result = checker.verify(
            bolt=bolt,
            plate=plate,
            material=material,
            shear_demand=180.0 * ureg.kN,
        )
        self.generator = CalculationMemoGenerator()

    def test_to_latex_contains_key_sections(self) -> None:
        """LaTeX output should include title and step-by-step section."""
        latex = self.generator.to_latex(title="Bolted Shear Memo", result=self.result)
        self.assertIn("\\section*{Bolted Shear Memo}", latex)
        self.assertIn("\\subsection*{Step-by-step}", latex)

    @patch("pystructcheck.interoperability.report_generator.shutil.which", return_value=None)
    def test_latex_to_pdf_raises_without_engine(self, _mock_which: object) -> None:
        """PDF export should raise clear error if pdflatex is unavailable."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            with self.assertRaises(RuntimeError):
                self.generator.latex_to_pdf(
                    latex_content="\\documentclass{article}\\begin{document}test\\end{document}",
                    output_pdf_path=Path(tmp_dir) / "memo.pdf",
                )

    @patch("pystructcheck.interoperability.report_generator.shutil.which", return_value="pdflatex")
    @patch("pystructcheck.interoperability.report_generator.subprocess.run")
    def test_latex_to_pdf_success_path(self, mock_run: object, _mock_which: object) -> None:
        """PDF export should copy generated memo when compiler succeeds."""

        def fake_run(*_args: object, **kwargs: object) -> object:
            cwd = Path(kwargs["cwd"])
            (cwd / "memo.pdf").write_bytes(b"%PDF-1.4\n%mock\n")

            class Result:
                stdout = ""
                stderr = ""

            return Result()

        mock_run.side_effect = fake_run

        with tempfile.TemporaryDirectory() as tmp_dir:
            output = Path(tmp_dir) / "memo.pdf"
            generated = self.generator.export_pdf(
                title="Memo",
                result=self.result,
                output_pdf_path=output,
            )

            self.assertTrue(generated.exists())
            self.assertEqual(generated, output)


if __name__ == "__main__":
    unittest.main()
