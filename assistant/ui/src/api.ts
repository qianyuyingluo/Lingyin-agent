import type {
  ChatDetail,
  ChatListItem,
  HealthStatus,
  ModelProfile,
  RunStartResponse,
  UploadedFileResponse,
} from "./types";

export class ApiError extends Error {
  status?: number;
  code?: string;

  constructor(message: string, status?: number, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export async function getModels(signal?: AbortSignal) {
  return request<ModelProfile[]>("/api/models", { signal });
}

export async function getHealth(signal?: AbortSignal) {
  return request<HealthStatus>("/api/health", { signal, cache: "no-store" });
}

export async function createModel(input: {
  name: string;
  base_url: string | null;
  model_name: string | null;
  api_key: string | null;
  office_system_prompt: string;
  system_prompt: string | null;
  supports_vision: boolean;
}) {
  return request<ModelProfile>("/api/models", {
    method: "POST",
    body: JSON.stringify({
      ...input,
      supports_stream: true,
      supports_tools: true,
    }),
  });
}

export async function updateModel(
  id: string,
  input: {
    name: string;
    base_url: string | null;
    model_name: string | null;
    api_key?: string | null;
    office_system_prompt: string;
    system_prompt: string | null;
    supports_vision: boolean;
  },
) {
  return request<ModelProfile>(`/api/models/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify({
      ...input,
      supports_stream: true,
      supports_tools: true,
    }),
  });
}

export async function deleteModel(id: string) {
  return request<{ ok: boolean }>(`/api/models/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function testModel(id: string) {
  return request<{ ok: boolean; response: string; tool_calling_supported?: boolean }>(
    "/api/models/test",
    {
      method: "POST",
      body: JSON.stringify({ model_profile_id: id }),
    },
  );
}

export async function getChat(id: string, signal?: AbortSignal) {
  return request<ChatDetail>(`/api/chats/${encodeURIComponent(id)}`, { signal });
}

export async function getChats(signal?: AbortSignal) {
  return request<ChatListItem[]>("/api/chats", { signal });
}

export async function deleteChat(id: string) {
  return request<{ ok: boolean }>(`/api/chats/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function uploadFile(file: File) {
  const body = new FormData();
  body.append("file", file);
  const response = await fetch("/api/files/upload", { method: "POST", body });
  return parse<UploadedFileResponse>(response);
}

export async function startRun(input: {
  chat_id: string | null;
  model_profile_id: string;
  message: string;
  file_ids: string[];
  image_file_ids: string[];
}) {
  return request<RunStartResponse>("/api/runs/chat", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function openRunStream(messageId: string, signal?: AbortSignal) {
  return fetch(`/api/runs/messages/${encodeURIComponent(messageId)}/stream`, { signal });
}

export function downloadUrl(fileId: string) {
  return `/api/files/${encodeURIComponent(fileId)}`;
}

async function request<T>(path: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers });
  return parse<T>(response);
}

async function parse<T>(response: Response): Promise<T> {
  if (response.ok) {
    return (await response.json()) as T;
  }
  let message = `请求失败（${response.status}）`;
  let code: string | undefined;
  try {
    const payload = (await response.json()) as {
      message?: string;
      code?: string;
      error?: { message?: string; code?: string };
      detail?: string;
    };
    message = payload.message || payload.error?.message || payload.detail || message;
    code = payload.code || payload.error?.code;
  } catch {
    // Keep the safe status-only fallback.
  }
  throw new ApiError(message, response.status, code);
}
