import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { PreviewSample } from "@/types/sqldev";
import { ResultGrid } from "./result-grid";

function sample(overrides: Partial<PreviewSample> = {}): PreviewSample {
  return { columns: ["id"], rows: [[1]], row_count: 1, truncated: false, ...overrides };
}

describe("ResultGrid — API sample banner", () => {
  it("shows no banner for a database preview", () => {
    render(<ResultGrid sample={sample()} />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("says the result covers a sample when a table wasn't read in full", () => {
    render(
      <ResultGrid
        sample={sample({
          source_sample: {
            tables: {
              "api.orders": { records: 10000, complete: false },
              "api.customers": { records: 40, complete: true },
            },
            requests: 12,
            elapsed_ms: 900,
          },
        })}
      />
    );
    expect(screen.getByRole("status")).toHaveTextContent("Computed on a sample of the API's records");
    expect(screen.getByRole("status")).toHaveTextContent("api.orders: 10,000 records");
    expect(screen.getByRole("status")).not.toHaveTextContent("api.customers");
  });

  it("says when values didn't fit their column type", () => {
    render(
      <ResultGrid
        sample={sample({
          source_sample: {
            tables: { "api.orders": { records: 3, complete: true, values_dropped: 2 } },
            requests: 1,
            elapsed_ms: 10,
          },
        })}
      />
    );
    expect(screen.getByRole("status")).toHaveTextContent("2 values didn't fit their column's type");
  });

  it("stays silent for a complete API read", () => {
    render(
      <ResultGrid
        sample={sample({
          source_sample: { tables: { "api.orders": { records: 3, complete: true } }, requests: 1, elapsed_ms: 10 },
        })}
      />
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
