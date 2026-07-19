"""Manual real-provider regression for the dedicated Lingyin office agent.

The caller starts the backend and provides DEEPSEEK_E2E_KEY, E2E_BASE_URL,
and E2E_DIR. The key is never printed or written by this script.
"""

from __future__ import annotations

import csv
import io
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
from docx import Document
from openpyxl import Workbook
from PIL import Image


def main() -> None:
    base_url = os.environ["E2E_BASE_URL"]
    work = Path(os.environ["E2E_DIR"])
    api_key = os.environ["DEEPSEEK_E2E_KEY"]
    client = httpx.Client(
        base_url=base_url,
        timeout=httpx.Timeout(300.0, connect=10.0),
        trust_env=False,
    )
    try:
        health = _wait_for_health(client)
        profile = client.patch(
            "/api/models/default-openai-compatible",
            json={
                "name": "DeepSeek V4 Flash E2E",
                "base_url": "https://api.deepseek.com",
                "model_name": "deepseek-v4-flash",
                "api_key": api_key,
                "supports_stream": True,
                "supports_vision": False,
                "supports_tools": True,
            },
        ).raise_for_status().json()
        flow = os.environ.get("E2E_FLOW", "all").strip().lower()
        if flow not in {"all", "word", "python"}:
            raise ValueError("E2E_FLOW must be all, word, or python")
        word_result = (
            _verify_word_flow(client, work, profile["id"])
            if flow in {"all", "word"}
            else None
        )
        python_result = (
            _verify_python_flow(client, work, profile["id"])
            if flow in {"all", "python"}
            else None
        )
        print(
            json.dumps(
                {
                    "health_python_sandbox": health["capabilities"]["python_sandbox"],
                    "model": profile["model_name"],
                    "word": word_result,
                    "python": python_result,
                },
                ensure_ascii=False,
            )
        )
    finally:
        client.close()


def _wait_for_health(client: httpx.Client) -> dict[str, Any]:
    for _ in range(120):
        try:
            return client.get("/api/health").raise_for_status().json()
        except Exception:
            time.sleep(0.25)
    raise RuntimeError("backend health timeout")


def _upload(client: httpx.Client, path: Path, mime_type: str) -> str:
    with path.open("rb") as handle:
        response = client.post(
            "/api/files/upload",
            files={"file": (path.name, handle, mime_type)},
        )
    response.raise_for_status()
    return str(response.json()["file_id"])


def _run_agent(
    client: httpx.Client,
    *,
    profile_id: str,
    prompt: str,
    file_id: str,
) -> tuple[dict[str, Any], list[str]]:
    started = client.post(
        "/api/runs/chat",
        json={
            "model_profile_id": profile_id,
            "message": prompt,
            "file_ids": [file_id],
            "image_file_ids": [],
        },
    ).raise_for_status().json()
    message_id = str(started["assistant_message"]["id"])
    chat_id = str(started["chat_id"])
    events: list[str] = []
    with client.stream("GET", f"/api/runs/messages/{message_id}/stream") as response:
        response.raise_for_status()
        current_event = ""
        for line in response.iter_lines():
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                if current_event:
                    events.append(current_event)
                if current_event == "done":
                    break

    deadline = time.time() + 30
    while True:
        detail = client.get(f"/api/chats/{chat_id}").raise_for_status().json()
        assistant = next(
            item for item in reversed(detail["messages"]) if item["id"] == message_id
        )
        if assistant["status"] in {"done", "error"}:
            break
        if time.time() >= deadline:
            raise RuntimeError("assistant status did not settle")
        time.sleep(0.25)
    if assistant["status"] != "done":
        raise RuntimeError(
            f"agent failed: {assistant['content']} metadata={assistant.get('metadata')}"
        )
    return assistant, events


def _download(client: httpx.Client, file_id: str) -> bytes:
    return client.get(f"/api/files/{file_id}").raise_for_status().content


def _trace(message: dict[str, Any]) -> list[dict[str, Any]]:
    metadata = message.get("metadata") or {}
    return list((metadata.get("officeAgent") or {}).get("toolCalls") or [])


def _event_summary(events: list[str]) -> dict[str, Any]:
    return {
        "non_delta": [event for event in events if event != "delta"],
        "delta_count": events.count("delta"),
    }


