import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { HealthStatus } from "./health-status";

afterEach(cleanup);

describe("HealthStatus", () => {
  it("shows the app name from the API, not a hard-coded one", () => {
    render(
      <HealthStatus health={{ status: "ok", app: "Cortex", version: "0.1.0", database: "ok" }} />,
    );
    expect(screen.getByRole("heading", { name: "Cortex" })).toBeDefined();
    expect(screen.getByText("All systems ok")).toBeDefined();
  });

  it("reports a degraded database", () => {
    render(
      <HealthStatus
        health={{ status: "degraded", app: "BrainOS", version: "0.1.0", database: "unavailable" }}
      />,
    );
    expect(screen.getByText("Degraded: database unavailable")).toBeDefined();
  });

  it("says when the API is unreachable", () => {
    render(<HealthStatus health={null} />);
    expect(screen.getByText(/API unreachable/)).toBeDefined();
  });
});
