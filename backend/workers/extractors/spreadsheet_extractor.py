import csv
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd

from app.core.security import sanitize_spreadsheet_cell
from app.models.collections import FileType
from workers.extractors.pdf_extractor import DocumentExtractionError, ExtractedPage

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class SpreadsheetRowRecord:
    sheet_name: str
    row_no: int
    data: dict[str, Any]


@dataclass
class SpreadsheetExtractionResult:
    pages: list[ExtractedPage]
    rows: list[SpreadsheetRowRecord]
    summary: dict[str, Any]


def _is_empty_cell(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def _normalize_cell_value(value: Any) -> Any:
    if _is_empty_cell(value):
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "item"):  # numpy scalar
        value = value.item()
    if isinstance(value, str):
        return sanitize_spreadsheet_cell(value.strip())
    return value


def _sanitize_column_key(raw_key: Any, idx: int, seen: dict[str, int]) -> str:
    if _is_empty_cell(raw_key):
        base = f"column_{idx + 1}"
    else:
        text = _WHITESPACE_RE.sub("_", str(raw_key).strip())
        # Prevent MongoDB key injection ('.' and leading '$')
        text = text.replace(".", "_").lstrip("$")
        base = text or f"column_{idx + 1}"

    count = seen.get(base, 0)
    seen[base] = count + 1
    if count == 0:
        return base
    return f"{base}_{count + 1}"


def _looks_like_string_label(val: Any) -> bool:
    if _is_empty_cell(val):
        return False
    if isinstance(val, (int, float, Decimal, datetime, date)):
        return False
    s = str(val).strip()
    if not s:
        return False
    try:
        float(s.replace(",", ""))
        return False
    except ValueError:
        return True


def _detect_header_row_idx(non_empty_rows: list[tuple[int, list[Any]]]) -> int:
    """
    Choose the most likely header row among the first 15 non-empty rows.
    Prefers rows with >= 2 non-empty string labels and highest label density.
    """
    best_idx = 0
    best_score = -1.0
    for pos, (_, row) in enumerate(non_empty_rows[:15]):
        non_empty = [cell for cell in row if not _is_empty_cell(cell)]
        if not non_empty:
            continue
        str_labels = [cell for cell in non_empty if _looks_like_string_label(cell)]
        distinct_count = len({str(c).strip().lower() for c in non_empty})
        # Penalize single-cell title banner rows when multi-column headers exist below
        multi_col_bonus = 2.0 if len(non_empty) >= 2 else 0.0
        score = multi_col_bonus + len(str_labels) * 1.5 + distinct_count * 0.5
        if score > best_score:
            best_score = score
            best_idx = pos
    return best_idx


