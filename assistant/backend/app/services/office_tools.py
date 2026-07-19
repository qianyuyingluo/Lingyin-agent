from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.core.errors import FILE_TYPE_NOT_SUPPORTED, AppError
from app.db.models import UploadedFile
from app.services.file_service import (
    generated_file_payload,
    get_uploaded_file,
    register_generated_file,
)


OFFICE_AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "create_word_document",
            "description": (
                "Create a downloadable DOCX document. Use this whenever the user asks to write, "
                "draft, format, or generate a Word document."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Output filename ending in .docx."},
                    "title": {"type": "string"},
                    "sections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "heading": {"type": "string"},
                                "level": {"type": "integer", "minimum": 1, "maximum": 3},
                                "paragraphs": {"type": "array", "items": {"type": "string"}},
                                "bullets": {"type": "array", "items": {"type": "string"}},
                            },
                            "additionalProperties": False,
                        },
                    },
                    "tables": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "headers": {"type": "array", "items": {"type": "string"}},
                                "rows": {
                                    "type": "array",
                                    "items": {"type": "array", "items": {}},
                                },
                            },
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["filename", "sections"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_word_document",
            "description": (
                "Create a revised DOCX from an uploaded DOCX. First call inspect_document for the "
                "source, then use that exact file_id as source_file_id."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_file_id": {"type": "string"},
                    "filename": {"type": "string", "description": "Output filename ending in .docx."},
                    "replacements": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "find": {"type": "string"},
                                "replace": {"type": "string"},
                            },
                            "required": ["find", "replace"],
                            "additionalProperties": False,
                        },
                    },
                    "append_sections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "heading": {"type": "string"},
                                "level": {"type": "integer", "minimum": 1, "maximum": 3},
                                "paragraphs": {"type": "array", "items": {"type": "string"}},
                                "bullets": {"type": "array", "items": {"type": "string"}},
                            },
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["source_file_id", "filename"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_excel_workbook",
            "description": (
                "Create a downloadable XLSX workbook with one or more sheets. Values beginning with '=' "
                "are written as Excel formulas."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Output filename ending in .xlsx."},
                    "sheets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "rows": {
                                    "type": "array",
                                    "items": {"type": "array", "items": {}},
                                },
                                "freeze_panes": {"type": "string"},
                            },
                            "required": ["name", "rows"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["filename", "sheets"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_excel_workbook",
            "description": (
                "Create a revised XLSX from an uploaded XLSX by changing cells or appending rows. "
                "First inspect the source workbook and use that exact file_id as source_file_id."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_file_id": {"type": "string"},
                    "filename": {"type": "string", "description": "Output filename ending in .xlsx."},
                    "changes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "sheet": {"type": "string"},
                                "cell": {"type": "string"},
                                "value": {},
                            },
                            "required": ["sheet", "cell", "value"],
                            "additionalProperties": False,
                        },
                    },
                    "append_rows": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "sheet": {"type": "string"},
                                "rows": {
                                    "type": "array",
                                    "items": {"type": "array", "items": {}},
                                },
                            },
                            "required": ["sheet", "rows"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["source_file_id", "filename"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_powerpoint_presentation",
            "description": (
                "Create a downloadable PPTX presentation. Use this whenever the user asks for slides or a presentation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Output filename ending in .pptx."},
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "slides": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "bullets": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["title", "bullets"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["filename", "title", "slides"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_powerpoint_presentation",
            "description": (
                "Create a revised PPTX from an uploaded PPTX by updating existing slides or appending slides. "
                "First inspect the source presentation and use that exact file_id as source_file_id."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_file_id": {"type": "string"},
                    "filename": {"type": "string", "description": "Output filename ending in .pptx."},
                    "slide_updates": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "slide_number": {"type": "integer", "minimum": 1},
                                "title": {"type": "string"},
                                "bullets": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["slide_number"],
                            "additionalProperties": False,
                        },
                    },
                    "append_slides": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "bullets": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["title", "bullets"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["source_file_id", "filename"],
                "additionalProperties": False,
            },
        },
    },
]


@dataclass(slots=True)
class OfficeToolResult:
    payload: dict[str, Any]
    generated_file: dict[str, object] | None = None
    managed_path: Path | None = None


