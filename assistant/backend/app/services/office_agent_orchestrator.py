from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.adapters.base import ToolCall
from app.adapters.registry import get_adapter_for_profile
from app.core.config import get_settings
from app.core.errors import PROVIDER_STREAM_ERROR, AppError
from app.db.models import Message, ModelProfile
from app.services.document_tools import (
    DOCUMENT_AGENT_TOOLS,
    DocumentToolService,
    serialize_document_tool_result,
)
from app.services.office_tools import (
    OFFICE_AGENT_TOOLS,
    OfficeToolService,
    serialize_tool_result,
)
from app.services.office_prompt import DEFAULT_OFFICE_SYSTEM_PROMPT, resolve_office_system_prompt
from app.services.file_service import generated_file_payload, register_generated_file
from app.services.python_sandbox import (
    PythonSandboxService,
    PythonSandboxWorkspace,
    sandbox_ready,
)
from app.services.tool_definitions import EXECUTE_PYTHON_TOOL


AGENT_TOOLS = [*DOCUMENT_AGENT_TOOLS, *OFFICE_AGENT_TOOLS]
DOCUMENT_TOOL_NAMES = {
    str(tool["function"]["name"])
    for tool in DOCUMENT_AGENT_TOOLS
}
UPDATE_TOOL_NAMES = {
    "update_word_document",
    "update_excel_workbook",
    "update_powerpoint_presentation",
}
PYTHON_TOOL_NAME = "execute_python"


OFFICE_AGENT_SYSTEM_PROMPT = DEFAULT_OFFICE_SYSTEM_PROMPT


@dataclass(slots=True)
class OfficeAgentEvent:
    event: str
    data: dict[str, Any]


