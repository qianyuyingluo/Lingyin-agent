import {
  ChangeEvent,
  FormEvent,
  KeyboardEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  Check,
  Download,
  FilePlus2,
  History as HistoryIcon,
  LoaderCircle,
  Maximize2,
  MessageSquarePlus,
  Minimize2,
  Paperclip,
  Power,
  RefreshCw,
  Send,
  Settings,
  Trash2,
  X,
} from "lucide-react";
import {
  ApiError,
  createModel,
  deleteChat,
  deleteModel,
  downloadUrl,
  getChat,
  getChats,
  getHealth,
  getModels,
  openRunStream,
  startRun,
  testModel,
  updateModel,
  uploadFile,
} from "./api";
import { Markdown } from "./Markdown";
import { consumeSse } from "./sse";
import type {
  Attachment,
  ChatListItem,
  ChatMessage,
  GeneratedFile,
  MessageMetadata,
  ModelProfile,
  PythonRuntimeStatus,
  SseEvent,
} from "./types";

const lingyinAvatar = new URL("./assets/lingyin-avatar.png", import.meta.url).href;
export const PRODUCT_NAME = "绫音办公助手";

declare global {
  interface Window {
    chrome?: {
      webview?: {
        postMessage: (value: unknown) => void;
        addEventListener?: (name: "message", handler: (event: { data: unknown }) => void) => void;
        removeEventListener?: (name: "message", handler: (event: { data: unknown }) => void) => void;
      };
    };
  }
}

const MODEL_KEY = "lingyin.selectedModel";
const CHAT_KEY = "lingyin.currentChat";
const IMAGE_EXTENSIONS = new Set(["png", "jpg", "jpeg", "webp"]);
const ACCEPTED = new Set([
  "docx",
  "xlsx",
  "pptx",
  "pdf",
  "csv",
  "tsv",
  "txt",
  "md",
  ...IMAGE_EXTENSIONS,
]);

type Activity = { phase: "idle" | "review" | "running" | "failed" | "done"; label: string };
type InlineImageState = {
  status: "idle" | "loading" | "ready" | "error";
  url: string | null;
};

export function normalizeWindowOpacity(value: number) {
  if (!Number.isFinite(value)) return 1;
  return Math.round(Math.min(1, Math.max(0.55, value)) * 100) / 100;
}

export function isImageAttachment(attachment: Pick<Attachment, "name" | "type">) {
  const extension = attachment.name.split(".").pop()?.toLowerCase() ?? "";
  return attachment.type.startsWith("image/") || IMAGE_EXTENSIONS.has(extension);
}

export function createWindowTopmostMessage(value: boolean) {
  return { type: "set-window-topmost" as const, value };
}

export function createWindowOpacityMessage(value: number) {
  return { type: "set-window-opacity" as const, value: normalizeWindowOpacity(value) };
}

