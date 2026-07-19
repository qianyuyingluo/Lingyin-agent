from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_session
from app.core.errors import CHAT_RUNNING, MODEL_CAPABILITY_MISMATCH, PROVIDER_STREAM_ERROR, AppError
from app.db.models import Chat, Message, ModelProfile, UploadedFile, now_utc
from app.db.session import SessionLocal
from app.services.direct_file_context import build_direct_file_context
from app.services.message_builder import MessageBuilder
from app.services.model_service import get_model_profile, system_prompt_messages
from app.services.office_agent_orchestrator import OfficeAgentOrchestrator
from app.services.run_manager import run_manager


router = APIRouter(prefix="/api/runs", tags=["office-agent-runs"])
SAVE_INTERVAL_SECONDS = 0.35


class StartOfficeRunRequest(BaseModel):
    chat_id: str | None = None
    model_profile_id: str | None = None
    message: str = ""
    image_file_ids: list[str] = Field(default_factory=list)
    file_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_input(self) -> "StartOfficeRunRequest":
        if not self.message.strip() and not self.image_file_ids and not self.file_ids:
            raise ValueError("message or attachment is required")
        return self


@router.post("/chat")
async def start_office_run(
    body: StartOfficeRunRequest,
    db: Session = Depends(get_session),
) -> dict[str, Any]:
    profile = _get_streaming_profile(db, body.model_profile_id)
    if body.file_ids and not profile.supports_tools:
        raise AppError(
            MODEL_CAPABILITY_MISMATCH,
            "The selected model must support tool calling to inspect attached documents.",
            status_code=400,
        )
    chat = _get_or_create_chat(db, body.chat_id, profile, body.message or "新办公任务")
    _ensure_chat_can_start(db, chat.id)
    history = [*system_prompt_messages(profile), *_load_done_history(db, chat.id)]
    attachment_ids = _ordered_ids(body.file_ids, body.image_file_ids)
    user_message = _create_message(
        db,
        chat.id,
        "user",
        body.message,
        "done",
        profile.id,
        _attachment_metadata(db, attachment_ids),
    )
    assistant_message = _create_message(
        db,
        chat.id,
        "assistant",
        "",
        "streaming",
        profile.id,
        None,
    )
    db.commit()
    db.refresh(user_message)
    db.refresh(assistant_message)
    db.refresh(chat)

    run_manager.start(
        message_id=assistant_message.id,
        chat_id=chat.id,
        runner=lambda: _run_office_background(
            assistant_message_id=assistant_message.id,
            chat_id=chat.id,
            model_profile_id=profile.id,
            history=history,
            user_text=body.message,
            image_file_ids=body.image_file_ids,
            file_ids=body.file_ids,
        ),
    )
    return {
        "chat_id": chat.id,
        "chat": _serialize_chat(chat),
        "user_message": _serialize_message(user_message),
        "assistant_message": _serialize_message(assistant_message),
    }


