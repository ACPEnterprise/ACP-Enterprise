import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiaResponseRenderer } from "./LiaResponseRenderer";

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

  it("renders unavailable financial values explicitly", () => {
    render(<LiaResponseRenderer text="Total operating costs are Unavailable." />);

    expect(screen.getByLabelText("Unavailable")).toBeVisible();
  });
});
