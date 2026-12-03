from pathlib import Path

import openpyxl
import pytest

from workers.extractors.pdf_extractor import DocumentExtractionError
from workers.extractors.spreadsheet_extractor import SpreadsheetExtractor


def test_xlsx_multisheet_merged_cells_header_detection_and_sanitization(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "invoices.xlsx"
    wb = openpyxl.Workbook()

    ws1 = wb.active
    ws1.title = "Invoices"
    ws1.append(["ACME INVOICE EXPORT"])
    ws1.merge_cells("A1:D1")
    ws1.append([None, None, None, None])  # blank row
    ws1.append(["Invoice No", "Supplier", "Amount", "Notes"])
    ws1.append(["INV-101", "Acme Corp", 1250.50, "=CMD|'/C calc'!A0"])
    ws1.append([None, None, None, None])  # blank row to skip
    ws1.append(["INV-102", "Beta Ltd", 300.00, "Regular note"])

    ws2 = wb.create_sheet("Summary")
    ws2.append(["Metric", "Value"])
    ws2.append(["Grand Total", 1550.50])

    wb.save(xlsx_path)
    wb.close()

    extractor = SpreadsheetExtractor()
    result = extractor.extract(xlsx_path, file_type="xlsx")

    assert result.summary["total_sheets"] == 2
    assert result.summary["total_rows"] == 3
    assert len(result.pages) == 2

    first_row = result.rows[0]
    assert first_row.sheet_name == "Invoices"
    assert first_row.data["Invoice_No"] == "INV-101"
    assert first_row.data["Amount"] == 1250.50
    # Formula injection neutralized
    assert first_row.data["Notes"] == "'=CMD|'/C calc'!A0"
    assert "ACME INVOICE EXPORT" in result.pages[0].text
    assert "Grand Total" in result.pages[1].text


def test_csv_semicolon_delimiter_and_empty_rows(tmp_path: Path) -> None:
    csv_path = tmp_path / "receipts.csv"
    csv_path.write_text(
        "\ufeffinvoice_number;supplier_name;total\n\nINV-55;Delta Inc;420.00\n;;\nINV-56;Echo Co;80.00\n",
        encoding="utf-8",
    )

    extractor = SpreadsheetExtractor()
    result = extractor.extract(csv_path, file_type="csv")

    assert result.summary["total_rows"] == 2
    assert result.rows[0].data["invoice_number"] == "INV-55"
    assert result.rows[1].data["supplier_name"] == "Echo Co"
    assert "INV-55" in result.pages[0].text


def test_corrupted_xlsx_raises_structured_error(tmp_path: Path) -> None:
    bad_xlsx = tmp_path / "corrupt.xlsx"
    bad_xlsx.write_bytes(b"PK\x03\x04corrupted-zip")

    extractor = SpreadsheetExtractor()
    with pytest.raises(DocumentExtractionError) as exc:
        extractor.extract(bad_xlsx, file_type="xlsx")
    assert exc.value.code == "CORRUPTED_FILE"