def _verify_word_flow(
    client: httpx.Client,
    work: Path,
    profile_id: str,
) -> dict[str, Any]:
    source_path = work / "project-plan.docx"
    document = Document()
    document.add_heading("项目交付计划", level=0)
    document.add_paragraph("负责人：林舟")
    document.add_paragraph("旧截止日期：2026年7月20日")
    document.add_paragraph("交付内容：完成办公助手基础功能。")
    document.save(source_path)
    file_id = _upload(
        client,
        source_path,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    message, events = _run_agent(
        client,
        profile_id=profile_id,
        file_id=file_id,
        prompt=(
            "请处理我上传的 Word。必须先调用 inspect_document，以 mode=content 实际读取内容，"
            "再调用 update_word_document 修改同一 file_id：把“旧截止日期：2026年7月20日”"
            "替换为“新截止日期：2026年8月15日”，并追加一个小节，正文为“审批状态：已复核”。"
            "输出文件名必须为 revised-project-plan.docx。不要只说明步骤。"
        ),
    )
    metadata = message.get("metadata") or {}
    trace = _trace(message)
    names = [item.get("name") for item in trace]
    if "inspect_document" not in names or "update_word_document" not in names:
        raise AssertionError(f"missing document tools: {names}")
    if names.index("inspect_document") > names.index("update_word_document"):
        raise AssertionError(f"incorrect document tool order: {names}")
    content_inspections = [
        item
        for item in trace
        if item.get("name") == "inspect_document" and item.get("mode") == "content"
    ]
    if not content_inspections:
        raise AssertionError(f"document content was not inspected: {trace}")
    generated = [
        item
        for item in metadata.get("generatedFiles", [])
        if str(item.get("name", "")).lower().endswith(".docx")
    ]
    if not generated:
        raise AssertionError("no generated DOCX")
    revised_path = work / "downloaded-revised.docx"
    revised_path.write_bytes(_download(client, str(generated[-1]["fileId"])))
    revised = Document(revised_path)
    revised_text = "\n".join(paragraph.text for paragraph in revised.paragraphs)
    if (
        "新截止日期：2026年8月15日" not in revised_text
        or "审批状态：已复核" not in revised_text
    ):
        raise AssertionError(f"revised DOCX content mismatch: {revised_text}")
    if "旧截止日期：2026年7月20日" in revised_text:
        raise AssertionError("old deadline remains in revised DOCX")
    return {
        "status": message["status"],
        "tool_order": names,
        "sse_events": _event_summary(events),
        "output_name": generated[-1]["name"],
        "verified_content_inspection": True,
        "verified_new_deadline": True,
        "verified_append": True,
    }


def _verify_python_flow(
    client: httpx.Client,
    work: Path,
    profile_id: str,
) -> dict[str, Any]:
    source_path = work / "sales-data.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "销售数据"
    sheet.append(["产品", "月份", "销售额"])
    for row in (
        ["A", "一月", 120],
        ["A", "二月", 180],
        ["B", "一月", 200],
        ["B", "二月", 250],
        ["C", "一月", 90],
        ["C", "二月", 60],
    ):
        sheet.append(row)
    workbook.save(source_path)
    file_id = _upload(
        client,
        source_path,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    message, events = _run_agent(
        client,
        profile_id=profile_id,
        file_id=file_id,
        prompt=(
            "请用 execute_python 直接读取我上传的 Excel 原文件（先读取 inputs/manifest.json "
            "找到路径），按产品汇总销售额并实际生成两个文件：sales_summary.png 中文柱状图，"
            "以及 sales_summary.csv（列为产品,销售额）。必须调用 execute_python，不能只口头计算"
            "或只用 inspect_document。"
        ),
    )
    metadata = message.get("metadata") or {}
    trace = _trace(message)
    names = [item.get("name") for item in trace]
    if "execute_python" not in names:
        raise AssertionError(f"execute_python was not called: {names}")
    generated = list(metadata.get("generatedFiles") or [])
    png_file = next(
        (item for item in generated if item.get("name") == "sales_summary.png"),
        None,
    )
    csv_file = next(
        (item for item in generated if item.get("name") == "sales_summary.csv"),
        None,
    )
    if png_file is None or csv_file is None:
        raise AssertionError(
            f"missing Python outputs: {[item.get('name') for item in generated]}"
        )
    png_bytes = _download(client, str(png_file["fileId"]))
    image = Image.open(io.BytesIO(png_bytes))
    image.verify()
    image = Image.open(io.BytesIO(png_bytes))
    if image.width < 100 or image.height < 100:
        raise AssertionError(f"PNG dimensions too small: {image.size}")
    csv_text = _download(client, str(csv_file["fileId"])).decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    actual = {row["产品"]: int(float(row["销售额"])) for row in rows}
    expected = {"A": 300, "B": 450, "C": 150}
    if actual != expected:
        raise AssertionError(f"CSV totals mismatch: {actual}")
    sandbox = metadata.get("pythonSandbox") or {}
    if sandbox.get("status") != "done":
        raise AssertionError(
            f"Python outputs were valid but the sandbox did not finish cleanly: {sandbox}; "
            f"tool trace={trace}"
        )
    return {
        "status": message["status"],
        "tool_order": names,
        "sse_events": _event_summary(events),
        "outputs": [item.get("name") for item in generated],
        "png_dimensions": list(image.size),
        "csv_totals": actual,
        "sandbox_status": sandbox.get("status"),
    }


if __name__ == "__main__":
    main()
