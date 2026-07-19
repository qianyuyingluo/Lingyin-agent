from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy.orm import Session

from app.core.errors import FILE_NOT_FOUND, FILE_TYPE_NOT_SUPPORTED, AppError
from app.db.models import UploadedFile
from app.parsers.text_parser import clean_text, parse_delimited, parse_text
from app.services.file_service import get_uploaded_file


DOCUMENT_AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_attached_documents",
            "description": (
                "List documents that the user has made available in this chat. This returns metadata "
                "only, never document contents. Use an exact returned file_id with inspect_document."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_document",
            "description": (
                "Read an attached DOCX, XLSX, PPTX, PDF, CSV, TSV, TXT, Markdown, or JSON file on "
                "demand. Call this before answering questions about a document or before deciding how "
                "to modify it. Start with mode=overview for large workbooks, presentations, or PDFs, "
                "then request the relevant sheet/range, slide range, page range, or text window."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file_id": {
                        "type": "string",
                        "description": "Exact file_id from the attachment manifest or list tool.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["overview", "content"],
                        "description": "overview returns structure; content returns selected text/cells.",
                    },
                    "sheet_name": {
                        "type": "string",
                        "description": "For XLSX, the worksheet to read.",
                    },
                    "cell_range": {
                        "type": "string",
                        "description": "For XLSX, an A1 range such as A1:F40.",
                    },
                    "page_start": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "For PDF, first 1-based page to read.",
                    },
                    "page_end": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "For PDF, last 1-based page to read (at most 10 pages per call).",
                    },
                    "slide_start": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "For PPTX, first 1-based slide to read.",
                    },
                    "slide_end": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "For PPTX, last 1-based slide to read (at most 20 slides per call).",
                    },
                    "start_char": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Character offset for continuing a truncated content result.",
                    },
                    "max_chars": {
                        "type": "integer",
                        "minimum": 500,
                        "maximum": 30000,
                        "description": "Maximum content characters returned by this call.",
                    },
                },
                "required": ["file_id", "mode"],
                "additionalProperties": False,
            },
        },
    },
]


SUPPORTED_DOCUMENT_EXTENSIONS = {
    "docx",
    "xlsx",
    "pptx",
    "pdf",
    "csv",
    "tsv",
    "txt",
    "md",
    "json",
}
DEFAULT_MAX_CHARS = 12000
MAX_CONTENT_CHARS = 30000


@dataclass(slots=True)
class DocumentToolResult:
    payload: dict[str, Any]
    generated_file: dict[str, object] | None = None
    managed_path: Path | None = None


class DocumentToolService:
    """Read-only, chat-scoped access to user attachments."""

    def __init__(self, db: Session, *, allowed_file_ids: Iterable[str]) -> None:
        self.db = db
        self._ordered_file_ids = list(dict.fromkeys(str(value) for value in allowed_file_ids if value))
        self._allowed_file_ids = set(self._ordered_file_ids)

    def allow_file(self, file_id: str) -> None:
        """Make a newly generated file inspectable later in the same agent run."""

        if file_id and file_id not in self._allowed_file_ids:
            self._allowed_file_ids.add(file_id)
            self._ordered_file_ids.append(file_id)

    def execute(self, name: str, arguments: dict[str, Any]) -> DocumentToolResult:
        if name == "list_attached_documents":
            return self._list_documents()
        if name == "inspect_document":
            return self._inspect_document(arguments)
        raise AppError("DOCUMENT_TOOL_UNKNOWN", f"Unknown document tool: {name}", status_code=400)

    def _list_documents(self) -> DocumentToolResult:
        documents: list[dict[str, Any]] = []
        for file_id in self._ordered_file_ids:
            uploaded = self.db.get(UploadedFile, file_id)
            if uploaded is None or uploaded.file_type == "image":
                continue
            documents.append(_file_metadata(uploaded))
        return DocumentToolResult(
            payload={
                "ok": True,
                "documents": documents,
                "count": len(documents),
                "content_included": False,
            }
        )

    def _inspect_document(self, args: dict[str, Any]) -> DocumentToolResult:
        file_id = str(args.get("file_id") or "").strip()
        if not file_id or file_id not in self._allowed_file_ids:
            # Check authorization before database lookup so a guessed ID cannot
            # reveal whether another chat's file exists.
            raise AppError(
                "DOCUMENT_FILE_FORBIDDEN",
                "The file is not attached to this chat.",
                status_code=403,
            )
        uploaded = get_uploaded_file(self.db, file_id)
        extension = uploaded.extension.lower()
        if extension not in SUPPORTED_DOCUMENT_EXTENSIONS:
            raise AppError(
                FILE_TYPE_NOT_SUPPORTED,
                "This file cannot be inspected. Use DOCX, XLSX, PPTX, PDF, CSV, TSV, TXT, MD, or JSON.",
                status_code=415,
                details={"extension": extension},
            )
        path = Path(uploaded.local_path)
        if not path.is_file():
            raise AppError(FILE_NOT_FOUND, "Uploaded file is missing on disk.", status_code=404)

        mode = str(args.get("mode") or "overview").lower()
        if mode not in {"overview", "content"}:
            raise AppError("DOCUMENT_MODE_INVALID", "mode must be overview or content.", status_code=400)

        if extension == "docx":
            inspection = _inspect_docx(path, mode, args)
        elif extension == "xlsx":
            inspection = _inspect_xlsx(path, mode, args)
        elif extension == "pptx":
            inspection = _inspect_pptx(path, mode, args)
        elif extension == "pdf":
            inspection = _inspect_pdf(path, mode, args)
        else:
            inspection = _inspect_text(path, extension, mode, args)

        return DocumentToolResult(
            payload={
                "ok": True,
                "document": _file_metadata(uploaded),
                "inspection": inspection,
            }
        )


def serialize_document_tool_result(result: DocumentToolResult) -> str:
    return json.dumps(result.payload, ensure_ascii=False)


def _file_metadata(uploaded: UploadedFile) -> dict[str, Any]:
    return {
        "file_id": uploaded.id,
        "name": uploaded.original_filename,
        "extension": uploaded.extension.lower(),
        "file_type": uploaded.file_type,
        "mime_type": uploaded.mime_type,
        "size_bytes": uploaded.size,
    }


def _inspect_docx(path: Path, mode: str, args: dict[str, Any]) -> dict[str, Any]:
    from docx import Document

    document = Document(path)
    headings = [
        paragraph.text.strip()
        for paragraph in document.paragraphs
        if paragraph.text.strip() and str(paragraph.style.name).lower().startswith("heading")
    ]
    structure = {
        "paragraph_count": len(document.paragraphs),
        "table_count": len(document.tables),
        "section_count": len(document.sections),
        "headings": headings[:100],
        "headings_truncated": len(headings) > 100,
    }
    if mode == "overview":
        return {"mode": mode, "structure": structure}

    lines: list[str] = []
    for index, paragraph in enumerate(document.paragraphs, start=1):
        text = clean_text(paragraph.text)
        if text:
            lines.append(f"[Paragraph {index} | {paragraph.style.name}]\n{text}")
    for table_index, table in enumerate(document.tables, start=1):
        lines.append(f"[Table {table_index}]")
        for row_index, row in enumerate(table.rows, start=1):
            values = [clean_text(cell.text) for cell in row.cells]
            lines.append(f"Row {row_index}: " + " | ".join(values))
    return _content_result("\n\n".join(lines), args, structure=structure)


def _inspect_xlsx(path: Path, mode: str, args: dict[str, Any]) -> dict[str, Any]:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter, range_boundaries

    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        sheets = [
            {
                "name": sheet.title,
                "rows": sheet.max_row,
                "columns": sheet.max_column,
                "used_range": f"A1:{get_column_letter(max(1, sheet.max_column))}{max(1, sheet.max_row)}",
            }
            for sheet in workbook.worksheets
        ]
        structure = {"sheet_count": len(sheets), "sheets": sheets}
        if mode == "overview":
            return {"mode": mode, "structure": structure}

        sheet_name = str(args.get("sheet_name") or "").strip()
        if not sheet_name:
            if not workbook.sheetnames:
                return _content_result("", args, structure=structure)
            sheet_name = workbook.sheetnames[0]
        if sheet_name not in workbook.sheetnames:
            raise AppError(
                "DOCUMENT_SHEET_NOT_FOUND",
                f"Worksheet was not found: {sheet_name}",
                status_code=400,
                details={"available_sheets": workbook.sheetnames},
            )
        sheet = workbook[sheet_name]
        requested_range = str(args.get("cell_range") or "").strip().upper()
        if requested_range:
            try:
                min_col, min_row, max_col, max_row = range_boundaries(requested_range)
            except ValueError as exc:
                raise AppError(
                    "DOCUMENT_CELL_RANGE_INVALID",
                    f"Invalid cell range: {requested_range}",
                    status_code=400,
                ) from exc
        else:
            min_col, min_row = 1, 1
            max_col, max_row = max(1, sheet.max_column), max(1, sheet.max_row)

        inspected_max_row = min(max_row, min_row + 199)
        inspected_max_col = min(max_col, min_col + 49)
        lines: list[str] = []
        for row in sheet.iter_rows(
            min_row=min_row,
            max_row=inspected_max_row,
            min_col=min_col,
            max_col=inspected_max_col,
        ):
            values = [f"{cell.coordinate}={_format_cell(cell.value)}" for cell in row if cell.value is not None]
            if values:
                lines.append(" | ".join(values))
        selection = {
            "sheet_name": sheet_name,
            "requested_range": requested_range or None,
            "inspected_range": (
                f"{get_column_letter(min_col)}{min_row}:"
                f"{get_column_letter(inspected_max_col)}{inspected_max_row}"
            ),
            "range_truncated": inspected_max_row < max_row or inspected_max_col < max_col,
        }
        return _content_result("\n".join(lines), args, structure=structure, selection=selection)
    finally:
        workbook.close()


def _inspect_pptx(path: Path, mode: str, args: dict[str, Any]) -> dict[str, Any]:
    from pptx import Presentation

    presentation = Presentation(path)
    slide_titles: list[dict[str, Any]] = []
    for index, slide in enumerate(presentation.slides, start=1):
        title = clean_text(slide.shapes.title.text) if slide.shapes.title is not None else ""
        slide_titles.append({"slide_number": index, "title": title})
    structure = {"slide_count": len(presentation.slides), "slides": slide_titles}
    if mode == "overview":
        return {"mode": mode, "structure": structure}

    start = _bounded_int(args.get("slide_start"), default=1, minimum=1)
    requested_end = _bounded_int(args.get("slide_end"), default=start + 4, minimum=start)
    end = min(len(presentation.slides), requested_end, start + 19)
    if start > len(presentation.slides):
        raise AppError("DOCUMENT_SLIDE_NOT_FOUND", f"Slide was not found: {start}", status_code=400)
    lines: list[str] = []
    for slide_number in range(start, end + 1):
        slide = presentation.slides[slide_number - 1]
        lines.append(f"[Slide {slide_number}]")
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text = clean_text(shape.text)
                if text:
                    lines.append(text)
            if getattr(shape, "has_table", False):
                for row_index, row in enumerate(shape.table.rows, start=1):
                    lines.append(
                        f"Table row {row_index}: "
                        + " | ".join(clean_text(cell.text) for cell in row.cells)
                    )
    selection = {
        "slide_start": start,
        "slide_end": end,
        "selection_truncated": requested_end > end,
    }
    return _content_result("\n".join(lines), args, structure=structure, selection=selection)


def _inspect_pdf(path: Path, mode: str, args: dict[str, Any]) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    structure = {"page_count": len(reader.pages)}
    if mode == "overview":
        return {"mode": mode, "structure": structure}

    start = _bounded_int(args.get("page_start"), default=1, minimum=1)
    requested_end = _bounded_int(args.get("page_end"), default=start + 2, minimum=start)
    end = min(len(reader.pages), requested_end, start + 9)
    if start > len(reader.pages):
        raise AppError("DOCUMENT_PAGE_NOT_FOUND", f"Page was not found: {start}", status_code=400)
    lines: list[str] = []
    for page_number in range(start, end + 1):
        text = clean_text(reader.pages[page_number - 1].extract_text() or "")
        lines.append(f"[Page {page_number}]\n{text or '[No extractable text]'}")
    selection = {
        "page_start": start,
        "page_end": end,
        "selection_truncated": requested_end > end,
    }
    return _content_result("\n\n".join(lines), args, structure=structure, selection=selection)


def _inspect_text(path: Path, extension: str, mode: str, args: dict[str, Any]) -> dict[str, Any]:
    if extension == "csv":
        text = parse_delimited(path, ",")
    elif extension == "tsv":
        text = parse_delimited(path, "\t")
    else:
        text = parse_text(path)
    structure = {"characters": len(text), "lines": text.count("\n") + (1 if text else 0)}
    if mode == "overview":
        return {"mode": mode, "structure": structure}
    return _content_result(text, args, structure=structure)


def _content_result(
    text: str,
    args: dict[str, Any],
    *,
    structure: dict[str, Any],
    selection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    start = _bounded_int(args.get("start_char"), default=0, minimum=0)
    max_chars = _bounded_int(
        args.get("max_chars"),
        default=DEFAULT_MAX_CHARS,
        minimum=500,
        maximum=MAX_CONTENT_CHARS,
    )
    start = min(start, len(text))
    end = min(len(text), start + max_chars)
    result: dict[str, Any] = {
        "mode": "content",
        "structure": structure,
        "content": text[start:end],
        "content_chars": len(text),
        "start_char": start,
        "returned_chars": end - start,
        "truncated": end < len(text),
        "next_start_char": end if end < len(text) else None,
    }
    if selection is not None:
        result["selection"] = selection
    return result


def _bounded_int(
    value: object,
    *,
    default: int,
    minimum: int,
    maximum: int | None = None,
) -> int:
    try:
        parsed = int(value) if value is not None else default
    except (TypeError, ValueError) as exc:
        raise AppError("DOCUMENT_ARGUMENT_INVALID", "Expected an integer tool argument.", status_code=400) from exc
    parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def _format_cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)