export function App() {
  const [models, setModels] = useState<ModelProfile[]>([]);
  const [selectedModelId, setSelectedModelId] = useState("");
  const [chatId, setChatId] = useState<string | null>(() => localStorage.getItem(CHAT_KEY));
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [activity, setActivity] = useState<Activity>({ phase: "idle", label: "随时可以开始" });
  const [busy, setBusy] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyChats, setHistoryChats] = useState<ChatListItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [topmost, setTopmost] = useState(false);
  const [windowOpacity, setWindowOpacity] = useState(1);
  const [pythonRuntime, setPythonRuntime] = useState<PythonRuntimeStatus | null>(null);
  const [pythonRuntimeError, setPythonRuntimeError] = useState("");
  const [error, setError] = useState("");
  const messagePaneRef = useRef<HTMLDivElement>(null);
  const lastHostState = useRef("");

  const notifyHost = useCallback((state: string, reason = "") => {
    if (lastHostState.current === state) return;
    lastHostState.current = state;
    window.chrome?.webview?.postMessage({ type: "agent-state", state, reason });
  }, []);

  const refreshPythonRuntime = useCallback(async () => {
    setPythonRuntimeError("");
    try {
      const health = await getHealth();
      setPythonRuntime(health.python_runtime);
    } catch (cause) {
      setPythonRuntime(null);
      setPythonRuntimeError(formatError(cause));
    }
  }, []);

  useEffect(() => {
    const webview = window.chrome?.webview;
    if (!webview?.addEventListener) return;
    const onHostMessage = (event: { data: unknown }) => {
      const message = asRecord(event.data);
      if (message?.type !== "window-state") return;
      if (typeof message.fullscreen === "boolean") {
        setFullscreen(message.fullscreen);
      }
      if (typeof message.topmost === "boolean") {
        setTopmost(message.topmost);
      }
      if (typeof message.opacity === "number" && Number.isFinite(message.opacity)) {
        setWindowOpacity(normalizeWindowOpacity(message.opacity));
      }
    };
    webview.addEventListener("message", onHostMessage);
    return () => webview.removeEventListener?.("message", onHostMessage);
  }, []);

  useEffect(() => {
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "F11" || (event.key === "Escape" && fullscreen)) {
        event.preventDefault();
        window.chrome?.webview?.postMessage({ type: "toggle-fullscreen" });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [fullscreen]);

  useEffect(() => {
    window.chrome?.webview?.postMessage({ type: "ui-ready" });
    void refreshPythonRuntime();
    void loadInitialState();

    async function loadInitialState() {
      try {
        const available = await getModels();
        setModels(available);
        const saved = localStorage.getItem(MODEL_KEY);
        const selected = available.find((model) => model.id === saved) ?? available[0];
        if (selected) {
          setSelectedModelId(selected.id);
          localStorage.setItem(MODEL_KEY, selected.id);
          if (!selected.model_name || !selected.has_api_key) setSettingsOpen(true);
        }
        const savedChat = localStorage.getItem(CHAT_KEY);
        if (savedChat) {
          try {
            const detail = await getChat(savedChat);
            setChatId(detail.id);
            setMessages(detail.messages);
            const running = [...detail.messages].reverse().find((message) => message.status === "streaming");
            if (running) {
              setBusy(true);
              setActivity({ phase: "running", label: "正在恢复任务" });
              notifyHost("running", "resume");
              await followRun(running.id, 1);
            }
          } catch {
            localStorage.removeItem(CHAT_KEY);
            setChatId(null);
          }
        }
      } catch (cause) {
        setError(formatError(cause));
        setActivity({ phase: "failed", label: "无法连接后端" });
        notifyHost("failed", "startup");
      }
    }
  }, [notifyHost, refreshPythonRuntime]);

  useEffect(() => {
    const pane = messagePaneRef.current;
    if (pane) pane.scrollTop = pane.scrollHeight;
  }, [messages, activity]);

  const selectedModel = useMemo(
    () => models.find((model) => model.id === selectedModelId) ?? models[0],
    [models, selectedModelId],
  );

  const selectModel = (id: string) => {
    setSelectedModelId(id);
    localStorage.setItem(MODEL_KEY, id);
  };

  const addFiles = (files: File[]) => {
    setError("");
    const accepted: Attachment[] = [];
    for (const file of files) {
      const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
      if (!ACCEPTED.has(extension)) {
        setError(`暂不支持 ${file.name}，请使用图片、DOCX、XLSX、PPTX、PDF 或文本文件。`);
        continue;
      }
      const maxSizeMb = IMAGE_EXTENSIONS.has(extension) ? 7 : 25;
      if (file.size > maxSizeMb * 1024 * 1024) {
        setError(`${file.name} 超过 ${maxSizeMb} MB。`);
        continue;
      }
      accepted.push({ name: file.name, size: file.size, type: file.type, localFile: file });
    }
    setAttachments((current) => [...current, ...accepted].slice(0, 10));
  };

  const startNewChat = async () => {
    if (busy) return;
    setChatId(null);
    setMessages([]);
    setDraft("");
    setAttachments([]);
    setError("");
    setActivity({ phase: "idle", label: "新对话" });
    localStorage.removeItem(CHAT_KEY);
    notifyHost("idle", "new-chat");
  };

  const removeCurrentChat = async () => {
    if (!chatId || busy) return;
    try {
      await deleteChat(chatId);
      await startNewChat();
    } catch (cause) {
      setError(formatError(cause));
    }
  };

  const send = async () => {
    if (busy || (!draft.trim() && !attachments.length)) return;
    if (!selectedModel) {
      setSettingsOpen(true);
      setError("请先配置模型。");
      return;
    }
    if (!selectedModel.model_name || !selectedModel.has_api_key) {
      setSettingsOpen(true);
      setError("请先填写模型名称和 API Key。");
      return;
    }

    const queued = attachments;
    const hasImages = queued.some(isImageAttachment);
    if (hasImages && !selectedModel.supports_vision) {
      setSettingsOpen(true);
      setError("当前模型未开启视觉支持，请在模型设置中开启，或切换到支持视觉的模型。");
      return;
    }
    const text = draft.trim();
    setDraft("");
    setAttachments([]);
    setBusy(true);
    setError("");
    try {
      let uploaded: Awaited<ReturnType<typeof uploadFile>>[] = [];
      if (queued.length) {
        setActivity({ phase: "review", label: "正在读取附件" });
        notifyHost("review", "upload");
        uploaded = await Promise.all(
          queued.map((attachment) => uploadFile(attachment.localFile as File)),
        );
      }
      setActivity({ phase: "running", label: "正在处理任务" });
      notifyHost("running", "run-start");
      const started = await startRun({
        chat_id: chatId,
        model_profile_id: selectedModel.id,
        message: text,
        file_ids: uploaded.filter((file) => file.file_type !== "image").map((file) => file.file_id),
        image_file_ids: uploaded.filter((file) => file.file_type === "image").map((file) => file.file_id),
      });
      setChatId(started.chat_id);
      localStorage.setItem(CHAT_KEY, started.chat_id);
      setMessages((current) => [...current, started.user_message, started.assistant_message]);
      await followRun(started.assistant_message.id, 1);
    } catch (cause) {
      setError(formatError(cause));
      setActivity({ phase: "failed", label: "任务失败" });
      notifyHost("failed", "run-error");
      setBusy(false);
    }
  };

  const followRun = async (messageId: string, retries: number): Promise<void> => {
    try {
      const response = await openRunStream(messageId);
      const doneSeen = await consumeSse(response, (event) => applyEvent(messageId, event));
      if (!doneSeen && retries > 0) {
        await new Promise((resolve) => window.setTimeout(resolve, 300));
        return followRun(messageId, retries - 1);
      }
      if (!doneSeen) throw new Error("任务连接意外中断，请重新打开气泡恢复。 ");
    } catch (cause) {
      if (retries > 0) {
        await new Promise((resolve) => window.setTimeout(resolve, 300));
        return followRun(messageId, retries - 1);
      }
      setError(formatError(cause));
      setActivity({ phase: "failed", label: "连接中断" });
      notifyHost("failed", "stream-disconnected");
      setBusy(false);
    }
  };

  const applyEvent = (messageId: string, event: SseEvent) => {
    if (event.event === "snapshot") {
      const metadata = asMetadata(event.data.metadata);
      updateMessage(messageId, (message) => ({
        ...message,
        content: asString(event.data.content),
        status: asStatus(event.data.status),
        metadata,
      }));
      if (event.data.status === "streaming") {
        setActivity({ phase: "running", label: metadata?.officeAgent?.detail || "正在继续任务" });
        notifyHost("running", "snapshot");
      }
      return;
    }
    if (event.event === "delta") {
      const text = asString(event.data.text);
      updateMessage(messageId, (message) => ({ ...message, content: message.content + text }));
      setActivity({ phase: "running", label: "正在组织回复" });
      notifyHost("running", "delta");
      return;
    }
    if (event.event === "agent_status") {
      const status = asRecord(event.data.officeAgent);
      const phase = asString(status?.status);
      const detail = asString(status?.detail) || "正在处理";
      if (phase === "review") {
        setActivity({ phase: "review", label: detail });
        notifyHost("review", "file-context");
      } else if (phase === "failed") {
        setActivity({ phase: "failed", label: detail });
        notifyHost("failed", "agent-status");
      } else if (phase === "done") {
        setActivity({ phase: "done", label: detail });
      } else {
        setActivity({ phase: "running", label: detail });
        notifyHost("running", "agent-status");
      }
      return;
    }
    if (event.event === "generated_files") {
      const files = asGeneratedFiles(event.data.generatedFiles);
      updateMessage(messageId, (message) => ({
        ...message,
        metadata: { ...(message.metadata ?? {}), generatedFiles: files },
      }));
      setActivity({ phase: "running", label: "文件已经生成，正在收尾" });
      return;
    }
    if (event.event === "office_tool") {
      const ok = event.data.ok !== false;
      setActivity({
        phase: ok ? "running" : "failed",
        label: ok ? "办公文件处理完成" : "办公工具执行失败",
      });
      if (!ok) notifyHost("failed", "office-tool");
      return;
    }
    if (event.event === "error") {
      const message = asString(event.data.message) || "任务失败";
      setError(message);
      updateMessage(messageId, (current) => ({ ...current, content: message, status: "error" }));
      setActivity({ phase: "failed", label: "任务失败" });
      notifyHost("failed", "server-error");
      return;
    }
    if (event.event === "done") {
      const ok = event.data.ok !== false;
      updateMessage(messageId, (message) => ({ ...message, status: ok ? "done" : "error" }));
      setBusy(false);
      if (ok) {
        setActivity({ phase: "done", label: "完成啦" });
        notifyHost("success", "done");
      } else {
        setActivity({ phase: "failed", label: "任务失败" });
        notifyHost("failed", "done");
      }
    }
  };

  const updateMessage = (id: string, update: (message: ChatMessage) => ChatMessage) => {
    setMessages((current) => current.map((message) => (message.id === id ? update(message) : message)));
  };

  const onComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  const refreshHistory = async () => {
    setHistoryLoading(true);
    setHistoryError("");
    try {
      setHistoryChats(await getChats());
    } catch (cause) {
      setHistoryError(formatError(cause));
    } finally {
      setHistoryLoading(false);
    }
  };

  const showHistory = () => {
    setSettingsOpen(false);
    setHistoryOpen(true);
    void refreshHistory();
  };

  const openHistoricalChat = async (item: ChatListItem) => {
    if (busy) return;
    setHistoryError("");
    try {
      const detail = await getChat(item.id);
      setChatId(detail.id);
      setMessages(detail.messages);
      setDraft("");
      setAttachments([]);
      setError("");
      localStorage.setItem(CHAT_KEY, detail.id);
      if (detail.model_profile_id && models.some((model) => model.id === detail.model_profile_id)) {
        selectModel(detail.model_profile_id);
      }
      setHistoryOpen(false);
      const running = [...detail.messages].reverse().find((message) => message.status === "streaming");
      if (running) {
        setBusy(true);
        setActivity({ phase: "running", label: "正在恢复历史任务" });
        notifyHost("running", "history-resume");
        await followRun(running.id, 1);
      } else {
        setActivity({ phase: "idle", label: "已继续历史对话" });
        notifyHost("idle", "history-open");
      }
    } catch (cause) {
      setHistoryError(formatError(cause));
    }
  };

  const removeHistoricalChat = async (item: ChatListItem) => {
    if (busy || item.has_active_run) return;
    if (!window.confirm(`确定删除“${item.title}”吗？相关生成文件也会一并删除。`)) return;
    setHistoryError("");
    try {
      await deleteChat(item.id);
      setHistoryChats((current) => current.filter((chat) => chat.id !== item.id));
      if (item.id === chatId) await startNewChat();
    } catch (cause) {
      setHistoryError(formatError(cause));
    }
  };

  return (
    <main
      className={`bubble-shell ${fullscreen ? "fullscreen" : ""}`}
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        event.preventDefault();
        addFiles(Array.from(event.dataTransfer.files));
      }}
    >
      {!fullscreen ? <WindowResizeHandles /> : null}
      <header className="bubble-header">
        <div className="brand">
          <span className={`status-dot ${activity.phase}`} />
          <div>
            <strong>{PRODUCT_NAME}</strong>
            <span>{activity.label}</span>
          </div>
        </div>
        <select
          aria-label="选择模型"
          className="model-select"
          disabled={busy}
          onChange={(event) => selectModel(event.target.value)}
          value={selectedModel?.id ?? ""}
        >
          {models.map((model) => (
            <option key={model.id} value={model.id}>
              {model.name} · {model.model_name || "未配置"}
              {model.supports_vision ? " · 视觉" : ""}
            </option>
          ))}
        </select>
        <WindowControls
          fullscreen={fullscreen}
          onExit={() => {
            if (window.confirm(`确定退出${PRODUCT_NAME}并同时关闭助手与后台吗？`)) {
              window.chrome?.webview?.postMessage({ type: "exit-app" });
            }
          }}
          onHide={() => window.chrome?.webview?.postMessage({ type: "hide-bubble" })}
          onHistory={showHistory}
          onNewChat={() => void startNewChat()}
          onSettings={() => {
            setHistoryOpen(false);
            setSettingsOpen(true);
          }}
          onToggleFullscreen={() => window.chrome?.webview?.postMessage({ type: "toggle-fullscreen" })}
        />
      </header>

      <section className="message-pane" ref={messagePaneRef}>
        {!messages.length ? (
          <div className="welcome">
            <div
              aria-label="绫音头像"
              className="welcome-avatar"
              role="img"
              style={{ backgroundImage: `url(${lingyinAvatar})` }}
            />
            <h1>今天要处理什么？</h1>
            <p>可以上传 DOCX、XLSX 或 PPTX，让我读取、整理、生成或修改办公文件。</p>
          </div>
        ) : (
          messages
            .filter((message) => message.role !== "system")
            .map((message) => <MessageBubble key={message.id} message={message} />)
        )}
      </section>

      {error ? (
        <div className="error-strip">
          <span>{error}</span>
          <button aria-label="关闭错误" onClick={() => setError("")}>
            <X />
          </button>
        </div>
      ) : null}

      <section className="composer">
        {attachments.length ? (
          <div className="attachment-row">
            {attachments.map((attachment, index) => (
              <div className="attachment-chip" key={`${attachment.name}-${index}`}>
                <FilePlus2 />
                <span title={attachment.name}>{attachment.name}</span>
                <button
                  aria-label={`移除 ${attachment.name}`}
                  onClick={() => setAttachments((current) => current.filter((_, item) => item !== index))}
                >
                  <X />
                </button>
              </div>
            ))}
          </div>
        ) : null}
        <div className="composer-row">
          <label className="attach-button" title="添加办公文件">
            <Paperclip />
            <input
              accept=".png,.jpg,.jpeg,.webp,.docx,.xlsx,.pptx,.pdf,.csv,.tsv,.txt,.md"
              multiple
              onChange={(event: ChangeEvent<HTMLInputElement>) => {
                addFiles(Array.from(event.target.files ?? []));
                event.target.value = "";
              }}
              type="file"
            />
          </label>
          <textarea
            aria-label="给绫音发送消息"
            disabled={busy}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={onComposerKeyDown}
            onPaste={(event) => {
              const files = Array.from(event.clipboardData.files);
              if (files.length) addFiles(files);
            }}
            placeholder={busy ? "绫音正在处理…" : "描述任务，或拖入图片、办公文件…"}
            rows={1}
            value={draft}
          />
          <button
            aria-label="发送"
            className="send-button"
            disabled={busy || (!draft.trim() && !attachments.length)}
            onClick={() => void send()}
          >
            {busy ? <LoaderCircle className="spin" /> : <Send />}
          </button>
        </div>
      </section>

      {settingsOpen ? (
        <SettingsPanel
          models={models}
          opacity={windowOpacity}
          pythonRuntime={pythonRuntime}
          pythonRuntimeError={pythonRuntimeError}
          selectedId={selectedModel?.id ?? ""}
          topmost={topmost}
          onClose={() => setSettingsOpen(false)}
          onDelete={async (id) => {
            await deleteModel(id);
            const next = await getModels();
            setModels(next);
            selectModel(next[0]?.id ?? "");
          }}
          onSaved={(model, created) => {
            setModels((current) =>
              created ? [...current, model] : current.map((item) => (item.id === model.id ? model : item)),
            );
            selectModel(model.id);
          }}
          onSelect={selectModel}
          onRefreshPythonRuntime={() => void refreshPythonRuntime()}
          onWindowOpacityChange={(value) => {
            const normalized = normalizeWindowOpacity(value);
            setWindowOpacity(normalized);
            window.chrome?.webview?.postMessage(createWindowOpacityMessage(normalized));
          }}
          onWindowTopmostChange={(value) => {
            setTopmost(value);
            window.chrome?.webview?.postMessage(createWindowTopmostMessage(value));
          }}
        />
      ) : null}

      {historyOpen ? (
        <HistoryPanel
          busy={busy}
          chats={historyChats}
          currentChatId={chatId}
          error={historyError}
          loading={historyLoading}
          onClose={() => setHistoryOpen(false)}
          onDelete={(item) => void removeHistoricalChat(item)}
          onNewChat={() => {
            void startNewChat();
            setHistoryOpen(false);
          }}
          onOpen={(item) => void openHistoricalChat(item)}
          onRefresh={() => void refreshHistory()}
        />
      ) : null}

      {chatId && !busy ? (
        <button className="delete-chat" onClick={() => void removeCurrentChat()} title="删除当前对话">
          <Trash2 />
        </button>
      ) : null}
    </main>
  );
}

