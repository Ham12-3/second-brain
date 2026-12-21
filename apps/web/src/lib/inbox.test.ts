import { describe, expect, it } from "vitest";

import { friendlyError, isPending, kindLabel } from "./inbox";

describe("inbox helpers", () => {
  it("labels kinds and sources", () => {
    expect(kindLabel({ content_type: "text/uri-list", kind: "telegram" })).toBe("Link · Telegram");
    expect(kindLabel({ content_type: "application/pdf", kind: "manual" })).toBe("PDF");
    expect(kindLabel({ content_type: "text/markdown", kind: "vault_import" })).toBe("Note");
  });

  it("strips exception names from errors", () => {
    expect(
      friendlyError("ExtractionError: The page could not be fetched (url_not_accessible)."),
    ).toBe("The page could not be fetched (url_not_accessible).");
    expect(friendlyError("plain message")).toBe("plain message");
    expect(friendlyError(null)).toBeNull();
  });

  it("knows when items are still pending", () => {
    const base = {
      id: "1",
      kind: "manual",
      content_type: "text/markdown",
      label: "x",
      captured_at: "",
      processed_at: null,
      attempts: 0,
      error: null,
      note_id: null,
      note_title: null,
      retryable: false,
    };
    expect(isPending([{ ...base, status: "processed" }])).toBe(false);
    expect(
      isPending([
        { ...base, status: "processed" },
        { ...base, status: "processing" },
      ]),
    ).toBe(true);
  });
});
