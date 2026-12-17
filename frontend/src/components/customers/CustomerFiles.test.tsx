import { createHash, webcrypto } from "node:crypto";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiClient } from "../../api/client";
import { CustomerFiles } from "./CustomerFiles";

vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }));
vi.mock("../../auth", () => ({ useAuth: () => ({ activeCompany: { default_branch_id: "branch" } }) }));

const file = { id: "photo", customer_id: "customer", branch_id: "branch", filename: "yard.jpg",
  media_type: "image/jpeg", size_bytes: 3, created_at: "2026-01-01T00:00:00Z",
  sha256: createHash("sha256").update("abc").digest("hex") };
const page = { data: { items: [file], has_more: false } };
function photo(text: string) {
  const body = new File([text], "yard.jpg", { type: "image/jpeg" });
  Object.defineProperty(body, "arrayBuffer", { value: async () => new TextEncoder().encode(text).buffer });
  return body;
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("crypto", webcrypto);
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:photo") });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
});
afterEach(() => { vi.unstubAllGlobals(); });

it("keeps downloads scoped, verifies all bytes before showing a photo and revokes the URL", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(page).mockResolvedValueOnce({ data: photo("bad") })
    .mockResolvedValueOnce({ data: photo("abc") }).mockResolvedValueOnce(page);
  const view = render(<CustomerFiles customerId="customer" canManage={false} />);
  expect(screen.queryByText("Add photo or document")).toBeNull();
  fireEvent.click(await screen.findByText("View photo"));
  expect(await screen.findByText(/integrity check failed/)).toBeInTheDocument();
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("View photo"));
  expect(await screen.findByRole("img")).toHaveAttribute("src","blob:photo");
  expect(screen.getByRole("link")).toHaveAttribute("download","yard.jpg");
  expect(apiClient.get).toHaveBeenLastCalledWith("/api/v1/customers/customer/files/photo", expect.objectContaining({ params: { branch_id:"branch" } }));
  view.rerender(<CustomerFiles customerId="other" canManage={false} />);
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:photo");
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  expect(screen.queryByText("yard.jpg")).toBeNull();
});

it("uploads exact bytes for the current customer, handles retries and refreshes the list", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [], has_more: false } }).mockResolvedValueOnce(page);
  vi.mocked(apiClient.post).mockResolvedValueOnce({ data:file, status:200 });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("No files saved here yet.");
  const picker = screen.getByLabelText("Choose customer file");
  fireEvent.change(picker, {target:{files:[new File(["data"], "bad.html")]}});
  expect(apiClient.post).not.toHaveBeenCalled();
  const body = photo("abc");
  fireEvent.change(picker, {target:{files:[body]}});
  expect(await screen.findByText("Already saved as yard.jpg.")).toBeInTheDocument();
  expect(apiClient.post).toHaveBeenCalledWith("/api/v1/customers/customer/files",body,expect.objectContaining({
    params:{branch_id:"branch"}, headers:expect.objectContaining({"X-Content-SHA256":file.sha256,"X-File-Name":"yard.jpg"}),
  }));
  expect(await screen.findByText("yard.jpg")).toBeInTheDocument();
});

it("pages files and clears the listing when permission expires", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items:[file], has_more:true } })
    .mockResolvedValueOnce(page).mockRejectedValueOnce({ response:{status:403} });
  render(<CustomerFiles customerId="customer" canManage />);
  fireEvent.click(await screen.findByText("More files"));
  await screen.findByText("Previous files");
  expect(apiClient.get).toHaveBeenLastCalledWith(expect.any(String),expect.objectContaining({params:{branch_id:"branch",page:2}}));
  fireEvent.click(screen.getByText("View photo"));
  await waitFor(() => expect(screen.queryByText("yard.jpg")).toBeNull());
  expect(screen.getByRole("button", { name: "Add photo or document" })).toBeDisabled();
});

it("searches all file pages, resets pagination and clears an empty match", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [file], has_more: true } })
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ data: { items: [], has_more: false } })
    .mockResolvedValueOnce(page);
  render(<CustomerFiles customerId="customer" canManage={false} />);
  fireEvent.click(await screen.findByText("More files"));
  await screen.findByText("Previous files");
  fireEvent.change(screen.getByLabelText("File name"), { target: { value: " Permit " } });
  fireEvent.click(screen.getByText("Search files"));
  expect(await screen.findByText("No files match this name.")).toBeVisible();
  expect(apiClient.get).toHaveBeenLastCalledWith("/api/v1/customers/customer/files", expect.objectContaining({
    params: { branch_id: "branch", filename: "Permit", page: 1 },
  }));
  expect(screen.queryByText("Previous files")).toBeNull();
  fireEvent.click(screen.getByText("Clear file search"));
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(screen.getByLabelText("File name")).toHaveValue("");
});