function MessageBubble({ message }: { message: ChatMessage }) {
  const attachments = message.metadata?.attachments ?? [];
  const generated = message.metadata?.generatedFiles ?? [];
  return (
    <article className={`message ${message.role} ${message.status}`}>
      <div className="message-label">{message.role === "user" ? "你" : "绫音"}</div>
      {attachments.length ? <MessageAttachmentList attachments={attachments} /> : null}
      {message.role === "assistant" ? <Markdown content={message.content} /> : <p>{message.content}</p>}
      {generated.length ? <ArtifactList files={generated} /> : null}
    </article>
  );
}

export function MessageAttachmentList({ attachments }: { attachments: Attachment[] }) {
  const [preview, setPreview] = useState<{ fileId: string; name: string; url: string } | null>(null);
  const imageAttachments = attachments.filter(
    (attachment) => Boolean(attachment.fileId) && isImageAttachment(attachment),
  );
  const fileAttachments = attachments.filter(
    (attachment) => !attachment.fileId || !isImageAttachment(attachment),
  );

  return (
    <>
      {imageAttachments.length ? (
        <div className="message-image-attachments">
          {imageAttachments.map((attachment) => (
            <MessageImageAttachment
              attachment={attachment}
              key={attachment.fileId || attachment.name}
              onPreview={(url) =>
                attachment.fileId &&
                setPreview({ fileId: attachment.fileId, name: attachment.name, url })
              }
            />
          ))}
        </div>
      ) : null}
      {fileAttachments.length ? (
        <div className="message-attachments">
          {fileAttachments.map((attachment) => (
            <span key={attachment.fileId || attachment.name}>
              <Paperclip /> {attachment.name}
            </span>
          ))}
        </div>
      ) : null}
      {preview ? (
        <ImagePreviewDialog
          fileId={preview.fileId}
          name={preview.name}
          onClose={() => setPreview(null)}
          url={preview.url}
        />
      ) : null}
    </>
  );
}

