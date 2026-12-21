"use client";

import { useState, useTransition } from "react";

import { retryItem } from "@/app/inbox/actions";
import { Button } from "@/components/ui/button";

export function RetryButton({ itemId }: { itemId: string }) {
  const [pending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="flex shrink-0 flex-col items-end gap-1">
      <Button
        size="sm"
        variant="outline"
        disabled={pending}
        onClick={() =>
          startTransition(async () => {
            const result = await retryItem(itemId);
            setError(result.error);
          })
        }
      >
        {pending ? "Retrying…" : "Retry"}
      </Button>
      {error ? <span className="text-destructive text-xs">{error}</span> : null}
    </div>
  );
}
