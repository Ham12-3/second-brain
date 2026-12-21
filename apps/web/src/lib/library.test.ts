import { describe, expect, it } from "vitest";

import { groupPara, humanise, splitFacts } from "./library";

describe("library helpers", () => {
  it("groups PARA counts in PARA order with refs by size", () => {
    const grouped = groupPara([
      { bucket: "resource", ref: null, count: 3 },
      { bucket: "project", ref: "Kestrel", count: 2 },
      { bucket: "project", ref: "Atlas", count: 5 },
      { bucket: "unsorted", ref: null, count: 1 },
    ]);
    expect(grouped.map((g) => g.bucket)).toEqual(["project", "resource", "unsorted"]);
    expect(grouped[0]).toEqual({
      bucket: "project",
      total: 7,
      refs: [
        { ref: "Atlas", count: 5 },
        { ref: "Kestrel", count: 2 },
      ],
    });
  });

  it("humanises predicates and splits facts", () => {
    expect(humanise("launch_date")).toBe("Launch date");
    const base = { id: "", predicate: "p", valid_from: null, valid_to: null, source_note_id: null };
    const { current, history } = splitFacts([
      { ...base, id: "a", value: "new", is_current: true },
      { ...base, id: "b", value: "old", is_current: false },
    ]);
    expect(current.map((f) => f.value)).toEqual(["new"]);
    expect(history.map((f) => f.value)).toEqual(["old"]);
  });
});