class SpreadsheetExtractor:
    """
    Multi-sheet parser for XLSX, XLS, and CSV files.
    Handles merged cells, dynamic header detection, empty row removal,
    formula injection sanitization, and text rendering for search/LLM extraction.
    """

    def extract(self, file_path: Path, file_type: str) -> SpreadsheetExtractionResult:
        if not file_path.exists():
            raise DocumentExtractionError(
                code="FILE_NOT_FOUND",
                message="Spreadsheet file does not exist on disk",
            )
        if file_path.stat().st_size == 0:
            raise DocumentExtractionError(
                code="EMPTY_FILE",
                message="Spreadsheet file is empty (0 bytes)",
            )

        if file_type == FileType.XLSX.value:
            sheets = self._read_xlsx(file_path)
        elif file_type == FileType.XLS.value:
            sheets = self._read_xls(file_path)
        elif file_type == FileType.CSV.value:
            sheets = self._read_csv(file_path)
        else:
            raise DocumentExtractionError(
                code="UNSUPPORTED_FILE_TYPE",
                message=f"Unsupported spreadsheet type '{file_type}'",
            )

        pages: list[ExtractedPage] = []
        all_rows: list[SpreadsheetRowRecord] = []
        sheet_summaries: list[dict[str, Any]] = []

        for sheet_idx, (sheet_name, raw_matrix) in enumerate(sheets, start=1):
            sheet_rows, sheet_text, headers = self._parse_sheet(sheet_name, raw_matrix)
            if not sheet_rows and not sheet_text:
                continue
            all_rows.extend(sheet_rows)
            pages.append(
                ExtractedPage(
                    page_no=sheet_idx,
                    text=sheet_text,
                    ocr_used=False,
                    ocr_confidence=None,
                    needs_ocr=False,
                )
            )
            sheet_summaries.append(
                {
                    "sheet_name": sheet_name,
                    "row_count": len(sheet_rows),
                    "headers": headers,
                }
            )

        if not pages:
            raise DocumentExtractionError(
                code="EMPTY_FILE",
                message="Spreadsheet contains no non-empty rows",
            )

        return SpreadsheetExtractionResult(
            pages=pages,
            rows=all_rows,
            summary={
                "total_pages": len(pages),
                "total_sheets": len(pages),
                "total_rows": len(all_rows),
                "sheets": sheet_summaries,
            },
        )

    def _read_xlsx(self, file_path: Path) -> list[tuple[str, list[list[Any]]]]:
        try:
            # Keep raw formulas (data_only=False) so they can be sanitized rather
            # than silently returning cached/empty values.
            wb = openpyxl.load_workbook(file_path, data_only=False, read_only=False)
        except Exception as exc:
            msg = str(exc).lower()
            if "encrypted" in msg or "password" in msg:
                raise DocumentExtractionError(
                    code="PASSWORD_PROTECTED",
                    message="XLSX file is password-protected",
                ) from exc
            raise DocumentExtractionError(
                code="CORRUPTED_FILE",
                message=f"Unable to read XLSX file: {exc}",
            ) from exc

        try:
            sheets: list[tuple[str, list[list[Any]]]] = []
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                max_row = ws.max_row or 0
                max_col = ws.max_column or 0
                if max_row == 0 or max_col == 0:
                    continue

                matrix: list[list[Any]] = [
                    [ws.cell(row=r, column=c).value for c in range(1, max_col + 1)]
                    for r in range(1, max_row + 1)
                ]

                # Propagate top-left value across merged cell ranges
                for merged_range in ws.merged_cells.ranges:
                    top_val = matrix[merged_range.min_row - 1][merged_range.min_col - 1]
                    for r in range(merged_range.min_row - 1, merged_range.max_row):
                        for c in range(merged_range.min_col - 1, merged_range.max_col):
                            if _is_empty_cell(matrix[r][c]):
                                matrix[r][c] = top_val

                sheets.append((sheet_name, matrix))
            return sheets
        finally:
            wb.close()

    def _read_xls(self, file_path: Path) -> list[tuple[str, list[list[Any]]]]:
        try:
            excel = pd.ExcelFile(file_path, engine="xlrd")
        except Exception as exc:
            msg = str(exc).lower()
            if "encrypted" in msg or "password" in msg:
                raise DocumentExtractionError(
                    code="PASSWORD_PROTECTED",
                    message="XLS file is password-protected",
                ) from exc
            raise DocumentExtractionError(
                code="CORRUPTED_FILE",
                message=f"Unable to read XLS file: {exc}",
            ) from exc

        sheets: list[tuple[str, list[list[Any]]]] = []
        try:
            for sheet_name in excel.sheet_names:
                df = excel.parse(sheet_name=sheet_name, header=None)
                if df.empty:
                    continue
                matrix = df.where(pd.notnull(df), None).values.tolist()
                sheets.append((str(sheet_name), matrix))
            return sheets
        except Exception as exc:
            raise DocumentExtractionError(
                code="CORRUPTED_FILE",
                message=f"Failed parsing XLS sheets: {exc}",
            ) from exc
        finally:
            excel.close()

    def _read_csv(self, file_path: Path) -> list[tuple[str, list[list[Any]]]]:
        raw_bytes = file_path.read_bytes()
        decoded: str | None = None
        for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                decoded = raw_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        if decoded is None:
            raise DocumentExtractionError(
                code="CORRUPTED_FILE",
                message="Unable to decode CSV file text encoding",
            )

        lines = decoded.splitlines()
        if not lines:
            raise DocumentExtractionError(
                code="EMPTY_FILE",
                message="CSV file has no content",
            )

        sample = "\n".join(lines[:10])
        delimiter = ","
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","

        reader = csv.reader(lines, delimiter=delimiter)
        matrix = [list(row) for row in reader]
        return [("Sheet1", matrix)]

    def _parse_sheet(
        self,
        sheet_name: str,
        raw_matrix: list[list[Any]],
    ) -> tuple[list[SpreadsheetRowRecord], str, list[str]]:
        non_empty_rows: list[tuple[int, list[Any]]] = []
        for row_idx, row in enumerate(raw_matrix, start=1):
            if any(not _is_empty_cell(cell) for cell in row):
                non_empty_rows.append((row_idx, row))

        if not non_empty_rows:
            return [], "", []

        header_pos = _detect_header_row_idx(non_empty_rows)
        preamble_rows = non_empty_rows[:header_pos]
        _, header_raw = non_empty_rows[header_pos]
        data_rows = non_empty_rows[header_pos + 1 :]

        # Determine width from longest row
        max_cols = max(len(r) for _, r in non_empty_rows[header_pos:])
        seen_keys: dict[str, int] = {}
        headers = [
            _sanitize_column_key(header_raw[c] if c < len(header_raw) else None, c, seen_keys)
            for c in range(max_cols)
        ]

        records: list[SpreadsheetRowRecord] = []
        text_lines: list[str] = [f"=== Sheet: {sheet_name} ==="]

        for _, p_row in preamble_rows:
            vals = [str(_normalize_cell_value(c)) for c in p_row if not _is_empty_cell(c)]
            if vals:
                text_lines.append(" | ".join(vals))

        text_lines.append(" | ".join(headers))

        for orig_row_no, row in data_rows:
            row_dict: dict[str, Any] = {}
            row_cells_text: list[str] = []
            has_value = False
            for c_idx, key in enumerate(headers):
                raw_val = row[c_idx] if c_idx < len(row) else None
                norm_val = _normalize_cell_value(raw_val)
                if norm_val is not None:
                    has_value = True
                    row_cells_text.append(f"{key}: {norm_val}")
                row_dict[key] = norm_val

            if not has_value:
                continue

            records.append(
                SpreadsheetRowRecord(
                    sheet_name=sheet_name,
                    row_no=orig_row_no,
                    data=row_dict,
                )
            )
            text_lines.append(" | ".join(row_cells_text))

        # Handle case where sheet only had header/preamble and zero data rows
        if not records and header_raw:
            row_dict = {
                headers[c]: _normalize_cell_value(header_raw[c] if c < len(header_raw) else None)
                for c in range(len(headers))
            }
            if any(v is not None for v in row_dict.values()):
                records.append(
                    SpreadsheetRowRecord(
                        sheet_name=sheet_name,
                        row_no=non_empty_rows[header_pos][0],
                        data=row_dict,
                    )
                )

        return records, "\n".join(text_lines), headers
