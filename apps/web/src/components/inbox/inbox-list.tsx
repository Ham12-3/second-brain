import Link from "next/link";

import { friendlyError, type InboxItem, kindLabel, STATUS_LABEL } from "@/lib/inbox";

import { RetryButton } from "./retry-button";

const STATUS_STYLE: Record<InboxItem["status"], string> = {
  inbox: "bg-muted text-muted-foreground",
  processing: "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200",
  processed: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
  failed: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
};

export function InboxList({ items }: { items: InboxItem[] }) {
  if (items.length === 0) {
    return <p className="text-muted-foreground">Nothing here yet.</p>;
  }
  return (
    <ul className="divide-y rounded-md border" aria-label="Inbox items">
      {items.map((item) => {
        const error = friendlyError(item.error);
        return (
          <li key={item.id} className="flex items-start gap-3 p-3">
            <div className="min-w-0 flex-1 space-y-1">
              <p className="truncate font-medium">
                {item.note_id ? (
                  <Link href={`/notes/${item.note_id}`} className="hover:underline">
                    {item.label}
                  </Link>
                ) : (
                  item.label
                )}
              </p>
              <p className="text-muted-foreground text-xs">
                {kindLabel(item)} ·{" "}
                {new Date(item.captured_at).toLocaleString("en-GB", {
                  dateStyle: "medium",
                  timeStyle: "short",
                })}
                {item.attempts > 1 ? ` · ${item.attempts} attempts` : ""}
              </p>
              {error ? (
                <p className="text-destructive text-sm" role="status">
                  {error}
                </p>
              ) : null}
            </div>
            <span className={`shrink-0 rounded px-2 py-0.5 text-xs ${STATUS_STYLE[item.status]}`}>
              {STATUS_LABEL[item.status]}
            </span>
            {item.retryable && item.status === "failed" ? <RetryButton itemId={item.id} /> : null}
          </li>
        );
      })}
    </ul>
  );
}
