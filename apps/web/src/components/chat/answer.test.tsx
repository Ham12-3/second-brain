import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Answer } from "./answer";

afterEach(cleanup);

const done = {
  run_id: "r",
  conversation_id: "c",
  answer: "You chose Postgres. Budget slips.",
  segments: [
    { text: "You chose Postgres.", sources: [1] },
    { text: " Budget slips.", sources: [2, 1] },
  ],
  sources: [
    { n: 1, note_id: "note-a", title: "Project Atlas", cited_texts: ["We chose Postgres."] },
    { n: 2, note_id: "note-b", title: "Finance", cited_texts: [] },
  ],
  stop_reason: "end_turn",
  cost_usd: "0",
};

describe("Answer", () => {
  it("links each citation marker to its note", () => {
    render(<Answer done={done} />);
    const markers = screen.getAllByRole("link", { name: /^Source \d/ });
    expect(markers.map((a) => a.textContent)).toEqual(["[1]", "[2]", "[1]"]);
    expect(markers[0].getAttribute("href")).toBe("/notes/note-a");
    expect(markers[0].getAttribute("title")).toBe("We chose Postgres.");
    expect(markers[1].getAttribute("href")).toBe("/notes/note-b");
  });

  it("lists sources by number and title", () => {
    render(<Answer done={done} />);
    const list = screen.getByRole("list", { name: "Sources" });
    expect(list.textContent).toContain("[1] Project Atlas");
    expect(list.textContent).toContain("[2] Finance");
  });

  it("shows no source list when nothing was cited", () => {
    render(
      <Answer done={{ ...done, segments: [{ text: "Not found.", sources: [] }], sources: [] }} />,
    );
    expect(screen.queryByRole("list", { name: "Sources" })).toBeNull();
  });
});
