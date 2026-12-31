import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiaResponseRenderer, LiaStructuredResponseRenderer } from "./LiaResponseRenderer";

describe("LiaResponseRenderer", () => {
  it("renders headings, paragraphs, emphasis, and lists from one response contract", () => {
    render(
      <LiaResponseRenderer
        text={"## Recommendation\n\nRevenue is **stable**.\n\n- Review overdue invoices\n- Confirm the next estimate"}
      />,
    );
    expect(screen.getByRole("heading", { name: "Recommendation" })).toBeVisible();
    expect(screen.getByText("stable")).toBeVisible();
    expect(screen.getByText("Review overdue invoices")).toBeVisible();
    expect(screen.getByText("Confirm the next estimate")).toBeVisible();
  });

  it("renders explicit unavailable values and typed totals without converting them to zero", () => {
    render(
      <LiaStructuredResponseRenderer
        blocks={[{
          type: "table",
          title: "Financial inputs",
          columns: [
            { key: "metric", label: "Metric", format: "text" },
            { key: "amount", label: "Amount", format: "currency" },
            { key: "rate", label: "Rate", format: "percent" },
          ],
          rows: [
            { metric: "Debt service", amount: null, rate: 4.5 },
          ],
          totals: { label: "Total", amount: null, rate: null },
        }]}
      />,
    );
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
    expect(screen.getByText("4.5%")).toBeVisible();
    expect(screen.getByText("Total")).toBeVisible();
    expect(screen.queryByText("$0.00")).not.toBeInTheDocument();
  });
});
