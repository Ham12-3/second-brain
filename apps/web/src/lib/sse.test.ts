import { describe, expect, it } from "vitest";

import { SSEParser } from "./sse";

describe("SSEParser", () => {
  it("parses complete events", () => {
    const p = new SSEParser();
    expect(p.feed('event: text\ndata: {"text":"Hi"}\n\nevent: done\ndata: {}\n\n')).toEqual([
      { event: "text", data: '{"text":"Hi"}' },
      { event: "done", data: "{}" },
    ]);
  });

  it("buffers events split across chunks", () => {
    const p = new SSEParser();
    expect(p.feed("event: te")).toEqual([]);
    expect(p.feed('xt\ndata: {"text"')).toEqual([]);
    expect(p.feed(':"a"}\n')).toEqual([]);
    expect(p.feed("\n")).toEqual([{ event: "text", data: '{"text":"a"}' }]);
  });

  it("handles CRLF, comments and multi-line data", () => {
    const p = new SSEParser();
    expect(p.feed(": ping\r\n\r\ndata: one\r\ndata: two\r\n\r\n")).toEqual([
      { event: "message", data: "one\ntwo" },
    ]);
  });
});
