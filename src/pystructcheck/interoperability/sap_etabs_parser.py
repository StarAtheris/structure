"""Parsers for SAP2000/ETABS exports (Phase 4 scaffold)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from defusedxml import ElementTree as safe_et
from defusedxml.common import DefusedXmlException


@dataclass(frozen=True, slots=True)
class AnalysisRecord:
    """Generic structural analysis record parsed from external software."""

    element_id: str
    values: dict[str, float]


class SapEtabsParser:
    """Parse XML/RTF analysis outputs from SAP2000/ETABS."""

    _ID_CANDIDATES: tuple[str, ...] = ("element", "frame", "member", "id", "label", "object")
    _MAX_XML_FILE_SIZE_BYTES: int = 10 * 1024 * 1024

    def _extract_numeric(self, raw_value: str) -> float | None:
        text = raw_value.strip().replace(",", "")
        try:
            return float(text)
        except ValueError:
            return None

    def _pick_id_index(self, headers: list[str]) -> int:
        lowered = [header.strip().lower() for header in headers]
        for idx, header in enumerate(lowered):
            if any(candidate in header for candidate in self._ID_CANDIDATES):
                return idx
        return 0

    def _parse_delimited_table(self, lines: Iterable[str], delimiter: str) -> list[AnalysisRecord]:
        normalized = [line.strip() for line in lines if line.strip()]
        if len(normalized) < 2:
            return []

        header_index = None
        headers: list[str] = []
        for idx, line in enumerate(normalized):
            tokens = [token.strip() for token in line.split(delimiter) if token.strip()]
            if len(tokens) >= 2:
                header_index = idx
                headers = tokens
                break

        if header_index is None:
            return []

        id_index = self._pick_id_index(headers)
        records: list[AnalysisRecord] = []

        for line in normalized[header_index + 1 :]:
            tokens = [token.strip() for token in line.split(delimiter)]
            if len(tokens) < len(headers):
                continue

            element_id = tokens[id_index]
            if not element_id:
                continue

            numeric_values: dict[str, float] = {}
            for idx, header in enumerate(headers):
                if idx == id_index:
                    continue
                value = self._extract_numeric(tokens[idx])
                if value is None:
                    continue
                numeric_values[header] = value

            if numeric_values:
                records.append(AnalysisRecord(element_id=element_id, values=numeric_values))

        return records

    def _parse_key_value_lines(self, lines: Iterable[str]) -> list[AnalysisRecord]:
        records: list[AnalysisRecord] = []

        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue

            # Typical tolerant pattern: "B12: Pu=-1200, Vu=45.5, Mu=320"
            if ":" not in stripped:
                continue

            left, right = stripped.split(":", maxsplit=1)
            element_id = left.strip()
            if not element_id:
                continue

            pairs = [chunk.strip() for chunk in re.split(r"[,;]", right) if chunk.strip()]
            numeric_values: dict[str, float] = {}
            for pair in pairs:
                if "=" not in pair:
                    continue
                key, raw_value = pair.split("=", maxsplit=1)
                value = self._extract_numeric(raw_value)
                if value is None:
                    continue
                numeric_values[key.strip()] = value

            if numeric_values:
                records.append(AnalysisRecord(element_id=element_id, values=numeric_values))

        return records

    def _strip_rtf_markup(self, content: str) -> str:
        # Decode hexadecimal escaped characters (RTF format: \'hh).
        def decode_hex(match: re.Match[str]) -> str:
            return bytes.fromhex(match.group(1)).decode("latin-1", errors="ignore")

        text = re.sub(r"\\'([0-9a-fA-F]{2})", decode_hex, content)
        text = text.replace("\\par", "\n").replace("\\line", "\n").replace("\\tab", "\t")
        text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
        text = text.replace("{", "").replace("}", "")
        return text

    def parse_xml(self, file_path: str | Path) -> list[AnalysisRecord]:
        """Parse XML output and extract numeric element attributes.

        Notes:
            This parser is intentionally generic and tolerant so teams can map
            project-specific XML schemas in future iterations.
        """
        path = Path(file_path)
        if path.stat().st_size > self._MAX_XML_FILE_SIZE_BYTES:
            raise ValueError(
                "XML file exceeds size limit "
                f"({self._MAX_XML_FILE_SIZE_BYTES} bytes): {path}"
            )

        try:
            tree = safe_et.parse(path)
        except (DefusedXmlException, safe_et.ParseError) as exc:
            raise ValueError(f"Invalid or unsafe XML content: {path}") from exc

        root = tree.getroot()

        records: list[AnalysisRecord] = []
        for node in root.iter():
            element_id = node.attrib.get("id") or node.attrib.get("name")
            if not element_id:
                continue

            numeric_values: dict[str, float] = {}
            for key, raw_value in node.attrib.items():
                if key in {"id", "name"}:
                    continue
                try:
                    numeric_values[key] = float(raw_value)
                except ValueError:
                    continue

            if numeric_values:
                records.append(AnalysisRecord(element_id=element_id, values=numeric_values))

        return records

    def parse_rtf(self, file_path: str | Path) -> list[AnalysisRecord]:
        """Parse RTF output and extract table/key-value numeric records.

        The parser is schema-tolerant and targets common exported patterns:
            - Tab-delimited tables (with headers)
            - Comma-delimited tables
            - Key-value lines grouped by element id
        """
        path = Path(file_path)
        content = path.read_text(encoding="utf-8", errors="ignore")
        plain = self._strip_rtf_markup(content)
        lines = [line.strip() for line in plain.splitlines() if line.strip()]

        table_records: list[AnalysisRecord] = []
        if any("\t" in line for line in lines):
            table_records = self._parse_delimited_table(lines, "\t")
        if not table_records and any("," in line for line in lines):
            table_records = self._parse_delimited_table(lines, ",")

        if table_records:
            return table_records

        kv_records = self._parse_key_value_lines(lines)
        if kv_records:
            return kv_records

        return []
