from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.services.file_service import collect_chat_file_ids, get_uploaded_file


@dataclass(slots=True)
class DirectFileContext:
    """A lightweight attachment manifest passed to the model.

    The historical name is kept because both the dedicated office API and the
    compatibility chat API import it.  Unlike the previous implementation,
    ``model_context`` never contains extracted document text.  The model must
    explicitly call the document inspection tools before it can read a file.
    """

    model_context: str = ""
    files: list[dict[str, Any]] = field(default_factory=list)

    @property
    def has_context(self) -> bool:
        return bool(self.files)

    @property
    def file_ids(self) -> list[str]:
        return [str(item["fileId"]) for item in self.files]

    def to_metadata(self) -> dict[str, Any]:
        return {
            "status": "available" if self.files else "skipped",
            "mode": "tool",
            "contentIncluded": False,
            "files": self.files,
        }


def build_direct_file_context(
    db: Session,
    *,
    chat_id: str | None,
    current_file_ids: list[str],
    include_chat_files: bool = True,
) -> DirectFileContext:
    """Build an attachment manifest without opening or parsing the files."""

    ordered_ids = list(current_file_ids)
    if include_chat_files and chat_id:
        ordered_ids = collect_chat_file_ids(
            db,
            chat_id,
            current_file_ids=current_file_ids,
            include_generated=True,
        )

    metadata: list[dict[str, Any]] = []
    for file_id in ordered_ids:
        uploaded = get_uploaded_file(db, file_id)
        if uploaded.file_type == "image":
            # Images continue to use the provider's vision-input path.
            continue
        metadata.append(
            {
                "fileId": uploaded.id,
                "name": uploaded.original_filename,
                "fileType": uploaded.file_type,
                "extension": uploaded.extension.lower(),
                "mimeType": uploaded.mime_type,
                "size": uploaded.size,
            }
        )

    if not metadata:
        return DirectFileContext()

    lines = [
        "Available user attachments (content is not included):",
        "Call inspect_document with an exact file_id before answering from or editing a file.",
    ]
    for item in metadata:
        lines.append(
            "- file_id={file_id}; filename={filename}; extension={extension}; "
            "type={file_type}; size_bytes={size}".format(
                file_id=item["fileId"],
                filename=json.dumps(item["name"], ensure_ascii=False),
                extension=item["extension"],
                file_type=item["fileType"],
                size=item["size"],
            )
        )
    return DirectFileContext(model_context="\n".join(lines), files=metadata)


# Clearer public name for new code while retaining compatibility with imports
# introduced by the first office-agent implementation.
build_attachment_manifest = build_direct_file_context
