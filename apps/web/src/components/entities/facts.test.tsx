import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Facts } from "./facts";

afterEach(cleanup);

describe("Facts", () => {
  it("shows current facts and keeps superseded ones as history", () => {
    render(
      <Facts
        facts={[
          {
            id: "a",
            predicate: "launch_date",
            value: "2026-09-15",
            is_current: true,
            valid_from: "2026-04-14T00:00:00Z",
            valid_to: null,
            source_note_id: "n2",
          },
          {
            id: "b",
            predicate: "launch_date",
            value: "2026-06-30",
            is_current: false,
            valid_from: "2026-01-12T00:00:00Z",
            valid_to: "2026-04-14T00:00:00Z",
            source_note_id: "n1",
          },
        ]}
      />,
    );
    const current = screen.getByLabelText("Current facts");
    expect(current.textContent).toContain("Launch date");
    expect(current.textContent).toContain("2026-09-15");
    expect(current.textContent).not.toContain("2026-06-30");
    expect(screen.getByText("History (1)")).toBeDefined();
    expect(screen.getByLabelText("Fact history").textContent).toContain("2026-06-30");
    expect(screen.getAllByRole("link", { name: "source" })[1].getAttribute("href")).toBe(
      "/notes/n1",
    );
  });

  it("says when nothing is known", () => {
    render(<Facts facts={[]} />);
    expect(screen.getByText("No facts yet.")).toBeDefined();
  });
});
