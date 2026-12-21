export type Source = {
  n: number;
  note_id: string;
  title: string;
  cited_texts: string[];
};

export type Segment = { text: string; sources: number[] };

export type DoneEvent = {
  run_id: string;
  conversation_id: string;
  answer: string;
  segments: Segment[];
  sources: Source[];
  stop_reason: string | null;
  cost_usd: string;
};

export type ToolEvent = { name: string; status: "started" | "done" | "error"; summary?: string };

export type ChatMessage =
  | { role: "user"; text: string }
  | {
      role: "assistant";
      status: "streaming" | "done" | "error";
      liveText: string;
      tools: ToolEvent[];
      done?: DoneEvent;
      error?: string;
    };
