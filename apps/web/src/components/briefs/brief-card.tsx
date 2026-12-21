import { Answer } from "@/components/chat/answer";
import { type Brief, KIND_LABEL } from "@/lib/briefs";

function when(value: string) {
  return new Date(value).toLocaleString("en-GB", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Europe/London",
  });
}

export function BriefCard({ brief }: { brief: Brief }) {
  return (
    <article className="space-y-3 rounded-lg border p-4" aria-label={brief.title}>
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-medium">{brief.title}</h2>
        <span className="text-muted-foreground text-xs">
          {KIND_LABEL[brief.kind]} · {when(brief.updated_at)}
          {brief.delivered_at ? " · sent to Telegram" : ""}
        </span>
      </header>
      {brief.status === "failed" ? (
        <p role="alert" className="text-destructive text-sm">
          Couldn&apos;t write this one: {brief.error ?? "unknown error"}. Use the button above to
          try again.
        </p>
      ) : (
        <Answer done={brief} />
      )}
    </article>
  );
}