class OfficeAgentOrchestrator:
    def __init__(
        self,
        db: Session,
        *,
        profile: ModelProfile,
        assistant_message_id: str,
        chat_id: str,
        metadata: dict[str, Any] | None = None,
        allowed_file_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    ) -> None:
        self.db = db
        self.profile = profile
        self.assistant_message_id = assistant_message_id
        self.chat_id = chat_id
        self.metadata = dict(metadata or {})
        self.usage: dict[str, Any] | None = None
        self.call_count = 0
        self.generated_files: list[dict[str, object]] = []
        self.allowed_file_ids = list(dict.fromkeys(str(value) for value in (allowed_file_ids or []) if value))
        self._initial_file_ids = set(self.allowed_file_ids)
        self._inspected_file_ids: set[str] = set()
        self.tool_trace: list[dict[str, Any]] = []
        self._python_workspace: PythonSandboxWorkspace | None = None
        self._python_call_count = 0
        self._last_python_ok = False
        self._python_outputs_registered = False

    async def stream(
        self,
        *,
        messages: list[dict[str, Any]],
    ) -> AsyncIterator[OfficeAgentEvent]:
        adapter = get_adapter_for_profile(self.profile)
        provider_messages = _inject_system_message(
            messages,
            resolve_office_system_prompt(self.profile.office_system_prompt),
            before_existing=True,
        )
        supports_tools = bool(getattr(self.profile, "supports_tools", True))

        yield self._status_event("running", detail="正在理解任务")
        if not supports_tools:
            async for provider_event in adapter.stream_chat(
                model=self.profile.model_name or "",
                messages=provider_messages,
            ):
                if provider_event.event == "delta":
                    yield self._text_event(str(provider_event.data))
                elif provider_event.event == "usage" and isinstance(provider_event.data, dict):
                    self.usage = _merge_usage(self.usage, provider_event.data)
                    yield self._usage_event()
            yield self._status_event("done", detail="回复完成")
            return

        allowed_file_ids = set(self.allowed_file_ids)
        document_service = DocumentToolService(self.db, allowed_file_ids=allowed_file_ids)
        office_service = OfficeToolService(self.db, allowed_source_file_ids=allowed_file_ids)
        tools = list(AGENT_TOOLS)
        if sandbox_ready():
            try:
                self._python_workspace = PythonSandboxService(self.db).create_workspace(
                    message_id=self.assistant_message_id,
                    chat_id=self.chat_id,
                    current_file_ids=self.allowed_file_ids,
                )
            except AppError as exc:
                self.metadata["pythonSandbox"] = {
                    "status": "unavailable",
                    "callCount": 0,
                    "error": exc.message,
                }
        if self._python_workspace is not None:
            tools.append(EXECUTE_PYTHON_TOOL)
            provider_messages = _inject_system_message(
                provider_messages,
                self._python_workspace.prompt_context,
            )
        else:
            provider_messages = _inject_system_message(
                provider_messages,
                "Restricted Python execution is unavailable in this runtime. Do not claim that "
                "Python ran or that analysis files were generated.",
            )
        while True:
            calls_by_index: dict[int, dict[str, str]] = {}
            turn_content = ""
            finish_reason: str | None = None
            async for provider_event in adapter.stream_chat(
                model=self.profile.model_name or "",
                messages=provider_messages,
                tools=tools,
                tool_choice="auto",
            ):
                if provider_event.event == "delta":
                    text = str(provider_event.data)
                    turn_content += text
                    yield self._text_event(text)
                elif provider_event.event == "usage" and isinstance(provider_event.data, dict):
                    self.usage = _merge_usage(self.usage, provider_event.data)
                    yield self._usage_event()
                elif provider_event.event == "tool_call_delta" and isinstance(provider_event.data, dict):
                    _merge_tool_call_delta(calls_by_index, provider_event.data)
                elif provider_event.event == "finish_reason":
                    finish_reason = str(provider_event.data)

            tool_calls = _materialize_tool_calls(calls_by_index, self.call_count)
            if not tool_calls:
                if finish_reason == "tool_calls":
                    raise AppError(
                        PROVIDER_STREAM_ERROR,
                        "Model returned an incomplete office tool call.",
                        status_code=502,
                    )
                generated_before = len(self.generated_files)
                if self._python_call_count:
                    self._register_python_outputs()
                    self._set_python_metadata(
                        "done" if self._last_python_ok else "error",
                        error=None if self._last_python_ok else "The final Python execution failed.",
                    )
                    self._persist_metadata()
                    self.db.commit()
                if len(self.generated_files) > generated_before:
                    yield self._generated_files_event()
                self._cleanup_python_workspace()
                yield self._status_event("done", detail="任务完成")
                return

            provider_messages.append(
                {
                    "role": "assistant",
                    "content": turn_content or None,
                    "tool_calls": [call.to_openai_dict() for call in tool_calls],
                }
            )
            for call in tool_calls:
                self.call_count += 1
                if self.call_count > get_settings().office_max_tool_calls:
                    raise AppError(
                        "OFFICE_TOOL_LIMIT",
                        f"Office task exceeded {get_settings().office_max_tool_calls} tool calls.",
                        status_code=400,
                    )
                trace = {
                    "sequence": self.call_count,
                    "name": call.name,
                    "status": "running",
                    "ok": None,
                }
                self.tool_trace.append(trace)
                yield self._status_event(
                    "running",
                    detail=_tool_label(call.name),
                    tool_name=call.name,
                )
                result_payload: str
                managed_path: Path | None = None
                try:
                    arguments = _parse_arguments(call)
                    source_file_id = _tool_file_id(call.name, arguments)
                    if source_file_id:
                        trace["fileId"] = source_file_id
                    self._require_inspected_source(call.name, source_file_id)

                    event_payload: dict[str, Any]
                    generated_file: dict[str, object] | None = None
                    call_ok = True
                    if call.name in DOCUMENT_TOOL_NAMES:
                        result = document_service.execute(call.name, arguments)
                        result_payload = serialize_document_tool_result(result)
                        event_payload = result.payload
                        managed_path = result.managed_path
                        generated_file = result.generated_file
                        if call.name == "inspect_document" and source_file_id:
                            inspection_mode = str(arguments.get("mode") or "").lower()
                            trace["mode"] = inspection_mode
                            if inspection_mode == "content":
                                self._inspected_file_ids.add(source_file_id)
                    elif call.name == PYTHON_TOOL_NAME:
                        event_payload = await self._execute_python_call(arguments)
                        call_ok = bool(event_payload.get("ok"))
                        result_payload = json.dumps(event_payload, ensure_ascii=False)
                        self._last_python_ok = call_ok
                        self._set_python_metadata(
                            "running" if call_ok else "error",
                            error=_python_error_message(event_payload) if not call_ok else None,
                        )
                    else:
                        result = office_service.execute(call.name, arguments)
                        result_payload = serialize_tool_result(result)
                        event_payload = result.payload
                        managed_path = result.managed_path
                        generated_file = result.generated_file
                    if generated_file is not None:
                        self.generated_files.append(generated_file)
                        self.metadata["generatedFiles"] = list(self.generated_files)
                        generated_id = str(generated_file.get("fileId") or "")
                        if generated_id:
                            document_service.allow_file(generated_id)
                    trace.update(
                        {
                            "status": "succeeded" if call_ok else "failed",
                            "ok": call_ok,
                        }
                    )
                    if not call_ok:
                        trace["errorCode"] = "PYTHON_EXECUTION_FAILED"
                    self._set_agent_metadata(
                        "running",
                        detail=_tool_label(call.name),
                        tool_name=call.name,
                    )
                    self._persist_metadata()
                    self.db.commit()
                    yield self._tool_event(call.name, call_ok, event_payload, self.call_count)
                    if generated_file is not None:
                        yield self._generated_files_event()
                except AppError as exc:
                    self.db.rollback()
                    if managed_path is not None:
                        managed_path.unlink(missing_ok=True)
                    trace.update({"status": "failed", "ok": False, "errorCode": exc.code})
                    self._set_agent_metadata(
                        "running",
                        detail=_tool_label(call.name),
                        tool_name=call.name,
                    )
                    self._persist_metadata()
                    self.db.commit()
                    result_payload = json.dumps(
                        {"ok": False, "error": exc.message, "code": exc.code},
                        ensure_ascii=False,
                    )
                    yield self._tool_event(call.name, False, exc.to_payload(), self.call_count)
                except Exception as exc:
                    self.db.rollback()
                    if managed_path is not None:
                        managed_path.unlink(missing_ok=True)
                    trace.update(
                        {
                            "status": "failed",
                            "ok": False,
                            "errorCode": "OFFICE_TOOL_UNEXPECTED",
                        }
                    )
                    self._set_agent_metadata(
                        "running",
                        detail=_tool_label(call.name),
                        tool_name=call.name,
                    )
                    self._persist_metadata()
                    self.db.commit()
                    result_payload = json.dumps(
                        {
                            "ok": False,
                            "error": "Unexpected office tool failure.",
                            "type": exc.__class__.__name__,
                        },
                        ensure_ascii=False,
                    )
                    yield self._tool_event(
                        call.name,
                        False,
                        {"message": "Unexpected office tool failure.", "type": exc.__class__.__name__},
                        self.call_count,
                    )

                provider_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": result_payload,
                    }
                )

    async def _execute_python_call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._python_call_count += 1
        if self._python_call_count > get_settings().sandbox_max_tool_calls:
            return {
                "ok": False,
                "code": "SANDBOX_TOOL_LIMIT",
                "error": (
                    "Python sandbox exceeded "
                    f"{get_settings().sandbox_max_tool_calls} tool calls."
                ),
            }
        code = arguments.get("code")
        if not isinstance(code, str) or not code.strip():
            return {
                "ok": False,
                "code": "SANDBOX_ARGUMENT_INVALID",
                "error": "execute_python requires a non-empty string 'code' argument.",
            }
        if self._python_workspace is None:
            return {
                "ok": False,
                "code": "SANDBOX_NOT_READY",
                "error": "Restricted Python execution is unavailable in this runtime.",
            }
        try:
            result = await self._python_workspace.execute(code)
            return result.to_tool_payload()
        except AppError as exc:
            return {
                "ok": False,
                "code": exc.code,
                "error": exc.message,
                "details": exc.details,
            }
        except Exception as exc:
            return {
                "ok": False,
                "code": "SANDBOX_EXECUTION_UNEXPECTED",
                "error": "Unexpected Python sandbox failure.",
                "details": {"type": exc.__class__.__name__},
            }

    def _register_python_outputs(self) -> None:
        if self._python_outputs_registered or self._python_workspace is None:
            return
        outputs = self._python_workspace.collect_outputs()
        registered_paths: list[Path] = []
        previous_count = len(self.generated_files)
        previous_metadata_files = self.metadata.get("generatedFiles")
        try:
            for output in outputs:
                uploaded = register_generated_file(
                    self.db,
                    output.path,
                    original_filename=output.name,
                )
                registered_paths.append(Path(uploaded.local_path))
                self.generated_files.append(generated_file_payload(uploaded))
            if self.generated_files:
                self.metadata["generatedFiles"] = list(self.generated_files)
            self._persist_metadata()
            self.db.commit()
            self._python_outputs_registered = True
        except Exception:
            self.db.rollback()
            del self.generated_files[previous_count:]
            if previous_metadata_files is None:
                self.metadata.pop("generatedFiles", None)
            else:
                self.metadata["generatedFiles"] = previous_metadata_files
            for path in registered_paths:
                path.unlink(missing_ok=True)
            raise

    def _set_python_metadata(self, status: str, *, error: str | None = None) -> None:
        value: dict[str, Any] = {
            "status": status,
            "callCount": self._python_call_count,
        }
        if error:
            value["error"] = error
        self.metadata["pythonSandbox"] = value

    def _cleanup_python_workspace(self) -> None:
        if self._python_workspace is None:
            return
        self._python_workspace.cleanup()
        self._python_workspace = None

    def close(self) -> None:
        """Preserve partial Python outputs and always remove the run workspace."""

        if self._python_workspace is None:
            return
        try:
            if self._python_call_count and not self._python_outputs_registered:
                self._register_python_outputs()
                self._set_python_metadata(
                    "error",
                    error="The agent run ended before Python analysis completed.",
                )
                self._persist_metadata()
                self.db.commit()
        except Exception:
            self.db.rollback()
        finally:
            self._cleanup_python_workspace()

    def _require_inspected_source(self, name: str, source_file_id: str | None) -> None:
        if (
            name in UPDATE_TOOL_NAMES
            and source_file_id in self._initial_file_ids
            and source_file_id not in self._inspected_file_ids
        ):
            raise AppError(
                "DOCUMENT_INSPECTION_REQUIRED",
                "Inspect the attached source document before modifying it.",
                status_code=400,
                details={"file_id": source_file_id, "required_tool": "inspect_document"},
            )

    def _persist_metadata(self) -> None:
        message = self.db.get(Message, self.assistant_message_id)
        if message is not None:
            message.metadata_json = json.dumps(self.metadata, ensure_ascii=False)

    def _text_event(self, text: str) -> OfficeAgentEvent:
        return OfficeAgentEvent(
            "delta",
            {"text": text, "message_id": self.assistant_message_id, "chat_id": self.chat_id},
        )

    def _usage_event(self) -> OfficeAgentEvent:
        return OfficeAgentEvent(
            "usage",
            {"usage": self.usage, "message_id": self.assistant_message_id, "chat_id": self.chat_id},
        )

    def _status_event(
        self,
        status: str,
        *,
        detail: str,
        tool_name: str | None = None,
    ) -> OfficeAgentEvent:
        value = self._set_agent_metadata(status, detail=detail, tool_name=tool_name)
        return OfficeAgentEvent(
            "agent_status",
            {
                "officeAgent": value,
                "message_id": self.assistant_message_id,
                "chat_id": self.chat_id,
            },
        )

    def _set_agent_metadata(
        self,
        status: str,
        *,
        detail: str,
        tool_name: str | None = None,
    ) -> dict[str, Any]:
        value: dict[str, Any] = {
            "status": status,
            "detail": detail,
            "callCount": self.call_count,
            "toolCalls": [dict(item) for item in self.tool_trace],
        }
        if tool_name:
            value["toolName"] = tool_name
            value["lastTool"] = tool_name
        self.metadata["officeAgent"] = value
        return value

    def _tool_event(
        self,
        name: str,
        ok: bool,
        payload: dict[str, Any],
        sequence: int,
    ) -> OfficeAgentEvent:
        return OfficeAgentEvent(
            "office_tool",
            {
                "name": name,
                "ok": ok,
                "sequence": sequence,
                "result": payload,
                "message_id": self.assistant_message_id,
                "chat_id": self.chat_id,
            },
        )

    def _generated_files_event(self) -> OfficeAgentEvent:
        return OfficeAgentEvent(
            "generated_files",
            {
                "generatedFiles": self.generated_files,
                "message_id": self.assistant_message_id,
                "chat_id": self.chat_id,
            },
        )