@router.get("/messages/{message_id}/stream")
async def stream_office_run(message_id: str) -> StreamingResponse:
    return StreamingResponse(
        run_manager.subscribe(message_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _run_office_background(
    *,
    assistant_message_id: str,
    chat_id: str,
    model_profile_id: str,
    history: list[dict[str, Any]],
    user_text: str,
    image_file_ids: list[str],
    file_ids: list[str],
) -> None:
    content = ""
    metadata: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    last_save = 0.0
    try:
        with SessionLocal() as db:
            profile = get_model_profile(db, model_profile_id)
            context = build_direct_file_context(
                db,
                chat_id=chat_id,
                current_file_ids=file_ids,
            )
            if context.files:
                review_status = {
                    "status": "review",
                    "detail": "正在准备附件清单",
                    "callCount": 0,
                    "toolCalls": [],
                }
                # The background task can publish this event before the browser has
                # opened its SSE subscription. Persist the same state in the message
                # snapshot so a late subscriber can still restore the review action.
                metadata = {
                    "fileContext": context.to_metadata(),
                    "officeAgent": review_status,
                }
                _finish_message(db, assistant_message_id, chat_id, content, "streaming", metadata, None)
                db.commit()
                await run_manager.publish(
                    assistant_message_id,
                    "agent_status",
                    {
                        "officeAgent": review_status,
                        "message_id": assistant_message_id,
                        "chat_id": chat_id,
                    },
                )
            provider_messages = MessageBuilder(db).build_messages(
                history=history,
                user_text=user_text,
                image_file_ids=image_file_ids,
                # This is a metadata-only manifest. Document bytes/text are
                # available to the model only through inspect_document.
                file_summaries=[context.model_context] if context.has_context else [],
                supports_vision=profile.supports_vision,
            )
            orchestrator = OfficeAgentOrchestrator(
                db,
                profile=profile,
                assistant_message_id=assistant_message_id,
                chat_id=chat_id,
                metadata=metadata,
                allowed_file_ids=context.file_ids,
            )
            try:
                async for event in orchestrator.stream(messages=provider_messages):
                    metadata = orchestrator.metadata
                    if event.event == "delta":
                        content += str(event.data.get("text", ""))
                        last_save = _persist_streaming_message(
                            db,
                            assistant_message_id,
                            chat_id,
                            content,
                            metadata,
                            last_save,
                        )
                    elif event.event == "usage":
                        usage = orchestrator.usage
                    await run_manager.publish(assistant_message_id, event.event, event.data)
            finally:
                close_orchestrator = getattr(orchestrator, "close", None)
                if callable(close_orchestrator):
                    close_orchestrator()
                metadata = orchestrator.metadata

            metadata = orchestrator.metadata
            usage = orchestrator.usage
            _finish_message(db, assistant_message_id, chat_id, content, "done", metadata, usage)
            db.commit()
        await run_manager.finish(
            assistant_message_id,
            {"ok": True, "chat_id": chat_id, "message_id": assistant_message_id},
        )
    except AppError as exc:
        await _fail_message(assistant_message_id, chat_id, exc.to_payload())
    except Exception as exc:
        error = AppError(
            PROVIDER_STREAM_ERROR,
            "Unexpected office agent error.",
            status_code=502,
            details={"type": exc.__class__.__name__},
        )
        await _fail_message(assistant_message_id, chat_id, error.to_payload())


async def _fail_message(message_id: str, chat_id: str, payload: dict[str, Any]) -> None:
    message = str(payload.get("message") or "Office run failed.")
    with SessionLocal() as db:
        existing = db.get(Message, message_id)
        metadata = _metadata(existing.metadata_json) if existing is not None else None
        if metadata is None:
            metadata = {}
        metadata["officeAgent"] = {"status": "failed", "detail": message}
        _finish_message(db, message_id, chat_id, message, "error", metadata, None)
        db.commit()
    await run_manager.fail(message_id, payload)


def _get_streaming_profile(db: Session, profile_id: str | None) -> ModelProfile:
    profile = get_model_profile(db, profile_id)
    if not profile.supports_stream:
        raise AppError(
            MODEL_CAPABILITY_MISMATCH,
            "The selected model profile must support streaming.",
            status_code=400,
        )
    return profile


def _get_or_create_chat(
    db: Session,
    chat_id: str | None,
    profile: ModelProfile,
    title_source: str,
) -> Chat:
    if chat_id:
        chat = db.get(Chat, chat_id)
        if chat is None:
            raise AppError("CHAT_NOT_FOUND", "Chat was not found.", status_code=404)
        chat.model_profile_id = profile.id
        return chat
    chat = Chat(title=(title_source.strip() or "新办公任务")[:80], model_profile_id=profile.id)
    db.add(chat)
    db.flush()
    return chat


def _ensure_chat_can_start(db: Session, chat_id: str) -> None:
    running = run_manager.is_chat_running(chat_id) or bool(
        db.scalar(
            select(func.count()).select_from(Message).where(
                Message.chat_id == chat_id,
                Message.status == "streaming",
            )
        )
    )
    if running:
        raise AppError(CHAT_RUNNING, "This chat already has a running response.", status_code=409)


def _load_done_history(db: Session, chat_id: str) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(Message)
            .where(Message.chat_id == chat_id, Message.status == "done")
            .order_by(Message.created_at)
        ).all()
    )
    return [
        {"role": row.role, "content": row.content}
        for row in rows
        if row.role in {"system", "user", "assistant"}
    ]


def _create_message(
    db: Session,
    chat_id: str,
    role: str,
    content: str,
    status: str,
    profile_id: str | None,
    metadata: dict[str, Any] | None,
) -> Message:
    chat = db.get(Chat, chat_id)
    if chat is not None:
        chat.updated_at = now_utc()
    message = Message(
        chat_id=chat_id,
        role=role,
        content=content,
        status=status,
        model_profile_id=profile_id,
        message_type="text",
        metadata_json=json.dumps(metadata, ensure_ascii=False) if metadata else None,
    )
    db.add(message)
    db.flush()
    return message


def _persist_streaming_message(
    db: Session,
    message_id: str,
    chat_id: str,
    content: str,
    metadata: dict[str, Any] | None,
    last_save: float,
) -> float:
    now = time.monotonic()
    if now - last_save < SAVE_INTERVAL_SECONDS:
        return last_save
    _finish_message(db, message_id, chat_id, content, "streaming", metadata, None)
    db.commit()
    return now


def _finish_message(
    db: Session,
    message_id: str,
    chat_id: str,
    content: str,
    status: str,
    metadata: dict[str, Any] | None,
    usage: dict[str, Any] | None,
) -> None:
    message = db.get(Message, message_id)
    if message is None:
        return
    message.content = content
    message.status = status
    message.metadata_json = json.dumps(metadata, ensure_ascii=False) if metadata else None
    message.token_usage_json = json.dumps(usage, ensure_ascii=False) if usage else None
    chat = db.get(Chat, chat_id)
    if chat is not None:
        chat.updated_at = now_utc()


def _attachment_metadata(db: Session, file_ids: list[str]) -> dict[str, Any] | None:
    attachments: list[dict[str, Any]] = []
    for file_id in file_ids:
        uploaded = db.get(UploadedFile, file_id)
        if uploaded is not None:
            attachments.append(
                {
                    "fileId": uploaded.id,
                    "name": uploaded.original_filename,
                    "size": uploaded.size,
                    "type": uploaded.mime_type,
                }
            )
    return {"attachments": attachments} if attachments else None


def _ordered_ids(*groups: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for value in group:
            if value not in seen:
                seen.add(value)
                result.append(value)
    return result


def _metadata(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _serialize_message(message: Message) -> dict[str, Any]:
    return {
        "id": message.id,
        "chat_id": message.chat_id,
        "role": message.role,
        "content": message.content,
        "status": message.status,
        "type": message.message_type,
        "metadata": _metadata(message.metadata_json),
        "model_profile_id": message.model_profile_id,
        "created_at": message.created_at,
    }


def _serialize_chat(chat: Chat) -> dict[str, Any]:
    return {
        "id": chat.id,
        "title": chat.title,
        "created_at": chat.created_at,
        "updated_at": chat.updated_at,
        "model_profile_id": chat.model_profile_id,
    }
