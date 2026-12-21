"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { applyEvent, newAssistantMessage, toolLabel } from "@/lib/chat-reducer";
import type { ChatMessage } from "@/lib/chat-types";
import { SSEParser } from "@/lib/sse";

import { Answer } from "./answer";

export function Chat() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const conversationId = useRef<string | null>(null);
  const router = useRouter();

  function updateLast(update: (m: Extract<ChatMessage, { role: "assistant" }>) => ChatMessage) {
    setMessages((prev) => {
      const last = prev.at(-1);
      if (!last || last.role !== "assistant") return prev;
      return [...prev.slice(0, -1), update(last)];
    });
  }

  async function send(event?: FormEvent) {
    event?.preventDefault();
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setBusy(true);
    setMessages((prev) => [...prev, { role: "user", text }, newAssistantMessage()]);

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, conversation_id: conversationId.current }),
      });
      if (res.status === 401) {
        router.push("/login");
        return;
      }
      if (!res.ok || !res.body) {
        const detail = (await res.json().catch(() => ({}))) as { detail?: string };
        throw new Error(detail.detail ?? `Request failed (${res.status})`);
      }
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      const parser = new SSEParser();
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const ev of parser.feed(value)) {
          const data: unknown = JSON.parse(ev.data);
          if (ev.event === "run") {
            conversationId.current = (data as { conversation_id: string }).conversation_id;
          }
          updateLast((m) => applyEvent(m, ev.event, data));
        }
      }
      updateLast((m) =>
        m.status === "streaming" ? { ...m, status: "error", error: "Connection closed early." } : m,
      );
    } catch (err) {
      updateLast((m) => applyEvent(m, "error", { message: (err as Error).message }));
    } finally {
      setBusy(false);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  }

  function newChat() {
    conversationId.current = null;
    setMessages([]);
  }

  return (
    <div className="flex flex-1 flex-col gap-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold tracking-tight">Ask your notes</h1>
        <Button variant="outline" size="sm" onClick={newChat} disabled={busy}>
          New chat
        </Button>
      </div>

      <ol className="flex flex-1 flex-col gap-4" aria-live="polite">
        {messages.map((message, i) =>
          message.role === "user" ? (
            <li key={i} className="bg-muted self-end rounded-lg px-4 py-2 whitespace-pre-wrap">
              {message.text}
            </li>
          ) : (
            <li key={i} className="space-y-2">
              {message.tools.length > 0 && message.status === "streaming" ? (
                <p className="text-muted-foreground text-sm">
                  {toolLabel(message.tools.at(-1)!.name)}…
                </p>
              ) : null}
              {message.status === "done" && message.done ? (
                <Answer done={message.done} />
              ) : (
                <p className="leading-relaxed whitespace-pre-wrap">
                  {message.liveText || (message.status === "streaming" ? "Thinking…" : "")}
                </p>
              )}
              {message.status === "error" ? (
                <p role="alert" className="text-destructive text-sm">
                  {message.error}
                </p>
              ) : null}
            </li>
          ),
        )}
      </ol>

      <form onSubmit={send} className="bg-background sticky bottom-0 flex gap-2 py-3">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Ask anything you've saved…"
          rows={2}
          aria-label="Message"
          className="border-input bg-background flex-1 resize-none rounded-md border px-3 py-2 text-sm"
        />
        <Button type="submit" disabled={busy || !input.trim()}>
          {busy ? "…" : "Send"}
        </Button>
      </form>
    </div>
  );
}
