import { describe, expect, it } from "vitest";
import { consumeSse, parseSseBlock } from "./sse";

describe("SSE parser", () => {
  it("parses event and JSON data", () => {
    expect(parseSseBlock('event: delta\ndata: {"text":"绫音"}')).toEqual({
      event: "delta",
      data: { text: "绫音" },
    });
  });

  it("handles arbitrary byte chunks and observes done", async () => {
    const encoder = new TextEncoder();
    const chunks = [
      "event: snap",
      'shot\r\ndata: {"status":"streaming"}\r\n\r\nevent: delta\ndata: {"text":"OK"}\n',
      '\nevent: done\ndata: {"ok":true}\n\n',
    ];
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    });
    const events: string[] = [];
    const done = await consumeSse(new Response(stream, { status: 200 }), (event) => {
      events.push(event.event);
    });
    expect(events).toEqual(["snapshot", "delta", "done"]);
    expect(done).toBe(true);
  });
});
