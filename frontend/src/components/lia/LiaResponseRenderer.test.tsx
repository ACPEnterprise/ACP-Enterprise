import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiaResponseRenderer } from "./LiaResponseRenderer";

describe("LiaResponseRenderer", () => {
  it("renders headings, emphasis, lists, and financial tables", () => {
    render(<LiaResponseRenderer text={"## Recommendation\n\nRevenue is **stable**.\n\n- Review overdue invoices\n- Confirm the next estimate\n\n| Month | Revenue |\n| --- | ---: |\n| January | $12,500.00 |"} />);
    expect(screen.getByRole("heading", { name: "Recommendation" })).toBeVisible();
    expect(screen.getByText("stable")).toBeVisible();
    expect(screen.getByText("Review overdue invoices")).toBeVisible();
    expect(screen.getByRole("table")).toBeVisible();
    expect(screen.getByText("$12,500.00")).toBeVisible();
  });
});
