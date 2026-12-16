import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { ContactForm } from "./ContactForm";

it("keeps office-only contacts separate from mobile recipients on edit", async () => {
  const user = userEvent.setup();
  const save = vi.fn();
  render(<ContactForm contact={{
    id: "contact", customer_id: "customer", first_name: "Lee", last_name: "Smith",
    phone: null, office_phone: "555-1234", email: null, relationship_or_role: null,
    can_approve_work: false, is_preferred: false, archived_at: null, created_at: "", updated_at: "",
  }} isSaving={false} onSubmit={save} onCancel={vi.fn()} />);
  expect(screen.getByLabelText("Office phone")).toHaveValue("555-1234");
  expect(screen.getByLabelText("Mobile phone")).toHaveValue("");
  await user.clear(screen.getByLabelText("Last name"));
  await user.click(screen.getByText("Save contact"));
  expect(save).not.toHaveBeenCalled();
  await user.type(screen.getByLabelText("Last name"), "Jones");
  await user.click(screen.getByText("Save contact"));
  expect(save).toHaveBeenCalledWith(expect.objectContaining({ phone: null, office_phone: "555-1234", last_name: "Jones" }));
});
