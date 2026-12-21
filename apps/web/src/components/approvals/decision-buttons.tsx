"use client";

import { useState, useTransition } from "react";

import { decide } from "@/app/approvals/actions";
import { Button } from "@/components/ui/button";

export function DecisionButtons({ id }: { id: string }) {
  const [pending, start] = useTransition();
  const [result, setResult] = useState<{ error: string | null; message: string | null } | null>(
    null,
  );
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        size="sm"
        disabled={pending}
        onClick={() => start(async () => setResult(await decide(id, true)))}
      >
        {pending ? "Working…" : "Approve"}
      </Button>
      <Button
        size="sm"
        variant="outline"
        disabled={pending}
        onClick={() => start(async () => setResult(await decide(id, false)))}
      >
        Reject
      </Button>
      {result?.error ? (
        <span role="alert" className="text-destructive text-sm">
          {result.error}
        </span>
      ) : result?.message ? (
        <span className="text-muted-foreground text-sm">{result.message}</span>
      ) : null}
    </div>
  );
}
