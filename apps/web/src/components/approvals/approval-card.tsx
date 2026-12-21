import { type Approval, STATUS_TEXT, toolLabel } from "@/lib/approvals";

import { DecisionButtons } from "./decision-buttons";

function when(value: string | null): string {
  return value
    ? new Date(value).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })
    : "";
}

export function ApprovalCard({ approval }: { approval: Approval }) {
  const isPending = approval.status === "pending";
  return (
    <article className="space-y-3 rounded-md border p-4" aria-label={toolLabel(approval.tool_name)}>
      <header className="flex items-baseline justify-between gap-3">
        <h2 className="font-medium">{toolLabel(approval.tool_name)}</h2>
        <span className="text-muted-foreground text-xs">
          {STATUS_TEXT[approval.status]}
          {approval.decided_via ? ` · via ${approval.decided_via}` : ""}
        </span>
      </header>
      <pre className="bg-muted rounded p-3 font-sans text-sm whitespace-pre-wrap">
        {approval.preview}
      </pre>
      <details className="text-sm">
        <summary className="text-muted-foreground cursor-pointer">Exact request</summary>
        <pre className="mt-2 overflow-x-auto text-xs">
          {JSON.stringify(approval.arguments, null, 2)}
        </pre>
      </details>
      <p className="text-muted-foreground text-xs">
        Requested {when(approval.created_at)}
        {isPending && approval.expires_at ? ` · expires ${when(approval.expires_at)}` : ""}
        {approval.decided_at ? ` · decided ${when(approval.decided_at)}` : ""}
      </p>
      {approval.audit ? (
        <p
          className={approval.audit.outcome === "success" ? "text-sm" : "text-destructive text-sm"}
        >
          {approval.audit.outcome === "success"
            ? `Result: ${approval.audit.result_summary ?? "done"}`
            : `Error: ${approval.audit.error ?? "failed"}`}
        </p>
      ) : null}
      {isPending ? <DecisionButtons id={approval.id} /> : null}
    </article>
  );
}
