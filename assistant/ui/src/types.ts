export type ModelProfile = {
  id: string;
  name: string;
  base_url: string | null;
  model_name: string | null;
  has_api_key: boolean;
  office_system_prompt: string;
  system_prompt: string | null;
  supports_vision: boolean;
};

export type PythonRuntimeStatus = {
  source: "bundled" | "project-venv" | "virtualenv" | "configured" | "system" | "unavailable";
  source_label: string;
  uses_system_python: boolean;
  frozen: boolean;
  python_version: string;
  implementation: string;
  executable: string | null;
  dependencies: {
    ready: boolean;
    required_count: number;
    verified_count: number;
    required: string[];
  };
};

export type HealthStatus = {
  status: string;
  service: string;
  api_version: number;
  capabilities: Record<string, boolean>;
  ui: { ready: boolean };
  python_runtime: PythonRuntimeStatus;
};

export type GeneratedFile = {
  fileId: string;
  name: string;
  mimeType: string;
  fileType: string;
  size: number;
  sha256?: string;
  status: string;
};

export type Attachment = {
  fileId?: string;
  name: string;
  size: number;
  type: string;
  localFile?: File;
};

export type MessageMetadata = {
  attachments?: Attachment[];
  generatedFiles?: GeneratedFile[];
  officeAgent?: {
    status?: string;
    detail?: string;
    toolName?: string;
  };
  [key: string]: unknown;
};

export type ChatMessage = {
  id: string;
  chat_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  status: "done" | "streaming" | "error";
  type: string;
  metadata: MessageMetadata | null;
  created_at: string;
};

export type ChatDetail = {
  id: string;
  title: string;
  model_profile_id: string | null;
  messages: ChatMessage[];
};

export type ChatListItem = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  model_profile_id: string | null;
  message_count: number;
  last_message_preview: string | null;
  has_active_run: boolean;
};

export type RunStartResponse = {
  chat_id: string;
  user_message: ChatMessage;
  assistant_message: ChatMessage;
};

export type UploadedFileResponse = {
  file_id: string;
  filename: string;
  mime_type: string;
  size: number;
  file_type: string;
  summary: string;
};

export type SseEvent = { event: string; data: Record<string, unknown> };
