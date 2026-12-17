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
function photo(text: string, name = "yard.jpg", type = "image/jpeg") {
  const body = new File([text], name, { type });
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

it("processes a mixed selection in order and retries only the unverified transfer", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(page);
  const content = "%PDF-1.4\n%%EOF";
  const document = { ...file, id: "permit", filename: "site permit.pdf", media_type: "application/pdf",
    size_bytes: content.length, sha256: createHash("sha256").update(content).digest("hex") };
  const post = vi.mocked(apiClient.post)
    .mockRejectedValueOnce({ response: { status: 415 } })
    .mockRejectedValueOnce({ response: { status: 503 } })
    .mockResolvedValueOnce({ status: 201, data: document })
    .mockResolvedValueOnce({ status: 200, data: file });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("yard.jpg");
  const picker = screen.getByLabelText("Choose customer file");
  expect(picker).toHaveAttribute("multiple");
  const retry = photo("abc");
  const valid = photo(content, document.filename, document.media_type);
  const invalid = photo("bad");
  fireEvent.change(picker, { target: { files: [new File([], "empty.pdf"), invalid, retry, valid] } });
  expect(await screen.findByText("Saved site permit.pdf.")).toBeVisible();
  expect(screen.getByText(/non-empty/)).toBeVisible();
  expect(screen.getByText(/Check the file name/)).toBeVisible();
  expect(post.mock.calls.map(call => call[1])).toEqual([invalid, retry, valid]);
  expect(post.mock.calls[2][2]?.headers).toMatchObject({
    "X-Content-SHA256": document.sha256, "X-File-Name": "site%20permit.pdf",
  });
  const button = screen.getByRole("button", { name: "Retry unverified files" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  expect(await screen.findByText("Already saved as yard.jpg.")).toBeVisible();
  expect(screen.getByText("Saved site permit.pdf.")).toBeVisible();
  expect(post).toHaveBeenCalledTimes(4);
  expect(post.mock.calls[3][1]).toBe(retry);
  expect(screen.queryByText("Retry unverified files")).toBeNull();
  fireEvent.click(screen.getByText("Dismiss results"));
  expect(screen.queryByLabelText("Upload results")).toBeNull();
});

it.each(["denied", "wrong branch"])("halts the remaining files on %s", async reason => {
  vi.mocked(apiClient.get).mockResolvedValue(page);
  const post = vi.mocked(apiClient.post);
  if (reason === "denied") post.mockRejectedValueOnce({ response: { status: 403 } });
  else post.mockResolvedValueOnce({ status: 201, data: { ...file, branch_id: "other" } });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc"), photo("def")] } });
  await screen.findByRole("alert");
  expect(post).toHaveBeenCalledTimes(1);
  expect(screen.queryByText("yard.jpg")).toBeNull();
  expect(screen.queryByLabelText("Upload results")).toBeNull();
});

it("aborts a pending batch and clears the picker when write access changes", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(page);
  const post = vi.mocked(apiClient.post).mockImplementationOnce(() => new Promise(() => {}));
  const view = render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc"), photo("def")] } });
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  const signal = post.mock.calls[0][2]?.signal;
  view.rerender(<CustomerFiles customerId="customer" canManage={false} />);
  expect(signal?.aborted).toBe(true);
  expect(screen.queryByLabelText("Choose customer file")).toBeNull();
  await screen.findByText("yard.jpg");
});