function MessageImageAttachment({
  attachment,
  onPreview,
}: {
  attachment: Attachment;
  onPreview: (url: string) => void;
}) {
  const fileId = attachment.fileId ?? "";
  const inlineImage = useInlineImage(fileId, Boolean(fileId));

  return (
    <div className="message-image-attachment">
      <button
        aria-label={`预览上传图片 ${attachment.name}`}
        className={`message-image-thumbnail ${inlineImage.status}`}
        disabled={inlineImage.status !== "ready" || !inlineImage.url}
        onClick={() => inlineImage.url && onPreview(inlineImage.url)}
        title={inlineImage.status === "ready" ? "点击查看大图" : undefined}
      >
        {inlineImage.url ? <img alt={attachment.name} src={inlineImage.url} /> : null}
        {inlineImage.status === "loading" ? <span>正在加载图片…</span> : null}
        {inlineImage.status === "error" ? <span>图片预览不可用</span> : null}
      </button>
      <a download={attachment.name} href={downloadUrl(fileId)} title={`下载 ${attachment.name}`}>
        <Paperclip />
        <span>{attachment.name}</span>
      </a>
    </div>
  );
}

export function ArtifactList({ files }: { files: GeneratedFile[] }) {
  const [preview, setPreview] = useState<{ fileId: string; name: string; url: string } | null>(null);
  return (
    <div className="artifact-list">
      {files.map((file) => (
        <ArtifactItem
          file={file}
          key={file.fileId}
          onPreview={(url) => setPreview({ fileId: file.fileId, name: file.name, url })}
        />
      ))}
      {preview ? (
        <ImagePreviewDialog
          fileId={preview.fileId}
          name={preview.name}
          onClose={() => setPreview(null)}
          url={preview.url}
        />
      ) : null}
    </div>
  );
}

