"use client";

import { useState, useTransition } from "react";

import { writeNow } from "@/app/briefs/actions";
import { Button } from "@/components/ui/button";
import { type BriefKind, KIND_LABEL } from "@/lib/briefs";

export function WriteNowButton({ kind }: { kind: BriefKind }) {
  const [pending, start] = useTransition();
  const [state, setState] = useState<{ error: string | null } | null>(null);
  return (
    <span className="inline-flex items-center gap-2">
      <Button
        size="sm"
        variant="outline"
        disabled={pending}
        onClick={() => start(async () => setState(await writeNow(kind)))}
      >
        {pending ? "Queuing…" : `${KIND_LABEL[kind]} now`}
      </Button>
      {state?.error ? (
        <span role="alert" className="text-destructive text-sm">
          {state.error}
        </span>
      ) : state ? (
        <span className="text-muted-foreground text-sm">Queued: it appears here shortly.</span>
      ) : null}
    </span>
  );
}