def _inject_system_message(
    messages: list[dict[str, Any]],
    content: str,
    *,
    before_existing: bool = False,
) -> list[dict[str, Any]]:
    result = list(messages)
    index = 0
    if not before_existing:
        while index < len(result) and result[index].get("role") == "system":
            index += 1
    result.insert(index, {"role": "system", "content": content})
    return result


def _parse_arguments(call: ToolCall) -> dict[str, Any]:
    try:
        value = json.loads(call.arguments or "{}")
    except json.JSONDecodeError as exc:
        raise AppError(
            "OFFICE_TOOL_ARGUMENTS_INVALID",
            f"Office tool arguments are not valid JSON: {exc.msg}",
            status_code=400,
        ) from exc
    if not isinstance(value, dict):
        raise AppError(
            "OFFICE_TOOL_ARGUMENTS_INVALID",
            "Office tool arguments must be an object.",
            status_code=400,
        )
    return value


def _tool_file_id(name: str, arguments: dict[str, Any]) -> str | None:
    if name == "inspect_document":
        key = "file_id"
    elif name in UPDATE_TOOL_NAMES:
        key = "source_file_id"
    else:
        key = None
    if key is None:
        return None
    value = str(arguments.get(key) or "").strip()
    return value or None


def _merge_tool_call_delta(calls: dict[int, dict[str, str]], data: dict[str, Any]) -> None:
    try:
        index = int(data.get("index", 0))
    except (TypeError, ValueError):
        index = 0
    current = calls.setdefault(index, {"id": "", "name": "", "arguments": "", "type": "function"})
    for key in ("id", "name", "type"):
        value = data.get(key)
        if value:
            current[key] = str(value)
    arguments = data.get("arguments")
    if arguments:
        current["arguments"] += str(arguments)


def _materialize_tool_calls(calls: dict[int, dict[str, str]], offset: int) -> list[ToolCall]:
    result: list[ToolCall] = []
    for index in sorted(calls):
        item = calls[index]
        if not item.get("name"):
            continue
        result.append(
            ToolCall(
                id=item.get("id") or f"office-call-{offset + index + 1}",
                type=item.get("type") or "function",
                name=item["name"],
                arguments=item.get("arguments") or "{}",
            )
        )
    return result


def _merge_usage(current: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    if not current:
        return dict(incoming)
    merged = dict(current)
    for key, value in incoming.items():
        if isinstance(value, (int, float)) and isinstance(merged.get(key), (int, float)):
            merged[key] = merged[key] + value
        else:
            merged[key] = value
    return merged


def _python_error_message(payload: dict[str, Any]) -> str:
    for key in ("error", "policy_error", "stderr"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:800]
    return "Python execution failed."


def _tool_label(name: str) -> str:
    return {
        "list_attached_documents": "正在查看附件清单",
        "inspect_document": "正在读取指定文档内容",
        "execute_python": "正在分析数据并生成结果",
        "create_word_document": "正在生成 Word 文档",
        "update_word_document": "正在修订 Word 文档",
        "create_excel_workbook": "正在生成 Excel 表格",
        "update_excel_workbook": "正在修改 Excel 表格",
        "create_powerpoint_presentation": "正在生成 PowerPoint",
        "update_powerpoint_presentation": "正在修改 PowerPoint",
    }.get(name, "正在处理办公文件")