function ImagePreviewDialog({
  fileId,
  name,
  onClose,
  url,
}: {
  fileId: string;
  name: string;
  onClose: () => void;
  url: string;
}) {
  return (
    <div aria-label={`图片预览：${name}`} aria-modal="true" className="image-preview" role="dialog">
      <div className="image-preview-toolbar">
        <strong>{name}</strong>
        <IconButton label="关闭图片预览" onClick={onClose}>
          <X />
        </IconButton>
      </div>
      <button className="image-preview-canvas" onClick={onClose} title="点击关闭预览">
        <img alt={name} src={url} />
      </button>
      <a className="image-preview-download" download={name} href={downloadUrl(fileId)}>
        <Download /> 下载原图
      </a>
    </div>
  );
}

function ArtifactItem({
  file,
  onPreview,
}: {
  file: GeneratedFile;
  onPreview: (url: string) => void;
}) {
  const ready = file.status === "ready";
  const previewable = ready && isPreviewableImage(file);
  const inlineImage = useInlineImage(file.fileId, previewable);

  return (
    <div className="artifact-item">
      {previewable ? (
        <button
          aria-label={`预览 ${file.name}`}
          className={`image-thumbnail ${inlineImage.status}`}
          disabled={inlineImage.status !== "ready" || !inlineImage.url}
          onClick={() => inlineImage.url && onPreview(inlineImage.url)}
          title={inlineImage.status === "ready" ? "点击查看大图" : undefined}
        >
          {inlineImage.url ? <img alt={file.name} src={inlineImage.url} /> : null}
          {inlineImage.status === "loading" ? <span>正在加载图片预览…</span> : null}
          {inlineImage.status === "error" ? <span>预览不可用，可下载原图</span> : null}
        </button>
      ) : null}
      <a
        className={ready ? "artifact" : "artifact unavailable"}
        download={file.name}
        href={ready ? downloadUrl(file.fileId) : undefined}
      >
        <FilePlus2 />
        <span>
          <strong>{file.name}</strong>
          <small>{formatBytes(file.size)}</small>
        </span>
        <Download />
      </a>
    </div>
  );
}

export function isPreviewableImage(file: Pick<GeneratedFile, "mimeType" | "name">) {
  const mimeType = (file.mimeType || "").toLowerCase().split(";", 1)[0].trim();
  if (["image/png", "image/jpeg", "image/jpg", "image/svg+xml"].includes(mimeType)) return true;
  return /\.(?:png|jpe?g|svg)$/i.test(file.name);
}

function useInlineImage(fileId: string, enabled: boolean): InlineImageState {
  const [state, setState] = useState<InlineImageState>({ status: "idle", url: null });

  useEffect(() => {
    if (!enabled) {
      setState({ status: "idle", url: null });
      return;
    }

    const controller = new AbortController();
    let objectUrl: string | null = null;
    setState({ status: "loading", url: null });
    void fetch(downloadUrl(fileId), { cache: "no-store", signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error(`图片加载失败（${response.status}）`);
        return response.blob();
      })
      .then((blob) => {
        if (controller.signal.aborted) return;
        objectUrl = URL.createObjectURL(blob);
        setState({ status: "ready", url: objectUrl });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          console.warn("Unable to load image preview", error);
          setState({ status: "error", url: null });
        }
      });

    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [enabled, fileId]);

  return state;
}

