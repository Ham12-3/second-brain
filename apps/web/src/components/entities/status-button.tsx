"use client";

import { useState, useTransition } from "react";

import { setCommitmentStatus, setTaskStatus } from "@/app/library-actions";
import { Button } from "@/components/ui/button";

export function DoneButton({ kind, id }: { kind: "commitment" | "task"; id: string }) {
  const [pending, start] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <span className="inline-flex items-center gap-2">
      <Button
        size="sm"
        variant="outline"
        disabled={pending}
        onClick={() =>
          start(async () => {
            setError(
              kind === "task"
                ? await setTaskStatus(id, "done")
                : await setCommitmentStatus(id, "done"),
            );
          })
        }
      >
        {pending ? "…" : "Done"}
      </Button>
      {error ? <span className="text-destructive text-xs">{error}</span> : null}
    </span>
  );
}
