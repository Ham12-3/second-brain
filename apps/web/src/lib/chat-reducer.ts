import type { ChatMessage, DoneEvent, ToolEvent } from "./chat-types";

type Assistant = Extract<ChatMessage, { role: "assistant" }>;

export function newAssistantMessage(): Assistant {
  return { role: "assistant", status: "streaming", liveText: "", tools: [] };
}

/** Apply one SSE event from /api/chat to the assistant message being streamed. */
export function applyEvent(message: Assistant, event: string, data: unknown): Assistant {
  switch (event) {
    case "text":
      return { ...message, liveText: message.liveText + (data as { text: string }).text };
    case "tool": {
      const tool = data as ToolEvent;
      if (tool.status === "started") return { ...message, tools: [...message.tools, tool] };
      const tools = [...message.tools];
      const index = tools.findLastIndex((t) => t.name === tool.name && t.status === "started");
      if (index >= 0) tools[index] = tool;
      return { ...message, tools };
    }
    case "done":
      return { ...message, status: "done", done: data as DoneEvent };
    case "error":
      return {
        ...message,
        status: "error",
        error: (data as { message?: string }).message ?? "Something went wrong.",
      };
    default:
      return message; // run, citation: not needed for rendering
  }
}

export function toolLabel(name: string): string {
  return name === "search_memory"
    ? "Searching notes"
    : name === "get_note"
      ? "Reading a note"
      : name;
}
