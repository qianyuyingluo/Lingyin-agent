from pathlib import Path

from app.parsers.text_parser import format_cell


def parse_xlsx(path: Path) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError:
        return "Install openpyxl to extract Excel workbook content."

    workbook = load_workbook(path, read_only=True, data_only=False)
    values_workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        lines: list[str] = [f"Workbook sheets: {', '.join(workbook.sheetnames)}"]
        for sheet_index, sheet in enumerate(workbook.worksheets[:50]):
            values_sheet = values_workbook[workbook.sheetnames[sheet_index]]
            lines.append(f"\nSheet: {sheet.title} ({sheet.max_row} rows x {sheet.max_column} columns)")
            formula_rows = sheet.iter_rows(
                min_row=1,
                max_row=min(sheet.max_row, 2000),
                max_col=min(sheet.max_column, 100),
                values_only=True,
            )
            cached_rows = values_sheet.iter_rows(
                min_row=1,
                max_row=min(values_sheet.max_row, 2000),
                max_col=min(values_sheet.max_column, 100),
                values_only=True,
            )
            for formula_row, cached_row in zip(formula_rows, cached_rows):
                values = [
                    _format_formula_value(formula, cached)
                    for formula, cached in zip(formula_row, cached_row)
                ]
                if any(values):
                    lines.append(" | ".join(values))
            if sheet.max_row > 2000 or sheet.max_column > 100:
                lines.append("[Worksheet extraction truncated to 2000 rows x 100 columns.]")
        if len(workbook.worksheets) > 50:
            lines.append("[Workbook extraction truncated to 50 worksheets.]")
        return "\n".join(lines)
    finally:
        workbook.close()
        values_workbook.close()


def _format_formula_value(formula: object, cached: object) -> str:
    if isinstance(formula, str) and formula.startswith("="):
        cached_text = format_cell(cached)
        return f"{formula} [cached: {cached_text}]" if cached_text else formula
    return format_cell(formula)
