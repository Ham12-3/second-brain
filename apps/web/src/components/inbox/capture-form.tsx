"use client";

import { useActionState } from "react";

import { type ActionState, captureNote } from "@/app/inbox/actions";
import { Button } from "@/components/ui/button";

export function CaptureForm() {
  const [state, action, pending] = useActionState<ActionState, FormData>(captureNote, {
    error: null,
    message: null,
  });
  return (
    <form action={action} className="space-y-2">
      <label htmlFor="capture" className="text-sm font-medium">
        Save a note or a link
      </label>
      <div className="flex gap-2">
        <textarea
          id="capture"
          name="text"
          rows={2}
          required
          placeholder="Type a thought, or paste a link to save the page"
          className="border-input bg-background flex-1 resize-none rounded-md border px-3 py-2 text-sm"
        />
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : "Save"}
        </Button>
      </div>
      {state.error ? (
        <p role="alert" className="text-destructive text-sm">
          {state.error}
        </p>
      ) : state.message ? (
        <p className="text-muted-foreground text-sm">{state.message}</p>
      ) : null}
    </form>
  );
}
