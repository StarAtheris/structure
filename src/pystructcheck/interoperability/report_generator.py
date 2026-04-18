"""Calculation memo generators for external documentation (Phase 4)."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..results import VerificationResult


@dataclass(frozen=True, slots=True)
class CalculationMemoGenerator:
    """Generate report-friendly text formats (Markdown/LaTeX)."""

    def to_markdown(self, *, title: str, result: VerificationResult) -> str:
        """Render a Markdown calculation memo from a verification result."""
        lines = [f"# {title}", "", f"- Code: {result.code}", f"- Governing state: {result.limit_state_reached}", f"- DCR: {result.demand_capacity_ratio:.4f}", "", "## Procedure"]
        lines.extend(f"- {line}" for line in result.step_by_step_report)
        return "\n".join(lines)

    def to_latex(self, *, title: str, result: VerificationResult) -> str:
        """Render a lightweight LaTeX memo body from a verification result."""
        escaped_lines = [line.replace("_", "\\_") for line in result.step_by_step_report]
        body = "\\n".join(f"\\item {line}" for line in escaped_lines)
        return "\n".join(
            [
                "\\documentclass{article}",
                "\\usepackage[margin=1in]{geometry}",
                "\\begin{document}",
                f"\\section*{{{title}}}",
                f"Code: {result.code}\\\\",
                f"Governing limit state: {result.limit_state_reached}\\\\",
                f"DCR: {result.demand_capacity_ratio:.4f}",
                "\\subsection*{Step-by-step}",
                "\\begin{itemize}",
                body,
                "\\end{itemize}",
                "\\end{document}",
            ]
        )

    def latex_to_pdf(
        self,
        *,
        latex_content: str,
        output_pdf_path: str | Path,
        latex_engine: str = "pdflatex",
        timeout_seconds: int = 120,
    ) -> Path:
        """Compile LaTeX content to PDF using an installed LaTeX engine.

        Args:
            latex_content: Full LaTeX document content.
            output_pdf_path: Destination PDF path.
            latex_engine: LaTeX compiler executable name.
            timeout_seconds: Subprocess timeout for compilation.

        Returns:
            Path to generated PDF.

        Raises:
            RuntimeError: If engine is unavailable or compilation fails.
        """
        engine = shutil.which(latex_engine)
        if engine is None:
            raise RuntimeError(
                f"LaTeX engine '{latex_engine}' was not found in PATH. "
                "Install a LaTeX distribution (TeX Live or MiKTeX) to enable PDF export."
            )

        output_pdf = Path(output_pdf_path)
        output_pdf.parent.mkdir(parents=True, exist_ok=True)

        with TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            tex_path = tmp_path / "memo.tex"
            tex_path.write_text(latex_content, encoding="utf-8")

            command = [
                engine,
                "-interaction=nonstopmode",
                "-halt-on-error",
                tex_path.name,
            ]

            try:
                subprocess.run(
                    command,
                    cwd=tmp_path,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("LaTeX PDF generation timed out.") from exc
            except subprocess.CalledProcessError as exc:
                details = (exc.stdout or "") + "\n" + (exc.stderr or "")
                raise RuntimeError(f"LaTeX PDF generation failed:\n{details.strip()}") from exc

            generated_pdf = tmp_path / "memo.pdf"
            if not generated_pdf.exists():
                raise RuntimeError("LaTeX compilation finished but memo.pdf was not generated.")

            shutil.copyfile(generated_pdf, output_pdf)

        return output_pdf

    def export_pdf(
        self,
        *,
        title: str,
        result: VerificationResult,
        output_pdf_path: str | Path,
        latex_engine: str = "pdflatex",
    ) -> Path:
        """Generate PDF memo directly from verification result via LaTeX."""
        latex_document = self.to_latex(title=title, result=result)
        return self.latex_to_pdf(
            latex_content=latex_document,
            output_pdf_path=output_pdf_path,
            latex_engine=latex_engine,
        )
