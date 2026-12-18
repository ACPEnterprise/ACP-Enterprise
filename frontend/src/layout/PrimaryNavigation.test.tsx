import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { navigationGroups } from "./navigation";
import { PrimaryNavigation } from "./PrimaryNavigation";

describe("PrimaryNavigation", () => {
  const preferenceMutations = {
    save: { mutateAsync: vi.fn(async (input) => ({ user_id: "user-1", company_id: "company-1", ...input, version: 1, updated_at: null })), isPending: false, isError: false },
    restore: { mutateAsync: vi.fn(async () => undefined), isPending: false, isError: false },
  };

  it("renders only operational links and derives active state from the route", () => {
    render(<MemoryRouter initialEntries={["/customers"]}><PrimaryNavigation groups={navigationGroups} /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "Operations" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Customers" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Mission Control" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("link", { name: "Dispatch" })).toHaveAttribute("href", "/dispatch");
    expect(screen.getByRole("link", { name: "Accounting" })).toHaveAttribute("href", "/accounting");
    expect(screen.getByRole("link", { name: "Engineering Factory" })).toHaveAttribute("href", "/engineering");
    expect(screen.queryByRole("link", { name: "Scheduling" })).not.toBeInTheDocument();
  });

  it("keeps every label inside the stable desktop navigation column", () => {
    render(<MemoryRouter><PrimaryNavigation groups={navigationGroups} /></MemoryRouter>);
    expect(screen.getByRole("link", { name: "Command Center" })).toHaveAttribute("href", "/command-center");
    expect(screen.getByRole("link", { name: "Mission Control" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Customers" })).toBeInTheDocument();
    expect(screen.getByLabelText("Settings, Coming Soon")).toBeInTheDocument();
  });

  it("supports moving links into More and restoring the default layout", async () => {
    render(<MemoryRouter><PrimaryNavigation groups={navigationGroups} preferenceMutations={preferenceMutations} /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Customize Navigation" }));
    fireEvent.click(screen.getByRole("button", { name: "Move Customers to More" }));
    fireEvent.click(screen.getByRole("button", { name: "Save layout" }));
    expect(preferenceMutations.save.mutateAsync).toHaveBeenCalledWith(expect.objectContaining({ more_item_ids: expect.arrayContaining(["customers"]) }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Customize Navigation" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Customize Navigation" }));
    fireEvent.click(screen.getByRole("button", { name: "Restore Default Layout" }));
    expect(preferenceMutations.restore.mutateAsync).toHaveBeenCalledTimes(1);
  });

  it("never resurrects a link removed by permission filtering from saved preferences", () => {
    const permittedGroups = navigationGroups
      .map((group) => ({
        ...group,
        items: group.items.filter((item) => item.id === "customers"),
      }))
      .filter((group) => group.items.length > 0);
    render(
      <MemoryRouter>
        <PrimaryNavigation
          groups={permittedGroups}
          items={permittedGroups.flatMap((group) => group.items)}
          preferences={{
            user_id: "user-1",
            company_id: "company-1",
            item_order: ["dispatch", "customers"],
            more_item_ids: ["dispatch"],
            version: 1,
            updated_at: null,
          }}
        />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "Customers" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Dispatch" })).not.toBeInTheDocument();
  });
});
