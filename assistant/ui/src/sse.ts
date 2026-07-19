import type { SseEvent } from "./types";

export function parseSseBlock(block: string): SseEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.replace(/\r/g, "").split("\n")) {
    if (line.startsWith("event:")) {
      event = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      data.push(line.slice(5).trimStart());
    }
  }
  if (!data.length) return null;
  try {
    const value = JSON.parse(data.join("\n"));
    return {
      event,
      data: value && typeof value === "object" ? (value as Record<string, unknown>) : {},
    };
  } catch {
    return null;
  }
}

export async function consumeSse(
  response: Response,
  onEvent: (event: SseEvent) => void | Promise<void>,
) {
  if (!response.ok) throw new Error(`SSE 请求失败（${response.status}）`);
  if (!response.body) throw new Error("浏览器没有提供 SSE 响应流");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let doneSeen = false;
  while (true) {
    const chunk = await reader.read();
    buffer += decoder.decode(chunk.value, { stream: !chunk.done }).replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const parsed = parseSseBlock(block);
      if (parsed) {
        if (parsed.event === "done") doneSeen = true;
        await onEvent(parsed);
      }
      boundary = buffer.indexOf("\n\n");
    }
    if (chunk.done) break;
  }
  if (buffer.trim()) {
    const parsed = parseSseBlock(buffer);
    if (parsed) {
      if (parsed.event === "done") doneSeen = true;
      await onEvent(parsed);
    }
  }
  return doneSeen;
}
