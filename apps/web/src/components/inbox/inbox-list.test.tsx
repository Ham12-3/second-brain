import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { InboxItem } from "@/lib/inbox";

import { InboxList } from "./inbox-list";

vi.mock("@/app/inbox/actions", () => ({ retryItem: vi.fn() }));

afterEach(cleanup);

const item = (over: Partial<InboxItem>): InboxItem => ({
  id: "i1",
  status: "processed",
  kind: "telegram",
  content_type: "text/uri-list",
  label: "How we scaled Postgres",
  captured_at: "2026-12-21T10:00:00Z",
  processed_at: "2026-12-21T10:00:05Z",
  attempts: 1,
  error: null,
  note_id: "n1",
  note_title: "How we scaled Postgres",
  retryable: false,
  ...over,
});

describe("InboxList", () => {
  it("links filed items to their note", () => {
    render(<InboxList items={[item({})]} />);
    expect(screen.getByRole("link", { name: "How we scaled Postgres" }).getAttribute("href")).toBe(
      "/notes/n1",
    );
    expect(screen.getByText("Filed")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("shows the error and a retry button for failed items", () => {
    render(
      <InboxList
        items={[
          item({
            id: "i2",
            status: "failed",
            note_id: null,
            label: "https://x.test/a",
            error: "ExtractionError: The page could not be fetched (url_not_accessible).",
            retryable: true,
            attempts: 3,
          }),
        ]}
      />,
    );
    expect(screen.getByText("The page could not be fetched (url_not_accessible).")).toBeDefined();
    expect(screen.getByRole("button", { name: "Retry" })).toBeDefined();
    expect(screen.getByText(/3 attempts/)).toBeDefined();
  });

  it("says when the inbox is empty", () => {
    render(<InboxList items={[]} />);
    expect(screen.getByText("Nothing here yet.")).toBeDefined();
  });
});
