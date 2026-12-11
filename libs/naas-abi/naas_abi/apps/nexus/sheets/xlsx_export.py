from __future__ import annotations

import io
import re

from naas_abi.apps.nexus.sheets.model import SheetWorkbook

# Functions that reach outside the workbook when Excel (or LibreOffice, Google Sheets)
# opens it: web requests, links that carry cell data, external programs and add-ins.
_EXTERNAL_FUNCTION = re.compile(
    r"\b(?:WEBSERVICE|FILTERXML|HYPERLINK|IMPORT(?:XML|DATA|HTML|FEED|RANGE)|IMAGE"
    r"|CALL|REGISTER(?:\.ID)?|RTD|EXEC|DDE(?:AUTO)?|SQL\.REQUEST)\s*\(",
    re.IGNORECASE,
)
# A string literal ("a ""b""") or a quoted sheet name ('P&L', 'it''s'), read in one
# left-to-right pass: whichever quote comes first starts its own token, so a '"' inside
# a sheet name never opens a string that hides the code after it.
_QUOTED = re.compile(r"\"(?:[^\"]|\"\")*\"|'(?:[^']|'')*'")
# Characters an Excel sheet name cannot hold, and '"': inside a quoted name they make
# it a path or a URL (``'\\host\share\[book.xlsx]S'!A1``, ``'https://host/[b.xlsx]S'!A1``)
# or a name built to confuse a reader of the formula.
_SUSPECT_IN_SHEET_NAME = re.compile(r"[\\/:\[\]\"]")

_PCT_HEADER = re.compile(r"%|percent|margin|ratio|variance\s*%", re.IGNORECASE)
_MONEY_HEADER = re.compile(
    r"eur|usd|cash|amount|revenue|cogs|opex|payroll|budget|actual|inflow|outflow|cost",
    re.IGNORECASE,
)


def _header_format(header: str) -> str | None:
    text = (header or "").strip()
    if not text:
        return None
    if _PCT_HEADER.search(text):
        return "0.0%"
    if _MONEY_HEADER.search(text):
        return "#,##0.0;(#,##0.0);-"
    return None


def is_external_formula(value: object) -> bool:
    """Whether ``value`` is a formula that reaches outside the workbook.

    A call to a function of ``_EXTERNAL_FUNCTION``; a DDE link (``=cmd|' /C calc'!A0``:
    a ``|`` outside a string literal); or an external reference, which Excel resolves
    when the file opens (a UNC path sends the opener's NTLM credentials to its host):
    a ``[`` outside a string literal (``[book.xlsx]S!A1``, ``[1]S!A1``; a structured
    table reference ``Table1[Col]`` is written as text too), or a quoted sheet name
    holding a path or URL (``'\\\\host\\share\\S'!A1``, ``'https://host/S'!A1``).
    Strings and quoted sheet names are read in one pass (``_QUOTED``), and a sheet name
    holding a ``"`` or a quote left unbalanced makes the formula text too: a ``"`` in a
    sheet name must not open a string that hides the rest (security review of #912).
    A workbook is edited by its workspace's members and by agents reading untrusted
    content, so such a formula would run on the machine of whoever opens the export
    (#904, G6).
    """
    if not isinstance(value, str) or not value.strip().startswith("="):
        return False
    code: list[str] = []
    sheet_names: list[str] = []
    at = 0
    for token in _QUOTED.finditer(value):
        code.append(value[at : token.start()])
        code.append(" ")
        if token.group(0).startswith("'"):
            sheet_names.append(token.group(0)[1:-1])
        at = token.end()
    code.append(value[at:])
    outside = "".join(code)
    # A quote left outside every token is unbalanced: a formula we cannot read is text.
    if '"' in outside or "'" in outside:
        return True
    if "|" in outside or "[" in outside or _EXTERNAL_FUNCTION.search(outside):
        return True
    return any(_SUSPECT_IN_SHEET_NAME.search(name) for name in sheet_names)


def workbook_to_xlsx_bytes(workbook: SheetWorkbook) -> bytes:
    """Export the live model to XLSX, preserving ``=`` formula strings.

    A formula that reaches outside the workbook (``is_external_formula``) is written
    as text: Excel shows it and never evaluates it.
    """
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill
    except ImportError as exc:
        raise RuntimeError("XLSX export requires openpyxl") from exc

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    input_font = Font(color="0000FF", name="Arial", size=11)
    formula_font = Font(color="000000", name="Arial", size=11)
    header_font = Font(bold=True, name="Arial", size=11)
    input_fill = PatternFill("solid", fgColor="FFFF99")

    for tab in workbook.sheets or [SheetWorkbook().sheets[0]]:
        ws = wb.create_sheet(title=(tab.name or "Sheet1")[:31])
        for column, pixels in tab.column_widths.items():
            # Excel column widths use character units; rows use points (96 dpi).
            ws.column_dimensions[openpyxl.utils.get_column_letter(column + 1)].width = (
                pixels - 5
            ) / 7
        for row_index, pixels in tab.row_heights.items():
            ws.row_dimensions[row_index + 1].height = pixels * 0.75
        headers = tab.rows[0] if tab.rows else []
        col_formats: dict[int, str] = {}
        for c_idx, header in enumerate(headers):
            fmt = _header_format(str(header) if header is not None else "")
            if fmt:
                col_formats[c_idx] = fmt

        for r_idx, row in enumerate(tab.rows, start=1):
            for c_idx, value in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx, value=value)
                if is_external_formula(value):
                    cell.data_type = "s"
                if r_idx == 1:
                    cell.font = header_font
                    continue
                is_formula = (
                    isinstance(value, str)
                    and value.strip().startswith("=")
                    and not is_external_formula(value)
                )
                is_input = (
                    not is_formula
                    and isinstance(value, (int, float))
                    and tab.name.lower() in {"assumptions", "drivers", "inputs"}
                    and c_idx > 1
                )
                if is_formula:
                    cell.font = formula_font
                elif is_input and isinstance(value, (int, float)):
                    cell.font = input_font
                    cell.fill = input_fill
                else:
                    cell.font = formula_font
                fmt = col_formats.get(c_idx - 1)
                if fmt and isinstance(value, (int, float)) or fmt and is_formula:
                    cell.number_format = fmt

    if not wb.sheetnames:
        wb.create_sheet("Sheet1")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
