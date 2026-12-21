import { describe, expect, it } from "vitest";

import { toolLabel } from "./approvals";

describe("toolLabel", () => {
  it("names the service and action", () => {
    expect(toolLabel("gmail__create_draft")).toBe("Gmail · create draft");
    expect(toolLabel("save_note")).toBe("save note");
  });
});
