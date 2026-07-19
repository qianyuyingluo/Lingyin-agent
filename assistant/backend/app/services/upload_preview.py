from __future__ import annotations

from app.core.config import get_settings
from app.db.models import UploadedFile
from app.parsers.local_parser import parse_uploaded_file


def build_upload_summary(uploaded: UploadedFile) -> str:
    result = parse_uploaded_file(uploaded)
    header = [
        f"File: {result.filename}",
        f"File ID: {result.file_id}",
        f"Kind: {result.file_type}",
        f"MIME: {result.mime_type}",
        f"Size: {result.size} bytes",
        "",
        "Extracted preview:",
    ]
    body = result.text or f"Content extraction failed: {result.error or 'empty content'}"
    summary = "\n".join([*header, body])
    limit = get_settings().upload_preview_chars
    if len(summary) <= limit:
        return summary
    return summary[:limit].rstrip() + "\n\n[Preview truncated.]"