class OfficeToolService:
    def __init__(
        self,
        db: Session,
        *,
        allowed_source_file_ids: set[str] | list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self.db = db
        # ``None`` keeps direct service use backwards compatible. Agent runs
        # pass an explicit set (including an empty set), which prevents a model
        # from guessing a file ID belonging to another chat.
        if allowed_source_file_ids is None or isinstance(allowed_source_file_ids, set):
            self.allowed_source_file_ids = allowed_source_file_ids
        else:
            self.allowed_source_file_ids = set(allowed_source_file_ids)
        self._handlers: dict[str, Callable[[dict[str, Any]], OfficeToolResult]] = {
            "create_word_document": self._create_word_document,
            "update_word_document": self._update_word_document,
            "create_excel_workbook": self._create_excel_workbook,
            "update_excel_workbook": self._update_excel_workbook,
            "create_powerpoint_presentation": self._create_powerpoint_presentation,
            "update_powerpoint_presentation": self._update_powerpoint_presentation,
        }

    def execute(self, name: str, arguments: dict[str, Any]) -> OfficeToolResult:
        handler = self._handlers.get(name)
        if handler is None:
            raise AppError("OFFICE_TOOL_UNKNOWN", f"Unknown office tool: {name}", status_code=400)
        return handler(arguments)

    def _create_word_document(self, args: dict[str, Any]) -> OfficeToolResult:
        from docx import Document

        document = Document()
        title = _text(args.get("title"))
        if title:
            document.add_heading(title, level=0)
        _append_docx_sections(document, _list(args.get("sections")))
        for table_spec in _list(args.get("tables")):
            if not isinstance(table_spec, dict):
                continue
            table_title = _text(table_spec.get("title"))
            if table_title:
                document.add_heading(table_title, level=2)
            headers = [_cell_text(value) for value in _list(table_spec.get("headers"))]
            rows = [row for row in _list(table_spec.get("rows")) if isinstance(row, list)]
            width = max([len(headers), *(len(row) for row in rows), 1])
            table = document.add_table(rows=1 if headers else 0, cols=width)
            table.style = "Table Grid"
            if headers:
                for index, value in enumerate(headers):
                    table.rows[0].cells[index].text = value
            for row_values in rows:
                cells = table.add_row().cells
                for index, value in enumerate(row_values[:width]):
                    cells[index].text = _cell_text(value)
        return self._save_and_register(
            _filename(args.get("filename"), "绫音文档.docx", ".docx"),
            lambda path: document.save(path),
        )

    def _update_word_document(self, args: dict[str, Any]) -> OfficeToolResult:
        from docx import Document

        source = self._source(args.get("source_file_id"), {"docx"})
        document = Document(source.local_path)
        replacements = [value for value in _list(args.get("replacements")) if isinstance(value, dict)]
        containers = list(document.paragraphs)
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    containers.extend(cell.paragraphs)
        replacement_count = 0
        for paragraph in containers:
            original = paragraph.text
            revised = original
            for replacement in replacements:
                find = _text(replacement.get("find"))
                if find:
                    revised = revised.replace(find, _text(replacement.get("replace")))
            if revised != original:
                _replace_paragraph_text(paragraph, revised)
                replacement_count += 1
        _append_docx_sections(document, _list(args.get("append_sections")))
        result = self._save_and_register(
            _filename(args.get("filename"), "绫音修订文档.docx", ".docx"),
            lambda path: document.save(path),
        )
        result.payload["revised_paragraphs"] = replacement_count
        return result

    def _create_excel_workbook(self, args: dict[str, Any]) -> OfficeToolResult:
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.remove(workbook.active)
        sheets = [value for value in _list(args.get("sheets")) if isinstance(value, dict)]
        if not sheets:
            sheets = [{"name": "Sheet1", "rows": []}]
        used_names: set[str] = set()
        for index, sheet_spec in enumerate(sheets, start=1):
            name = _unique_sheet_name(_text(sheet_spec.get("name")) or f"Sheet{index}", used_names)
            sheet = workbook.create_sheet(name)
            for row in _list(sheet_spec.get("rows")):
                if isinstance(row, list):
                    sheet.append([_excel_value(value) for value in row])
            freeze = _text(sheet_spec.get("freeze_panes"))
            if freeze and _is_cell_reference(freeze):
                sheet.freeze_panes = freeze.upper()
            _format_worksheet(sheet)
        return self._save_and_register(
            _filename(args.get("filename"), "绫音表格.xlsx", ".xlsx"),
            lambda path: workbook.save(path),
        )

    def _update_excel_workbook(self, args: dict[str, Any]) -> OfficeToolResult:
        from openpyxl import load_workbook

        source = self._source(args.get("source_file_id"), {"xlsx"})
        workbook = load_workbook(source.local_path)
        change_count = 0
        for change in _list(args.get("changes")):
            if not isinstance(change, dict):
                continue
            sheet_name = _text(change.get("sheet"))
            cell = _text(change.get("cell")).upper()
            if sheet_name not in workbook.sheetnames:
                raise AppError("OFFICE_SHEET_NOT_FOUND", f"Worksheet was not found: {sheet_name}", status_code=400)
            if not _is_cell_reference(cell):
                raise AppError("OFFICE_CELL_INVALID", f"Invalid cell reference: {cell}", status_code=400)
            workbook[sheet_name][cell] = _excel_value(change.get("value"))
            change_count += 1
        appended_count = 0
        for append_spec in _list(args.get("append_rows")):
            if not isinstance(append_spec, dict):
                continue
            sheet_name = _text(append_spec.get("sheet"))
            if sheet_name not in workbook.sheetnames:
                raise AppError("OFFICE_SHEET_NOT_FOUND", f"Worksheet was not found: {sheet_name}", status_code=400)
            sheet = workbook[sheet_name]
            for row in _list(append_spec.get("rows")):
                if isinstance(row, list):
                    sheet.append([_excel_value(value) for value in row])
                    appended_count += 1
            _format_worksheet(sheet)
        result = self._save_and_register(
            _filename(args.get("filename"), "绫音修订表格.xlsx", ".xlsx"),
            lambda path: workbook.save(path),
        )
        result.payload.update({"changed_cells": change_count, "appended_rows": appended_count})
        return result

    def _create_powerpoint_presentation(self, args: dict[str, Any]) -> OfficeToolResult:
        from pptx import Presentation

        presentation = Presentation()
        title_slide = presentation.slides.add_slide(presentation.slide_layouts[0])
        if title_slide.shapes.title is not None:
            title_slide.shapes.title.text = _text(args.get("title")) or "绫音演示文稿"
        if len(title_slide.placeholders) > 1:
            title_slide.placeholders[1].text = _text(args.get("subtitle"))
        for slide_spec in _list(args.get("slides")):
            if isinstance(slide_spec, dict):
                _append_pptx_slide(presentation, slide_spec)
        return self._save_and_register(
            _filename(args.get("filename"), "绫音演示文稿.pptx", ".pptx"),
            lambda path: presentation.save(path),
        )

    def _update_powerpoint_presentation(self, args: dict[str, Any]) -> OfficeToolResult:
        from pptx import Presentation

        source = self._source(args.get("source_file_id"), {"pptx"})
        presentation = Presentation(source.local_path)
        updated = 0
        for update in _list(args.get("slide_updates")):
            if not isinstance(update, dict):
                continue
            try:
                slide_number = int(update.get("slide_number"))
            except (TypeError, ValueError):
                raise AppError("OFFICE_SLIDE_INVALID", "slide_number must be an integer.", status_code=400)
            if slide_number < 1 or slide_number > len(presentation.slides):
                raise AppError(
                    "OFFICE_SLIDE_NOT_FOUND",
                    f"Slide was not found: {slide_number}",
                    status_code=400,
                )
            slide = presentation.slides[slide_number - 1]
            if "title" in update and slide.shapes.title is not None:
                slide.shapes.title.text = _text(update.get("title"))
            if "bullets" in update:
                _set_slide_bullets(slide, [_text(value) for value in _list(update.get("bullets"))])
            updated += 1
        appended = 0
        for slide_spec in _list(args.get("append_slides")):
            if isinstance(slide_spec, dict):
                _append_pptx_slide(presentation, slide_spec)
                appended += 1
        result = self._save_and_register(
            _filename(args.get("filename"), "绫音修订演示文稿.pptx", ".pptx"),
            lambda path: presentation.save(path),
        )
        result.payload.update({"updated_slides": updated, "appended_slides": appended})
        return result

    def _source(self, file_id: object, extensions: set[str]) -> UploadedFile:
        value = _text(file_id)
        if self.allowed_source_file_ids is not None and value not in self.allowed_source_file_ids:
            raise AppError(
                "OFFICE_SOURCE_FILE_FORBIDDEN",
                "The source file is not attached to this chat.",
                status_code=403,
            )
        uploaded = get_uploaded_file(self.db, value)
        if uploaded.extension.lower() not in extensions or not Path(uploaded.local_path).is_file():
            raise AppError(
                FILE_TYPE_NOT_SUPPORTED,
                f"Uploaded file must be one of: {', '.join(sorted(extensions))}",
                status_code=415,
            )
        return uploaded

    def _save_and_register(
        self,
        filename: str,
        save: Callable[[Path], None],
    ) -> OfficeToolResult:
        with tempfile.TemporaryDirectory(prefix="lingyin-office-") as temp_dir:
            output = Path(temp_dir) / filename
            save(output)
            uploaded = register_generated_file(self.db, output, original_filename=filename)
        if self.allowed_source_file_ids is not None:
            self.allowed_source_file_ids.add(uploaded.id)
        generated = generated_file_payload(uploaded)
        return OfficeToolResult(
            payload={
                "ok": True,
                "message": f"Created {filename}",
                "file": generated,
            },
            generated_file=generated,
            managed_path=Path(uploaded.local_path),
        )


def serialize_tool_result(result: OfficeToolResult) -> str:
    return json.dumps(result.payload, ensure_ascii=False)


def _append_docx_sections(document: Any, values: list[Any]) -> None:
    for value in values:
        if not isinstance(value, dict):
            continue
        heading = _text(value.get("heading"))
        if heading:
            try:
                level = max(1, min(3, int(value.get("level") or 1)))
            except (TypeError, ValueError):
                level = 1
            document.add_heading(heading, level=level)
        for paragraph in _list(value.get("paragraphs")):
            text = _text(paragraph)
            if text:
                document.add_paragraph(text)
        for bullet in _list(value.get("bullets")):
            text = _text(bullet)
            if text:
                document.add_paragraph(text, style="List Bullet")


def _replace_paragraph_text(paragraph: Any, value: str) -> None:
    if paragraph.runs:
        paragraph.runs[0].text = value
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(value)


def _format_worksheet(sheet: Any) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    if sheet.max_row >= 1:
        fill = PatternFill("solid", fgColor="DCEBFF")
        for cell in sheet[1]:
            if cell.value is not None:
                cell.font = Font(bold=True)
                cell.fill = fill
                cell.alignment = Alignment(horizontal="center")
    for column in range(1, min(sheet.max_column, 80) + 1):
        max_length = 0
        for row in range(1, min(sheet.max_row, 2000) + 1):
            value = sheet.cell(row=row, column=column).value
            if value is not None:
                max_length = max(max_length, len(str(value)))
        sheet.column_dimensions[get_column_letter(column)].width = min(max(max_length + 2, 8), 50)


def _append_pptx_slide(presentation: Any, value: dict[str, Any]) -> None:
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    if slide.shapes.title is not None:
        slide.shapes.title.text = _text(value.get("title"))
    _set_slide_bullets(slide, [_text(item) for item in _list(value.get("bullets"))])


def _set_slide_bullets(slide: Any, bullets: list[str]) -> None:
    body = None
    for shape in slide.placeholders:
        if shape == slide.shapes.title:
            continue
        if getattr(shape, "has_text_frame", False):
            body = shape
            break
    if body is None:
        for shape in slide.shapes:
            if shape != slide.shapes.title and getattr(shape, "has_text_frame", False):
                body = shape
                break
    if body is None:
        return
    frame = body.text_frame
    frame.clear()
    clean = [value for value in bullets if value]
    for index, value in enumerate(clean):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = value
        paragraph.level = 0


def _filename(value: object, fallback: str, extension: str) -> str:
    candidate = Path(_text(value).replace("\\", "/")).name.strip() or fallback
    candidate = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", candidate)[:180].strip(" .")
    if not candidate.lower().endswith(extension):
        candidate += extension
    return candidate or fallback


def _unique_sheet_name(value: str, used: set[str]) -> str:
    base = re.sub(r"[\\/*?:\[\]]", "_", value).strip()[:31] or "Sheet"
    name = base
    suffix = 2
    while name.lower() in used:
        tail = f"_{suffix}"
        name = base[: 31 - len(tail)] + tail
        suffix += 1
    used.add(name.lower())
    return name


def _is_cell_reference(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", value.upper()))


def _excel_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return json.dumps(value, ensure_ascii=False)


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []
