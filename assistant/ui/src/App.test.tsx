import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  HistoryPanel,
  MessageAttachmentList,
  ModelVisionSetting,
  PythonRuntimeSettings,
  PRODUCT_NAME,
  WindowControls,
  WindowDisplaySettings,
  createWindowOpacityMessage,
  createWindowResizeMessage,
  createWindowTopmostMessage,
  isImageAttachment,
  isPreviewableImage,
  normalizeWindowOpacity,
} from "./App";

const noop = () => undefined;

describe("assistant window controls", () => {
  it("keeps hide and application exit as distinct actions", () => {
    const html = renderToStaticMarkup(
      <WindowControls
        fullscreen={false}
        onExit={noop}
        onHide={noop}
        onHistory={noop}
        onNewChat={noop}
        onSettings={noop}
        onToggleFullscreen={noop}
      />,
    );

    expect(html).toContain('aria-label="隐藏气泡（助手与后台继续运行）"');
    expect(PRODUCT_NAME).toBe("绫音办公助手");
    expect(html).toContain('aria-label="退出绫音办公助手（关闭助手与后台）"');
    expect(html).toContain('aria-label="全屏"');
    expect(html).toContain('aria-label="历史对话"');
  });

  it("labels the restore action while fullscreen", () => {
    const html = renderToStaticMarkup(
      <WindowControls
        fullscreen
        onExit={noop}
        onHide={noop}
        onHistory={noop}
        onNewChat={noop}
        onSettings={noop}
        onToggleFullscreen={noop}
      />,
    );

    expect(html).toContain('aria-label="退出全屏（Esc）"');
  });

  it("creates native resize messages for borderless window edges", () => {
    expect(createWindowResizeMessage("left")).toEqual({ type: "begin-window-resize", direction: "left" });
    expect(createWindowResizeMessage("bottom-right")).toEqual({
      type: "begin-window-resize",
      direction: "bottom-right",
    });
  });
});

describe("history management", () => {
  it("renders saved chats with continue and delete actions", () => {
    const html = renderToStaticMarkup(
      <HistoryPanel
        busy={false}
        chats={[
          {
            id: "chat-1",
            title: "会议纪要整理",
            created_at: "2026-07-16T08:00:00Z",
            updated_at: "2026-07-16T09:30:00Z",
            model_profile_id: "model-1",
            message_count: 6,
            last_message_preview: "会议纪要已经整理完成。",
            has_active_run: false,
          },
        ]}
        currentChatId="chat-1"
        error=""
        loading={false}
        onClose={noop}
        onDelete={noop}
        onNewChat={noop}
        onOpen={noop}
        onRefresh={noop}
      />,
    );

    expect(html).toContain("历史对话");
    expect(html).toContain("会议纪要整理");
    expect(html).toContain("会议纪要已经整理完成。");
    expect(html).toContain("6 条消息");
    expect(html).toContain("当前");
    expect(html).toContain('aria-label="继续对话：会议纪要整理"');
    expect(html).toContain('aria-label="删除对话：会议纪要整理"');
  });
});

describe("window display settings", () => {
  it("renders an independent topmost switch and live opacity slider", () => {
    const html = renderToStaticMarkup(
      <WindowDisplaySettings
        opacity={0.82}
        topmost={false}
        onOpacityChange={noop}
        onTopmostChange={noop}
      />,
    );

    expect(html).toContain("窗口显示");
    expect(html).toContain("调整后立即生效，无需保存");
    expect(html).toContain('role="switch"');
    expect(html).toContain('aria-label="窗口置顶"');
    expect(html).toContain('aria-checked="false"');
    expect(html).toContain('aria-label="窗口不透明度"');
    expect(html).toContain('type="range"');
    expect(html).toContain('min="55"');
    expect(html).toContain('max="100"');
    expect(html).toContain('value="82"');
    expect(html).toContain("82%");
  });

  it("creates the exact desktop host messages and clamps unsafe opacity values", () => {
    expect(createWindowTopmostMessage(true)).toEqual({ type: "set-window-topmost", value: true });
    expect(createWindowOpacityMessage(0.78)).toEqual({ type: "set-window-opacity", value: 0.78 });
    expect(createWindowOpacityMessage(0.2)).toEqual({ type: "set-window-opacity", value: 0.55 });
    expect(createWindowOpacityMessage(4)).toEqual({ type: "set-window-opacity", value: 1 });
    expect(normalizeWindowOpacity(Number.NaN)).toBe(1);
  });
});

describe("python runtime settings", () => {
  it("shows that packaged dependencies are bundled and verified", () => {
    const html = renderToStaticMarkup(
      <PythonRuntimeSettings
        error=""
        onRefresh={noop}
        status={{
          source: "bundled",
          source_label: "随程序自带",
          uses_system_python: false,
          frozen: true,
          python_version: "3.12.10",
          implementation: "CPython",
          executable: "C:\\Program Files\\Lingyin\\backend\\LingyinAgentBackend.exe",
          dependencies: {
            ready: true,
            required_count: 13,
            verified_count: 13,
            required: ["numpy", "pandas"],
          },
        }}
      />,
    );

    expect(html).toContain("Python 运行环境");
    expect(html).toContain("随程序自带");
    expect(html).toContain("无需安装本机 Python");
    expect(html).toContain("CPython 3.12.10");
    expect(html).toContain("13/13 项已验证");
    expect(html).toContain("LingyinAgentBackend.exe");
    expect(html).toContain("重新检测");
  });
});

describe("model capabilities", () => {
  it("renders a persisted per-model vision switch", () => {
    const html = renderToStaticMarkup(<ModelVisionSetting enabled onChange={noop} />);

    expect(html).toContain("支持视觉");
    expect(html).toContain('role="switch"');
    expect(html).toContain('aria-checked="true"');
    expect(html).toContain("PNG、JPEG 和 WebP");
  });

  it("recognizes image attachments even when Windows omits the MIME type", () => {
    expect(isImageAttachment({ name: "photo.jpg", type: "" })).toBe(true);
    expect(isImageAttachment({ name: "report.docx", type: "application/octet-stream" })).toBe(false);
  });
});

describe("generated image previews", () => {
  it("accepts PNG, JPEG and SVG outputs by MIME type or safe extension", () => {
    expect(isPreviewableImage({ mimeType: "image/png", name: "chart.bin" })).toBe(true);
    expect(isPreviewableImage({ mimeType: "image/jpeg", name: "photo.bin" })).toBe(true);
    expect(isPreviewableImage({ mimeType: "image/svg+xml; charset=utf-8", name: "plot.bin" })).toBe(true);
    expect(isPreviewableImage({ mimeType: "application/octet-stream", name: "chart.PNG" })).toBe(true);
    expect(isPreviewableImage({ mimeType: "text/csv", name: "analysis.csv" })).toBe(false);
  });
});

describe("uploaded image previews", () => {
  it("renders uploaded images as a compact preview and keeps documents as filename chips", () => {
    const html = renderToStaticMarkup(
      <MessageAttachmentList
        attachments={[
          {
            fileId: "image-1",
            name: "BandStructure.png",
            size: 2048,
            type: "image/png",
          },
          {
            fileId: "document-1",
            name: "notes.docx",
            size: 4096,
            type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          },
        ]}
      />,
    );

    expect(html).toContain('class="message-image-thumbnail idle"');
    expect(html).toContain('aria-label="预览上传图片 BandStructure.png"');
    expect(html).toContain('href="/api/files/image-1"');
    expect(html).toContain("notes.docx");
  });
});
