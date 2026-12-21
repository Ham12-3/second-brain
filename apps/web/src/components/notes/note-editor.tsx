"use client";

import { useActionState, useState } from "react";

import { type EditState, updateNote } from "@/app/library-actions";
import { Button } from "@/components/ui/button";
import type { NoteDetail } from "@/lib/library";

export function NoteEditor({ note }: { note: NoteDetail }) {
  const [open, setOpen] = useState(false);
  const [state, action, pending] = useActionState<EditState, FormData>(
    updateNote.bind(null, note.id),
    { error: null, message: null },
  );
  if (!open) {
    return (
      <div className="flex items-center gap-3">
        <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
          Edit
        </Button>
        {state.message ? (
          <span className="text-muted-foreground text-sm">{state.message}</span>
        ) : null}
      </div>
    );
  }
  return (
    <form
      action={async (formData) => {
        await action(formData);
        setOpen(false);
      }}
      className="space-y-3 rounded-md border p-4"
    >
      <label className="block space-y-1 text-sm">
        <span className="font-medium">Title</span>
        <input
          name="title"
          defaultValue={note.title}
          className="border-input bg-background w-full rounded-md border px-3 py-2"
        />
      </label>
      <div className="flex gap-3">
        <label className="block flex-1 space-y-1 text-sm">
          <span className="font-medium">PARA</span>
          <select
            name="para_bucket"
            defaultValue={note.para_bucket ?? ""}
            className="border-input bg-background w-full rounded-md border px-3 py-2"
          >
            <option value="">(leave as is)</option>
            <option value="project">Project</option>
            <option value="area">Area</option>
            <option value="resource">Resource</option>
            <option value="archive">Archive</option>
          </select>
        </label>
        <label className="block flex-1 space-y-1 text-sm">
          <span className="font-medium">Project / area</span>
          <input
            name="para_ref"
            defaultValue={note.para_ref ?? ""}
            className="border-input bg-background w-full rounded-md border px-3 py-2"
          />
        </label>
      </div>
      <label className="block space-y-1 text-sm">
        <span className="font-medium">Text (markdown)</span>
        <textarea
          name="body"
          defaultValue={note.body}
          rows={16}
          className="border-input bg-background w-full rounded-md border px-3 py-2 font-mono text-sm"
        />
      </label>
      {state.error ? (
        <p role="alert" className="text-destructive text-sm">
          {state.error}
        </p>
      ) : null}
      <div className="flex gap-2">
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : "Save"}
        </Button>
        <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      <p className="text-muted-foreground text-xs">
        Setting PARA by hand stops automatic re-filing for this note. The previous version is kept.
      </p>
    </form>
  );
}
