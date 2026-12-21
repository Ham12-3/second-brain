import { describe, expect, it } from "vitest";

import { applyEvent, newAssistantMessage } from "./chat-reducer";

describe("applyEvent", () => {
  it("accumulates text and tracks tool status", () => {
    let m = newAssistantMessage();
    m = applyEvent(m, "text", { text: "Let me " });
    m = applyEvent(m, "text", { text: "check." });
    m = applyEvent(m, "tool", { name: "search_memory", status: "started" });
    m = applyEvent(m, "tool", { name: "search_memory", status: "done", summary: "3 chunks" });
    expect(m.liveText).toBe("Let me check.");
    expect(m.tools).toEqual([{ name: "search_memory", status: "done", summary: "3 chunks" }]);
    expect(m.status).toBe("streaming");
  });

  it("finishes with the structured answer", () => {
    const done = {
      run_id: "r",
      conversation_id: "c",
      answer: "Postgres.",
      segments: [{ text: "Postgres.", sources: [1] }],
      sources: [{ n: 1, note_id: "n1", title: "Atlas", cited_texts: ["We chose Postgres."] }],
      stop_reason: "end_turn",
      cost_usd: "0.01",
    };
    const m = applyEvent(newAssistantMessage(), "done", done);
    expect(m.status).toBe("done");
    expect(m.done).toEqual(done);
  });

  it("records errors and ignores unknown events", () => {
    const m = applyEvent(newAssistantMessage(), "error", { message: "boom" });
    expect(m).toMatchObject({ status: "error", error: "boom" });
    expect(applyEvent(m, "citation", {})).toBe(m);
  });
});
