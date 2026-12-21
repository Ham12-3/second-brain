export type Audit = {
  id: string;
  approval_id: string | null;
  tool_name: string;
  outcome: "success" | "failure";
  result_summary: string | null;
  error: string | null;
  arguments: Record<string, unknown>;
  executed_at: string;
};

export type Approval = {
  id: string;
  tool_name: string;
  risk_level: string;
  preview: string;
  arguments: Record<string, unknown>;
  status: "pending" | "approved" | "rejected" | "expired" | "executed" | "failed";
  run_id: string | null;
  created_at: string;
  expires_at: string | null;
  decided_at: string | null;
  decided_via: string | null;
  notified_at: string | null;
  audit: Audit | null;
};

/** "gmail__create_draft" -> "Gmail · create draft" */
export function toolLabel(name: string): string {
  const [server, tool] = name.includes("__") ? name.split("__", 2) : ["", name];
  const pretty = tool.replace(/_/g, " ");
  return server ? `${server.charAt(0).toUpperCase()}${server.slice(1)} · ${pretty}` : pretty;
}

export const STATUS_TEXT: Record<Approval["status"], string> = {
  pending: "Waiting for you",
  approved: "Approved, running",
  rejected: "Rejected",
  expired: "Expired",
  executed: "Done",
  failed: "Failed",
};