function SettingsPanel({
  models,
  opacity,
  pythonRuntime,
  pythonRuntimeError,
  selectedId,
  topmost,
  onClose,
  onDelete,
  onSaved,
  onSelect,
  onRefreshPythonRuntime,
  onWindowOpacityChange,
  onWindowTopmostChange,
}: {
  models: ModelProfile[];
  opacity: number;
  pythonRuntime: PythonRuntimeStatus | null;
  pythonRuntimeError: string;
  selectedId: string;
  topmost: boolean;
  onClose: () => void;
  onDelete: (id: string) => Promise<void>;
  onSaved: (model: ModelProfile, created: boolean) => void;
  onSelect: (id: string) => void;
  onRefreshPythonRuntime: () => void;
  onWindowOpacityChange: (value: number) => void;
  onWindowTopmostChange: (value: boolean) => void;
}) {
  const selected = models.find((model) => model.id === selectedId) ?? models[0];
  const [isNew, setIsNew] = useState(false);
  const [name, setName] = useState(selected?.name ?? "DeepSeek V4 Flash");
  const [baseUrl, setBaseUrl] = useState(selected?.base_url ?? "https://api.deepseek.com");
  const [modelName, setModelName] = useState(selected?.model_name ?? "deepseek-v4-flash");
  const [apiKey, setApiKey] = useState("");
  const [officeSystemPrompt, setOfficeSystemPrompt] = useState(selected?.office_system_prompt ?? "");
  const [systemPrompt, setSystemPrompt] = useState(selected?.system_prompt ?? "");
  const [supportsVision, setSupportsVision] = useState(selected?.supports_vision ?? false);
  const [status, setStatus] = useState("");
  const [saving, setSaving] = useState(false);

  const loadModel = (model: ModelProfile | undefined) => {
    setIsNew(!model);
    setName(model?.name ?? "DeepSeek V4 Flash");
    setBaseUrl(model?.base_url ?? "https://api.deepseek.com");
    setModelName(model?.model_name ?? "deepseek-v4-flash");
    setApiKey("");
    setOfficeSystemPrompt(model?.office_system_prompt ?? "");
    setSystemPrompt(model?.system_prompt ?? "");
    setSupportsVision(model?.supports_vision ?? false);
    setStatus("");
    if (model) onSelect(model.id);
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setStatus("");
    try {
      const input = {
        name: name.trim() || "DeepSeek V4 Flash",
        base_url: baseUrl.trim() || null,
        model_name: modelName.trim() || null,
        api_key: apiKey.trim() || null,
        office_system_prompt: officeSystemPrompt.trim(),
        system_prompt: systemPrompt.trim() || null,
        supports_vision: supportsVision,
      };
      const model = isNew || !selected ? await createModel(input) : await updateModel(selected.id, input);
      onSaved(model, isNew || !selected);
      setIsNew(false);
      setApiKey("");
      setOfficeSystemPrompt(model.office_system_prompt);
      setSystemPrompt(model.system_prompt ?? "");
      setSupportsVision(model.supports_vision);
      setStatus("设置已保存");
    } catch (cause) {
      setStatus(formatError(cause));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="settings-overlay">
      <div className="settings-header">
        <div>
          <strong>设置</strong>
          <span>窗口显示与办公模型</span>
        </div>
        <IconButton label="关闭设置" onClick={onClose}>
          <X />
        </IconButton>
      </div>
      <div className="model-tabs">
        {models.map((model) => (
          <button
            className={!isNew && model.id === selected?.id ? "active" : ""}
            key={model.id}
            onClick={() => loadModel(model)}
          >
            {model.name}
          </button>
        ))}
        <button className={isNew ? "active" : ""} onClick={() => loadModel(undefined)}>
          ＋ 新增
        </button>
      </div>
      <form className="settings-form" onSubmit={save}>
        <WindowDisplaySettings
          opacity={opacity}
          topmost={topmost}
          onOpacityChange={onWindowOpacityChange}
          onTopmostChange={onWindowTopmostChange}
        />
        <PythonRuntimeSettings
          error={pythonRuntimeError}
          onRefresh={onRefreshPythonRuntime}
          status={pythonRuntime}
        />
        <div className="model-settings-title">
          <strong>模型连接</strong>
          <span>保存按钮只用于下面的模型配置</span>
        </div>
        <label>
          显示名称
          <input onChange={(event) => setName(event.target.value)} value={name} />
        </label>
        <label>
          API 地址
          <input onChange={(event) => setBaseUrl(event.target.value)} value={baseUrl} />
        </label>
        <label>
          模型名称
          <input onChange={(event) => setModelName(event.target.value)} value={modelName} />
        </label>
        <label>
          API Key {selected?.has_api_key && !isNew ? <small>已保存，留空不会覆盖</small> : null}
          <input
            autoComplete="off"
            onChange={(event) => setApiKey(event.target.value)}
            placeholder={selected?.has_api_key && !isNew ? "••••••••" : "sk-..."}
            type="password"
            value={apiKey}
          />
        </label>
        <ModelVisionSetting enabled={supportsVision} onChange={setSupportsVision} />
        <label>
          主系统提示词 <small>定义绫音的核心身份、办公工具规则和输出要求</small>
          <textarea
            onChange={(event) => setOfficeSystemPrompt(event.target.value)}
            placeholder="主系统提示词不能为空；清空保存会恢复内置默认值"
            rows={12}
            value={officeSystemPrompt}
          />
        </label>
        <label>
          绫音的补充提示词 <small>叠加在主系统提示词之后，可设置称呼和个人偏好</small>
          <textarea
            onChange={(event) => setSystemPrompt(event.target.value)}
            placeholder="可选：补充称呼、语言或固定办公偏好"
            rows={4}
            value={systemPrompt}
          />
        </label>
        <div className="settings-actions">
          <button className="primary" disabled={saving} type="submit">
            {saving ? <LoaderCircle className="spin" /> : <Check />} 保存
          </button>
          {!isNew && selected ? (
            <button
              disabled={saving || !selected.has_api_key || !selected.model_name}
              onClick={async () => {
                setSaving(true);
                try {
                  const result = await testModel(selected.id);
                  setStatus(result.tool_calling_supported ? "连接和办公工具调用均正常" : "连接正常");
                } catch (cause) {
                  setStatus(formatError(cause));
                } finally {
                  setSaving(false);
                }
              }}
              type="button"
            >
              测试连接
            </button>
          ) : null}
          {!isNew && selected && models.length > 1 ? (
            <button
              className="danger"
              disabled={saving}
              onClick={async () => {
                setSaving(true);
                try {
                  await onDelete(selected.id);
                  setStatus("模型已删除");
                } catch (cause) {
                  setStatus(formatError(cause));
                } finally {
                  setSaving(false);
                }
              }}
              type="button"
            >
              删除
            </button>
          ) : null}
        </div>
        {status ? <p className="settings-status">{status}</p> : null}
      </form>
    </div>
  );
}

export function PythonRuntimeSettings({
  error,
  onRefresh,
  status,
}: {
  error: string;
  onRefresh: () => void;
  status: PythonRuntimeStatus | null;
}) {
  const dependencySummary = status
    ? status.dependencies.ready
      ? `${status.dependencies.verified_count}/${status.dependencies.required_count} 项已验证`
      : "完整依赖检测未通过"
    : "正在检测";
  const detail = status
    ? status.source === "bundled"
      ? "解释器和办公分析依赖已打包，无需安装本机 Python"
      : status.uses_system_python
        ? "当前使用本机 Python；换电脑时需要另行准备依赖"
        : "使用项目隔离环境，不读取系统 Python 的第三方包"
    : "启动时会检测实际执行环境与办公分析依赖";

  return (
    <section aria-labelledby="python-runtime-title" className="python-runtime-settings">
      <div className="python-runtime-title">
        <div>
          <strong id="python-runtime-title">Python 运行环境</strong>
          <span>{detail}</span>
        </div>
        <span className={`runtime-source ${status?.dependencies.ready ? "ready" : "warning"}`}>
          {status?.source_label ?? (error ? "检测失败" : "检测中")}
        </span>
      </div>
      <div className="python-runtime-grid">
        <div>
          <span>Python</span>
          <strong>{status ? `${status.implementation} ${status.python_version}` : "—"}</strong>
        </div>
        <div>
          <span>办公分析依赖</span>
          <strong className={status?.dependencies.ready ? "runtime-ok" : "runtime-warning"}>
            {dependencySummary}
          </strong>
        </div>
      </div>
      {status?.executable ? (
        <code className="python-runtime-path" title={status.executable}>
          {status.executable}
        </code>
      ) : null}
      {error ? <p className="python-runtime-error">{error}</p> : null}
      <button className="runtime-refresh" onClick={onRefresh} type="button">
        <RefreshCw /> 重新检测
      </button>
    </section>
  );
}

export function ModelVisionSetting({
  enabled,
  onChange,
}: {
  enabled: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <section className="model-capability-settings">
      <div className="window-setting-row">
        <div>
          <strong>支持视觉</strong>
          <span>开启后可向该模型发送 PNG、JPEG 和 WebP 图片；请确认模型本身支持视觉输入</span>
        </div>
        <button
          aria-checked={enabled}
          aria-label="支持视觉"
          className={`window-toggle ${enabled ? "active" : ""}`}
          onClick={() => onChange(!enabled)}
          role="switch"
          type="button"
        >
          <span />
        </button>
      </div>
    </section>
  );
}

export function WindowDisplaySettings({
  opacity,
  topmost,
  onOpacityChange,
  onTopmostChange,
}: {
  opacity: number;
  topmost: boolean;
  onOpacityChange: (value: number) => void;
  onTopmostChange: (value: boolean) => void;
}) {
  const opacityPercent = Math.round(normalizeWindowOpacity(opacity) * 100);
  return (
    <section aria-labelledby="window-display-title" className="window-display-settings">
      <div className="window-display-title">
        <div>
          <strong id="window-display-title">窗口显示</strong>
          <span>调整后立即生效，无需保存</span>
        </div>
      </div>
      <div className="window-setting-row">
        <div>
          <strong>窗口置顶</strong>
          <span>开启后聊天窗口会保持在其他窗口上方</span>
        </div>
        <button
          aria-checked={topmost}
          aria-label="窗口置顶"
          className={`window-toggle ${topmost ? "active" : ""}`}
          onClick={() => onTopmostChange(!topmost)}
          role="switch"
          type="button"
        >
          <span />
        </button>
      </div>
      <label className="window-opacity-setting">
        <span className="window-opacity-label">
          <strong>窗口不透明度</strong>
          <output>{opacityPercent}%</output>
        </span>
        <input
          aria-label="窗口不透明度"
          aria-valuetext={`${opacityPercent}%`}
          max="100"
          min="55"
          onChange={(event) => onOpacityChange(Number(event.target.value) / 100)}
          step="1"
          type="range"
          value={opacityPercent}
        />
        <span className="opacity-scale" aria-hidden="true">
          <span>55%</span>
          <span>100%</span>
        </span>
      </label>
    </section>
  );
}

const WINDOW_RESIZE_DIRECTIONS = [
  "top",
  "right",
  "bottom",
  "left",
  "top-left",
  "top-right",
  "bottom-left",
  "bottom-right",
] as const;

export function createWindowResizeMessage(direction: (typeof WINDOW_RESIZE_DIRECTIONS)[number]) {
  return { type: "begin-window-resize" as const, direction };
}

export function WindowResizeHandles() {
  return (
    <div aria-hidden="true" className="window-resize-handles">
      {WINDOW_RESIZE_DIRECTIONS.map((direction) => (
        <div
          className={`window-resize-handle ${direction}`}
          key={direction}
          onPointerDown={(event) => {
            if (event.button !== 0) return;
            event.preventDefault();
            window.chrome?.webview?.postMessage(createWindowResizeMessage(direction));
          }}
        />
      ))}
    </div>
  );
}

export function HistoryPanel({
  busy,
  chats,
  currentChatId,
  error,
  loading,
  onClose,
  onDelete,
  onNewChat,
  onOpen,
  onRefresh,
}: {
  busy: boolean;
  chats: ChatListItem[];
  currentChatId: string | null;
  error: string;
  loading: boolean;
  onClose: () => void;
  onDelete: (item: ChatListItem) => void;
  onNewChat: () => void;
  onOpen: (item: ChatListItem) => void;
  onRefresh: () => void;
}) {
  return (
    <section aria-label="历史对话管理" aria-modal="true" className="history-overlay" role="dialog">
      <header className="history-header">
        <div>
          <strong>历史对话</strong>
          <span>查看、继续使用或删除本机保存的对话</span>
        </div>
        <div className="history-header-actions">
          <IconButton label="刷新历史对话" onClick={onRefresh}>
            <RefreshCw className={loading ? "spin" : ""} />
          </IconButton>
          <IconButton label="关闭历史对话" onClick={onClose}>
            <X />
          </IconButton>
        </div>
      </header>
      <div className="history-toolbar">
        <span>{loading ? "正在读取…" : `共 ${chats.length} 个对话`}</span>
        <button className="history-new-chat" disabled={busy} onClick={onNewChat} type="button">
          <MessageSquarePlus /> 新对话
        </button>
      </div>
      {error ? <p className="history-error">{error}</p> : null}
      <div className="history-list">
        {!loading && !chats.length ? (
          <div className="history-empty">
            <HistoryIcon />
            <strong>还没有历史对话</strong>
            <span>发送第一条消息后会自动保存在这里。</span>
          </div>
        ) : null}
        {chats.map((item) => {
          const current = item.id === currentChatId;
          return (
            <article className={`history-item ${current ? "current" : ""}`} key={item.id}>
              <button
                aria-label={`继续对话：${item.title}`}
                className="history-open-chat"
                disabled={busy}
                onClick={() => onOpen(item)}
                type="button"
              >
                <span className="history-item-title">
                  <strong>{item.title || "未命名对话"}</strong>
                  {current ? <em>当前</em> : null}
                  {item.has_active_run ? <em className="running">进行中</em> : null}
                </span>
                <span className="history-preview">{item.last_message_preview || "暂无消息"}</span>
                <span className="history-meta">
                  {formatHistoryTime(item.updated_at)} · {item.message_count} 条消息
                </span>
              </button>
              <button
                aria-label={`删除对话：${item.title}`}
                className="history-delete-chat"
                disabled={busy || item.has_active_run}
                onClick={() => onDelete(item)}
                title={item.has_active_run ? "任务进行中，暂不能删除" : "删除对话"}
                type="button"
              >
                <Trash2 />
              </button>
            </article>
          );
        })}
      </div>
    </section>
  );
}

export function formatHistoryTime(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间未知";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function WindowControls({
  fullscreen,
  onExit,
  onHide,
  onHistory,
  onNewChat,
  onSettings,
  onToggleFullscreen,
}: {
  fullscreen: boolean;
  onExit: () => void;
  onHide: () => void;
  onHistory: () => void;
  onNewChat: () => void;
  onSettings: () => void;
  onToggleFullscreen: () => void;
}) {
  return (
    <div className="header-actions">
      <IconButton label="新对话" onClick={onNewChat}>
        <MessageSquarePlus />
      </IconButton>
      <IconButton label="历史对话" onClick={onHistory}>
        <HistoryIcon />
      </IconButton>
      <IconButton label="设置" onClick={onSettings}>
        <Settings />
      </IconButton>
      <IconButton label={fullscreen ? "退出全屏（Esc）" : "全屏"} onClick={onToggleFullscreen}>
        {fullscreen ? <Minimize2 /> : <Maximize2 />}
      </IconButton>
      <IconButton label="隐藏气泡（助手与后台继续运行）" onClick={onHide}>
        <X />
      </IconButton>
      <IconButton className="exit-button" label={`退出${PRODUCT_NAME}（关闭助手与后台）`} onClick={onExit}>
        <Power />
      </IconButton>
    </div>
  );
}

function IconButton({
  children,
  className = "",
  label,
  onClick,
}: {
  children: ReactNode;
  className?: string;
  label: string;
  onClick: () => void;
}) {
  return (
    <button aria-label={label} className={`icon-button ${className}`.trim()} onClick={onClick} title={label}>
      {children}
    </button>
  );
}

function asString(value: unknown) {
  return typeof value === "string" ? value : "";
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asMetadata(value: unknown): MessageMetadata | null {
  return asRecord(value) as MessageMetadata | null;
}

function asGeneratedFiles(value: unknown): GeneratedFile[] {
  return Array.isArray(value)
    ? value.filter((item): item is GeneratedFile => Boolean(asRecord(item)?.fileId))
    : [];
}

function asStatus(value: unknown): ChatMessage["status"] {
  return value === "streaming" || value === "error" ? value : "done";
}

function formatBytes(value: number) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function formatError(value: unknown) {
  if (value instanceof ApiError || value instanceof Error) return value.message;
  return "发生了未知错误";
}
