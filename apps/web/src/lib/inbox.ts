export type InboxStatus = "inbox" | "processing" | "processed" | "failed";

export type InboxItem = {
  id: string;
  status: InboxStatus;
  kind: string;
  content_type: string;
  label: string;
  captured_at: string;
  processed_at: string | null;
  attempts: number;
  error: string | null;
  note_id: string | null;
  note_title: string | null;
  retryable: boolean;
};

export const STATUS_LABEL: Record<InboxStatus, string> = {
  inbox: "Queued",
  processing: "Processing",
  processed: "Filed",
  failed: "Failed",
};

export function kindLabel(item: Pick<InboxItem, "content_type" | "kind">): string {
  const type =
    item.content_type === "text/uri-list"
      ? "Link"
      : item.content_type === "application/pdf"
        ? "PDF"
        : "Note";
  return item.kind === "telegram" ? `${type} · Telegram` : type;
}

export function isPending(items: InboxItem[]): boolean {
  return items.some((i) => i.status === "inbox" || i.status === "processing");
}

/** Error text is stored as "ExceptionName: message"; show only the message. */
export function friendlyError(error: string | null): string | null {
  if (!error) return null;
  const match = /^[A-Za-z]+(?:Error|Exception)?: ([\s\S]*)$/.exec(error);
  return match ? match[1] : error;
}
