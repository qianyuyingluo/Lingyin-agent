import asyncio
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import _test_environment  # noqa: F401,E402

from app.api import runs
from app.adapters.base import AdapterStreamEvent
from app.core.config import get_settings
from app.core.errors import MODEL_CAPABILITY_MISMATCH, AppError
from app.db.models import Base, Chat, Message, ModelProfile, UploadedFile
from app.parsers.docx_parser import parse_docx
from app.parsers.excel_parser import parse_xlsx
from app.parsers.pptx_parser import parse_pptx
from app.services.direct_file_context import build_direct_file_context
from app.services.document_tools import DocumentToolService
from app.services.file_service import register_generated_file
from app.services.message_builder import MessageBuilder
from app.services.office_agent_orchestrator import OfficeAgentOrchestrator, _inject_system_message
from app.services.office_tools import OfficeToolService
from app.services.run_manager import RunManager


class OfficeToolTests(unittest.TestCase):
    def test_editable_office_prompt_precedes_supplemental_prompt(self) -> None:
        messages = [
            {"role": "system", "content": "Supplemental preference."},
            {"role": "user", "content": "Hello"},
        ]
        injected = _inject_system_message(
            messages,
            "Editable office prompt.",
            before_existing=True,
        )

        self.assertEqual(injected[0]["content"], "Editable office prompt.")
        self.assertEqual(injected[1]["content"], "Supplemental preference.")
        self.assertEqual(injected[2]["role"], "user")

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lingyin-office-tests-"))
        self.settings = get_settings()
        self.original_storage = self.settings.backend_storage_dir
        self.settings.backend_storage_dir = self.temp_dir / "storage"
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.service = OfficeToolService(self.db)

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()
        self.settings.backend_storage_dir = self.original_storage
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_image_attachment_becomes_vision_message_and_requires_capability(self) -> None:
        image_path = self.temp_dir / "sample.png"
        image_path.write_bytes(b"test-image-bytes")
        uploaded = UploadedFile(
            original_filename="sample.png",
            stored_filename="sample.png",
            mime_type="image/png",
            extension="png",
            size=image_path.stat().st_size,
            sha256="0" * 64,
            local_path=str(image_path),
            file_type="image",
        )
        self.db.add(uploaded)
        self.db.commit()

        messages = MessageBuilder(self.db).build_messages(
            history=[],
            user_text="Describe this image.",
            image_file_ids=[uploaded.id],
            supports_vision=True,
        )
        content = messages[0]["content"]
        self.assertEqual(content[0], {"type": "text", "text": "Describe this image."})
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

        with self.assertRaises(AppError) as raised:
            MessageBuilder(self.db).build_messages(
                history=[],
                user_text="Describe this image.",
                image_file_ids=[uploaded.id],
                supports_vision=False,
            )
        self.assertEqual(raised.exception.code, MODEL_CAPABILITY_MISMATCH)

    def test_create_and_update_word_document(self) -> None:
        created = self.service.execute(
            "create_word_document",
            {
                "filename": "meeting-notes.docx",
                "title": "会议纪要",
                "sections": [
                    {"heading": "结论", "paragraphs": ["旧结论"], "bullets": ["事项一"]}
                ],
                "tables": [{"headers": ["负责人", "任务"], "rows": [["绫音", "整理文档"]]}],
            },
        )
        self.db.commit()
        self.assertIsNotNone(created.generated_file)
        created_path = Path(str(created.managed_path))
        self.assertTrue(created_path.is_file())
        self.assertIn("旧结论", parse_docx(created_path))

        updated = self.service.execute(
            "update_word_document",
            {
                "source_file_id": created.generated_file["fileId"],
                "filename": "meeting-notes-revised.docx",
                "replacements": [{"find": "旧结论", "replace": "新结论"}],
                "append_sections": [{"heading": "下一步", "paragraphs": ["发送文件"]}],
            },
        )
        self.db.commit()
        text = parse_docx(Path(str(updated.managed_path)))
        self.assertIn("新结论", text)
        self.assertIn("下一步", text)

    def test_create_and_update_excel_workbook(self) -> None:
        created = self.service.execute(
            "create_excel_workbook",
            {
                "filename": "budget.xlsx",
                "sheets": [
                    {
                        "name": "预算",
                        "rows": [["项目", "金额"], ["办公用品", 100], ["合计", "=SUM(B2:B2)"]],
                        "freeze_panes": "A2",
                    }
                ],
            },
        )
        self.db.commit()
        parsed = parse_xlsx(Path(str(created.managed_path)))
        self.assertIn("预算", parsed)
        self.assertIn("=SUM(B2:B2)", parsed)

        updated = self.service.execute(
            "update_excel_workbook",
            {
                "source_file_id": created.generated_file["fileId"],
                "filename": "budget-revised.xlsx",
                "changes": [{"sheet": "预算", "cell": "B2", "value": 250}],
                "append_rows": [{"sheet": "预算", "rows": [["差旅", 300]]}],
            },
        )
        self.db.commit()
        parsed = parse_xlsx(Path(str(updated.managed_path)))
        self.assertIn("250", parsed)
        self.assertIn("差旅", parsed)

    def test_create_and_update_powerpoint(self) -> None:
        created = self.service.execute(
            "create_powerpoint_presentation",
            {
                "filename": "briefing.pptx",
                "title": "周报",
                "subtitle": "绫音整理",
                "slides": [{"title": "进展", "bullets": ["完成文档", "完成表格"]}],
            },
        )
        self.db.commit()
        parsed = parse_pptx(Path(str(created.managed_path)))
        self.assertIn("周报", parsed)
        self.assertIn("完成文档", parsed)

        updated = self.service.execute(
            "update_powerpoint_presentation",
            {
                "source_file_id": created.generated_file["fileId"],
                "filename": "briefing-revised.pptx",
                "slide_updates": [{"slide_number": 2, "title": "最新进展", "bullets": ["已交付"]}],
                "append_slides": [{"title": "下一步", "bullets": ["继续优化"]}],
            },
        )
        self.db.commit()
        parsed = parse_pptx(Path(str(updated.managed_path)))
        self.assertIn("最新进展", parsed)
        self.assertIn("继续优化", parsed)

    def test_direct_file_context_contains_manifest_but_not_document_text(self) -> None:
        created = self.service.execute(
            "create_word_document",
            {
                "filename": "context.docx",
                "title": "上下文测试",
                "sections": [{"paragraphs": ["只通过本地解析器读取"]}],
            },
        )
        self.db.commit()
        context = build_direct_file_context(
            self.db,
            chat_id=None,
            current_file_ids=[str(created.generated_file["fileId"])],
        )
        self.assertTrue(context.has_context)
        self.assertNotIn("只通过本地解析器读取", context.model_context)
        self.assertIn("content is not included", context.model_context)
        self.assertIn(str(created.generated_file["fileId"]), context.model_context)
        self.assertEqual(context.to_metadata()["mode"], "tool")
        self.assertFalse(context.to_metadata()["contentIncluded"])

    def test_document_tools_list_and_inspect_supported_formats(self) -> None:
        word = self.service.execute(
            "create_word_document",
            {
                "filename": "source.docx",
                "title": "项目计划",
                "sections": [{"paragraphs": ["机密正文只应由 inspect_document 返回"]}],
            },
        )
        excel = self.service.execute(
            "create_excel_workbook",
            {
                "filename": "source.xlsx",
                "sheets": [{"name": "数据", "rows": [["地区", "销售额"], ["华东", 1250]]}],
            },
        )
        powerpoint = self.service.execute(
            "create_powerpoint_presentation",
            {
                "filename": "source.pptx",
                "title": "季度复盘",
                "slides": [{"title": "结论", "bullets": ["增长稳定"]}],
            },
        )

        from pypdf import PdfWriter

        pdf_source = self.temp_dir / "source.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.add_blank_page(width=200, height=200)
        with pdf_source.open("wb") as handle:
            writer.write(handle)
        pdf = register_generated_file(self.db, pdf_source, original_filename="source.pdf")

        extra_files: list[UploadedFile] = []
        for filename, content in {
            "source.csv": "name,value\nalpha,7\nbeta,9\n",
            "source.tsv": "name\tvalue\nalpha\t7\n",
            "source.txt": "A" * 1200,
            "source.md": "# 标题\nMarkdown 正文",
            "source.json": '{"status": "ok", "count": 2}',
        }.items():
            source = self.temp_dir / filename
            source.write_text(content, encoding="utf-8")
            extra_files.append(register_generated_file(self.db, source, original_filename=filename))
        self.db.commit()

        file_ids = [
            str(word.generated_file["fileId"]),
            str(excel.generated_file["fileId"]),
            str(powerpoint.generated_file["fileId"]),
            pdf.id,
            *(uploaded.id for uploaded in extra_files),
        ]
        documents = DocumentToolService(self.db, allowed_file_ids=file_ids)
        listing = documents.execute("list_attached_documents", {})
        self.assertEqual(listing.payload["count"], len(file_ids))
        self.assertFalse(listing.payload["content_included"])
        self.assertNotIn("机密正文", json.dumps(listing.payload, ensure_ascii=False))

        word_content = documents.execute(
            "inspect_document",
            {"file_id": file_ids[0], "mode": "content"},
        ).payload
        self.assertIn("机密正文", word_content["inspection"]["content"])

        excel_overview = documents.execute(
            "inspect_document",
            {"file_id": file_ids[1], "mode": "overview"},
        ).payload
        self.assertEqual(excel_overview["inspection"]["structure"]["sheets"][0]["name"], "数据")
        excel_content = documents.execute(
            "inspect_document",
            {
                "file_id": file_ids[1],
                "mode": "content",
                "sheet_name": "数据",
                "cell_range": "A1:B2",
            },
        ).payload
        self.assertIn("B2=1250", excel_content["inspection"]["content"])

        slide_content = documents.execute(
            "inspect_document",
            {"file_id": file_ids[2], "mode": "content", "slide_start": 2, "slide_end": 2},
        ).payload
        self.assertIn("增长稳定", slide_content["inspection"]["content"])

        pdf_content = documents.execute(
            "inspect_document",
            {"file_id": pdf.id, "mode": "content", "page_start": 1, "page_end": 2},
        ).payload
        self.assertEqual(pdf_content["inspection"]["selection"]["page_end"], 2)

        for uploaded in extra_files:
            inspected = documents.execute(
                "inspect_document",
                {"file_id": uploaded.id, "mode": "content", "max_chars": 500},
            ).payload["inspection"]
            self.assertIn("content", inspected)
        text_inspection = documents.execute(
            "inspect_document",
            {"file_id": extra_files[2].id, "mode": "content", "max_chars": 500},
        ).payload["inspection"]
        self.assertTrue(text_inspection["truncated"])
        self.assertEqual(text_inspection["next_start_char"], 500)

    def test_document_tool_rejects_file_outside_run_manifest(self) -> None:
        source = self.temp_dir / "private.txt"
        source.write_text("not for this chat", encoding="utf-8")
        uploaded = register_generated_file(self.db, source, original_filename="private.txt")
        self.db.commit()
        service = DocumentToolService(self.db, allowed_file_ids=[])
        with self.assertRaisesRegex(Exception, "not attached to this chat"):
            service.execute("inspect_document", {"file_id": uploaded.id, "mode": "content"})


class OfficeOrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lingyin-orchestrator-tests-"))
        self.settings = get_settings()
        self.original_storage = self.settings.backend_storage_dir
        self.settings.backend_storage_dir = self.temp_dir / "storage"
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.profile = ModelProfile(
            name="fake",
            provider="openai_compat",
            model_name="fake-model",
            supports_stream=True,
            supports_tools=True,
        )
        self.chat = Chat(title="office test", model_profile=self.profile)
        self.db.add(self.chat)
        self.db.flush()
        self.message = Message(
            chat_id=self.chat.id,
            role="assistant",
            content="",
            status="streaming",
            model_profile=self.profile,
        )
        self.db.add(self.message)
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()
        self.settings.backend_storage_dir = self.original_storage
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_stream_tool_call_generates_file_then_returns_text(self) -> None:
        arguments = json.dumps(
            {
                "filename": "agent-output.docx",
                "title": "Agent 输出",
                "sections": [{"paragraphs": ["工具调用成功"]}],
            },
            ensure_ascii=False,
        )

        class FakeAdapter:
            def __init__(self) -> None:
                self.turn = 0

            async def stream_chat(self, **_: object):
                self.turn += 1
                if self.turn == 1:
                    yield AdapterStreamEvent(
                        "tool_call_delta",
                        {
                            "index": 0,
                            "id": "call-1",
                            "name": "create_word_document",
                            "arguments": arguments,
                        },
                    )
                    yield AdapterStreamEvent("finish_reason", "tool_calls")
                else:
                    yield AdapterStreamEvent("delta", "文档已生成。")
                    yield AdapterStreamEvent("finish_reason", "stop")

        orchestrator = OfficeAgentOrchestrator(
            self.db,
            profile=self.profile,
            assistant_message_id=self.message.id,
            chat_id=self.chat.id,
        )

        async def collect() -> list[object]:
            with patch(
                "app.services.office_agent_orchestrator.get_adapter_for_profile",
                return_value=FakeAdapter(),
            ):
                return [event async for event in orchestrator.stream(messages=[{"role": "user", "content": "生成文档"}])]

        events = asyncio.run(collect())
        self.assertIn("generated_files", [event.event for event in events])
        self.assertIn("delta", [event.event for event in events])
        self.assertEqual(orchestrator.generated_files[0]["name"], "agent-output.docx")
        generated_id = orchestrator.generated_files[0]["fileId"]
        generated = self.db.get(UploadedFile, generated_id)
        self.assertIsNotNone(generated)
        self.assertTrue(Path(generated.local_path).is_file())

    def test_stream_python_call_registers_image_and_csv_outputs(self) -> None:
        code = """
from pathlib import Path
from PIL import Image

outputs = Path("outputs")
outputs.mkdir(exist_ok=True)
Image.new("RGB", (40, 30), "#7c5cff").save(outputs / "analysis.png")
(outputs / "summary.csv").write_text("metric,value\\ntotal,42\\n", encoding="utf-8")
print("created analysis outputs")
""".strip()
        arguments = json.dumps({"code": code}, ensure_ascii=False)

        class FakeAdapter:
            def __init__(self) -> None:
                self.turn = 0

            async def stream_chat(self, **kwargs: object):
                self.turn += 1
                if self.turn == 1:
                    tool_names = {
                        str(item["function"]["name"])
                        for item in kwargs.get("tools", [])  # type: ignore[union-attr]
                    }
                    self.assert_tool_available = "execute_python" in tool_names
                    yield AdapterStreamEvent(
                        "tool_call_delta",
                        {
                            "index": 0,
                            "id": "python-call-1",
                            "name": "execute_python",
                            "arguments": arguments,
                        },
                    )
                    yield AdapterStreamEvent("finish_reason", "tool_calls")
                else:
                    yield AdapterStreamEvent("delta", "分析图和汇总表已生成。")
                    yield AdapterStreamEvent("finish_reason", "stop")

        adapter = FakeAdapter()
        orchestrator = OfficeAgentOrchestrator(
            self.db,
            profile=self.profile,
            assistant_message_id=self.message.id,
            chat_id=self.chat.id,
        )

        async def collect() -> list[object]:
            with patch(
                "app.services.office_agent_orchestrator.get_adapter_for_profile",
                return_value=adapter,
            ):
                return [
                    event
                    async for event in orchestrator.stream(
                        messages=[{"role": "user", "content": "生成分析图"}]
                    )
                ]

        events = asyncio.run(collect())
        self.assertTrue(adapter.assert_tool_available)
        self.assertIn("generated_files", [event.event for event in events])
        self.assertEqual(
            {item["name"] for item in orchestrator.generated_files},
            {"analysis.png", "summary.csv"},
        )
        self.assertEqual(orchestrator.metadata["pythonSandbox"]["status"], "done")
        self.assertEqual(
            [item["name"] for item in orchestrator.metadata["officeAgent"]["toolCalls"]],
            ["execute_python"],
        )
        for item in orchestrator.generated_files:
            generated = self.db.get(UploadedFile, item["fileId"])
            self.assertIsNotNone(generated)
            self.assertTrue(Path(generated.local_path).is_file())
        self.assertFalse((self.settings.sandbox_runs_dir / self.message.id).exists())

    def test_document_run_rejects_profile_without_tool_support(self) -> None:
        profile = ModelProfile(
            name="no-tools",
            provider="openai_compat",
            model_name="plain-model",
            supports_stream=True,
            supports_tools=False,
        )
        self.db.add(profile)
        self.db.commit()
        request = runs.StartOfficeRunRequest(
            model_profile_id=profile.id,
            message="读取附件",
            file_ids=["attached-file"],
        )
        with self.assertRaisesRegex(Exception, "support tool calling"):
            asyncio.run(runs.start_office_run(request, self.db))

    def test_stream_inspects_attached_document_before_updating_it(self) -> None:
        source = OfficeToolService(self.db).execute(
            "create_word_document",
            {
                "filename": "attached.docx",
                "title": "待修改文档",
                "sections": [{"paragraphs": ["旧状态"]}],
            },
        )
        self.db.commit()
        source_id = str(source.generated_file["fileId"])
        inspect_arguments = json.dumps(
            {"file_id": source_id, "mode": "content"},
            ensure_ascii=False,
        )
        update_arguments = json.dumps(
            {
                "source_file_id": source_id,
                "filename": "attached-revised.docx",
                "replacements": [{"find": "旧状态", "replace": "新状态"}],
            },
            ensure_ascii=False,
        )

        class FakeAdapter:
            def __init__(self) -> None:
                self.turn = 0
                self.message_snapshots: list[list[dict[str, object]]] = []

            async def stream_chat(self, **kwargs: object):
                self.turn += 1
                self.message_snapshots.append(copy.deepcopy(kwargs["messages"]))
                if self.turn == 1:
                    yield AdapterStreamEvent(
                        "tool_call_delta",
                        {
                            "index": 0,
                            "id": "inspect-call",
                            "name": "inspect_document",
                            "arguments": inspect_arguments,
                        },
                    )
                    yield AdapterStreamEvent("finish_reason", "tool_calls")
                elif self.turn == 2:
                    yield AdapterStreamEvent(
                        "tool_call_delta",
                        {
                            "index": 0,
                            "id": "update-call",
                            "name": "update_word_document",
                            "arguments": update_arguments,
                        },
                    )
                    yield AdapterStreamEvent("finish_reason", "tool_calls")
                else:
                    yield AdapterStreamEvent("delta", "已查看并修订文档。")
                    yield AdapterStreamEvent("finish_reason", "stop")

        adapter = FakeAdapter()
        orchestrator = OfficeAgentOrchestrator(
            self.db,
            profile=self.profile,
            assistant_message_id=self.message.id,
            chat_id=self.chat.id,
            allowed_file_ids=[source_id],
        )

        async def collect():
            with patch(
                "app.services.office_agent_orchestrator.get_adapter_for_profile",
                return_value=adapter,
            ):
                return [
                    event
                    async for event in orchestrator.stream(
                        messages=[{"role": "user", "content": "查看后把旧状态改为新状态"}]
                    )
                ]

        events = asyncio.run(collect())
        tool_events = [event for event in events if event.event == "office_tool"]
        self.assertEqual([event.data["name"] for event in tool_events], ["inspect_document", "update_word_document"])
        self.assertEqual([event.data["sequence"] for event in tool_events], [1, 2])
        self.assertTrue(all(event.data["ok"] for event in tool_events))
        self.assertIn("旧状态", adapter.message_snapshots[1][-1]["content"])
        trace = orchestrator.metadata["officeAgent"]["toolCalls"]
        self.assertEqual([item["name"] for item in trace], ["inspect_document", "update_word_document"])
        self.assertEqual([item["status"] for item in trace], ["succeeded", "succeeded"])
        self.assertEqual([item["fileId"] for item in trace], [source_id, source_id])
        generated_id = str(orchestrator.generated_files[0]["fileId"])
        generated = self.db.get(UploadedFile, generated_id)
        self.assertIsNotNone(generated)
        self.assertIn("新状态", parse_docx(Path(generated.local_path)))

        persisted = self.db.get(Message, self.message.id)
        persisted_metadata = json.loads(persisted.metadata_json)
        self.assertEqual(
            [item["name"] for item in persisted_metadata["officeAgent"]["toolCalls"]],
            ["inspect_document", "update_word_document"],
        )

    def test_update_of_attachment_is_rejected_until_inspected(self) -> None:
        source = OfficeToolService(self.db).execute(
            "create_word_document",
            {
                "filename": "unread.docx",
                "title": "未读取",
                "sections": [{"paragraphs": ["原文"]}],
            },
        )
        self.db.commit()
        source_id = str(source.generated_file["fileId"])
        arguments = json.dumps(
            {
                "source_file_id": source_id,
                "filename": "should-not-exist.docx",
                "replacements": [{"find": "原文", "replace": "改写"}],
            },
            ensure_ascii=False,
        )

        class FakeAdapter:
            def __init__(self) -> None:
                self.turn = 0

            async def stream_chat(self, **_: object):
                self.turn += 1
                if self.turn == 1:
                    yield AdapterStreamEvent(
                        "tool_call_delta",
                        {
                            "index": 0,
                            "id": "premature-update",
                            "name": "update_word_document",
                            "arguments": arguments,
                        },
                    )
                    yield AdapterStreamEvent("finish_reason", "tool_calls")
                else:
                    yield AdapterStreamEvent("delta", "我需要先读取附件。")
                    yield AdapterStreamEvent("finish_reason", "stop")

        orchestrator = OfficeAgentOrchestrator(
            self.db,
            profile=self.profile,
            assistant_message_id=self.message.id,
            chat_id=self.chat.id,
            allowed_file_ids=[source_id],
        )

        async def collect():
            with patch(
                "app.services.office_agent_orchestrator.get_adapter_for_profile",
                return_value=FakeAdapter(),
            ):
                return [event async for event in orchestrator.stream(messages=[{"role": "user", "content": "修改"}])]

        events = asyncio.run(collect())
        tool_event = next(event for event in events if event.event == "office_tool")
        self.assertFalse(tool_event.data["ok"])
        self.assertEqual(tool_event.data["result"]["code"], "DOCUMENT_INSPECTION_REQUIRED")
        self.assertEqual(orchestrator.metadata["officeAgent"]["toolCalls"][0]["status"], "failed")
        self.assertFalse(orchestrator.generated_files)


class ReviewSnapshotPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            profile = ModelProfile(
                name="snapshot-profile",
                provider="openai_compat",
                model_name="fake-model",
                supports_stream=True,
                supports_tools=True,
            )
            chat = Chat(title="snapshot test", model_profile=profile)
            db.add(chat)
            db.flush()
            message = Message(
                chat_id=chat.id,
                role="assistant",
                content="",
                status="streaming",
                model_profile=profile,
            )
            db.add(message)
            db.commit()
            self.profile_id = profile.id
            self.chat_id = chat.id
            self.message_id = message.id

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_review_status_is_in_snapshot_before_live_event_publish(self) -> None:
        class FakeContext:
            files = [{"fileId": "uploaded-1", "name": "source.docx"}]
            file_ids = ["uploaded-1"]
            has_context = True
            model_context = "attachment manifest only"

            @staticmethod
            def to_metadata() -> dict[str, object]:
                return {
                    "status": "available",
                    "mode": "tool",
                    "contentIncluded": False,
                    "files": FakeContext.files,
                }

        class FakeMessageBuilder:
            def __init__(self, _: Session) -> None:
                pass

            @staticmethod
            def build_messages(**_: object) -> list[dict[str, str]]:
                return [{"role": "user", "content": "update the document"}]

        class FakeOrchestrator:
            def __init__(self, _: Session, **kwargs: object) -> None:
                self.metadata = dict(kwargs.get("metadata") or {})
                self.usage = None

            async def stream(self, **_: object):
                if False:
                    yield None

        observed_snapshot: dict[str, object] = {}

        class FakeRunManager:
            async def publish(self, message_id: str, event: str, data: dict[str, object]) -> None:
                if event != "agent_status":
                    return
                office_agent = data.get("officeAgent")
                if not isinstance(office_agent, dict) or office_agent.get("status") != "review":
                    return
                snapshot = RunManager._load_snapshot(message_id)
                if snapshot is not None:
                    observed_snapshot.update(snapshot)

            async def finish(self, _: str, __: dict[str, object]) -> None:
                pass

        def session_factory() -> Session:
            return Session(self.engine)

        def load_profile(db: Session, profile_id: str) -> ModelProfile:
            profile = db.get(ModelProfile, profile_id)
            assert profile is not None
            return profile

        async def exercise() -> None:
            with (
            patch.object(runs, "SessionLocal", session_factory),
            patch.object(runs, "get_model_profile", side_effect=load_profile),
            patch.object(runs, "build_direct_file_context", return_value=FakeContext()),
            patch.object(runs, "MessageBuilder", FakeMessageBuilder),
            patch.object(runs, "OfficeAgentOrchestrator", FakeOrchestrator),
            patch.object(runs, "run_manager", FakeRunManager()),
                patch("app.services.run_manager.SessionLocal", session_factory),
            ):
                await runs._run_office_background(
                    assistant_message_id=self.message_id,
                    chat_id=self.chat_id,
                    model_profile_id=self.profile_id,
                    history=[],
                    user_text="update",
                    image_file_ids=[],
                    file_ids=["uploaded-1"],
                )

        asyncio.run(exercise())
        self.assertEqual(observed_snapshot.get("status"), "streaming")
        metadata = observed_snapshot.get("metadata")
        self.assertIsInstance(metadata, dict)
        self.assertEqual(metadata["officeAgent"]["status"], "review")
        self.assertEqual(metadata["fileContext"]["mode"], "tool")
        self.assertFalse(metadata["fileContext"]["contentIncluded"])


if __name__ == "__main__":
    unittest.main()
