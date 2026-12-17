import axios from "axios";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { createHash, webcrypto } from "node:crypto";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiClient } from "../../api/client";
import { CustomerFiles, SavedFilePreview } from "./CustomerFiles";

vi.mock("../../api/client", () => ({ apiClient: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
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
  const activity = vi.fn();
  const view = render(<CustomerFiles customerId="customer" canManage={false} onActivity={activity} />);
  fireEvent.click(await screen.findByText("View file activity"));
  expect(activity).toHaveBeenCalledWith(file.id);
  expect(screen.queryByText("Add photo or document")).toBeNull();
  fireEvent.click(await screen.findByText("View photo"));
  expect(await screen.findByText(/integrity check failed/)).toBeInTheDocument();
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("View photo"));
  expect(await screen.findByRole("img")).toHaveAttribute("src","blob:photo");
  expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("download","yard.jpg");
  expect(screen.getByRole("link", { name: "Open full photo in new tab" })).toHaveAttribute("href", "blob:photo");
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
  fireEvent.change(picker, {target:{files:[photo("data", "bad.html", "text/html")]}});
  await screen.findByText(/non-empty JPEG/);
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

it("stops a batch, preserves completed receipts and resumes only unconfirmed and unsent files", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(page);
  const files = ["first.jpg", "next.jpg", "last.jpg"].map(name => photo("abc", name));
  const post = vi.mocked(apiClient.post)
    .mockResolvedValueOnce({ status: 201, data: file })
    .mockImplementationOnce(() => new Promise(() => {}))
    .mockResolvedValue({ status: 200, data: file });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files } });
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  fireEvent.click(screen.getByText("Stop transfer"));
  expect(post.mock.calls[1][2]?.signal?.aborted).toBe(true);
  expect(await screen.findByText("Saved yard.jpg.")).toBeVisible();
  expect(screen.getByText("Stopped before confirmation.")).toBeVisible();
  expect(screen.getByText("Not sent.")).toBeVisible();
  const retry = screen.getByText("Retry unverified files");
  await waitFor(() => expect(retry).toBeEnabled());
  fireEvent.click(retry);
  await waitFor(() => expect(screen.queryByText("Retry unverified files")).toBeNull());
  await waitFor(() => expect(post).toHaveBeenCalledTimes(4));
  expect(post.mock.calls.map(call => call[1])).toEqual([files[0], files[1], files[1], files[2]]);
  await waitFor(() => expect(screen.getAllByText("Already saved as yard.jpg.")).toHaveLength(2));
});

it("keeps unconfirmed uploads across new selections and allows individual removal", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(page);
  const post = vi.mocked(apiClient.post)
    .mockRejectedValueOnce(new Error("offline")).mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValue({ status: 200, data: file });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("yard.jpg");
  const first = photo("abc", "first.jpg");
  const picker = screen.getByLabelText("Choose customer file");
  fireEvent.change(picker, { target: { files: [first, photo("def", "remove.jpg")] } });
  fireEvent.click(await screen.findByRole("button", { name: "Remove remove.jpg from retries" }));
  fireEvent.change(picker, { target: { files: [photo("abc", "another.jpg")] } });
  await screen.findByText("Already saved as yard.jpg.");
  const retry = screen.getByText("Retry unverified files");
  await waitFor(() => expect(retry).toBeEnabled());
  fireEvent.click(retry);
  await waitFor(() => expect(post).toHaveBeenCalledTimes(4));
  expect(post.mock.calls[3][1]).toBe(first);
  expect(screen.queryByText("Retry unverified files")).toBeNull();
});

it("opens an older PDF by its duplicate receipt without losing the current file search", async () => {
  const pdf = { ...file, id: "older", filename: "permit.pdf", media_type: "application/pdf", caption: "Old permit", caption_version: 3, archive_version: 6 };
  const empty = { data: { items: [], has_more: false } };
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(page).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce(empty).mockResolvedValueOnce({ data: photo("abc", "permit.pdf", "application/pdf") });
  vi.mocked(apiClient.post).mockResolvedValueOnce({ status: 200, data: pdf });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("File name"), { target: { value: "other" } });
  fireEvent.click(screen.getByText("Search files"));
  await screen.findByText("No files match this name.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc", "scan.pdf", "application/pdf")] } });
  const open = await screen.findByRole("button", { name: "Open saved file permit.pdf" });
  await waitFor(() => expect(open).toBeEnabled());
  expect(get.mock.calls[2][1]).toMatchObject({ params: { filename: "other", page: 1, branch_id: "branch" } });
  fireEvent.click(open);
  expect(await screen.findByRole("link", { name: "Download" })).toHaveAttribute("download", "permit.pdf");
  expect(get.mock.calls[3][0]).toBe("/api/v1/customers/customer/files/older");
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByLabelText("File name")).toHaveValue("other");
  get.mockResolvedValueOnce(empty);
  const put = vi.mocked(apiClient.put).mockResolvedValueOnce({ data: { ...pdf, caption: "Revised", caption_version: 4, archive_version: 7 } });
  fireEvent.click(screen.getByLabelText("Caption saved file permit.pdf"));
  expect(screen.getByLabelText("File caption")).toHaveValue("Old permit");
  fireEvent.change(screen.getByLabelText("File caption"), { target: { value: "Revised" } });
  fireEvent.click(screen.getByText("Save caption"));
  await screen.findByText("File caption saved.");
  expect(put.mock.calls[0][1]).toMatchObject({ caption: "Revised", version: 3 });
  get.mockResolvedValueOnce({ data: photo("abc", "permit.pdf", "application/pdf") });
  fireEvent.click(await screen.findByLabelText("Open saved file permit.pdf"));
  await waitFor(() => expect(get.mock.calls.at(-1)?.[1]).toMatchObject({
    params: { branch_id: "branch", expected_version: 7 },
  }));
  fireEvent.click(await screen.findByLabelText("Caption saved file permit.pdf"));
  expect(screen.getByLabelText("File caption")).toHaveValue("Revised");
});

it("isolates damaged file metadata and cancels a slow download without losing the list", async () => {
  const get = vi.mocked(apiClient.get)
    .mockResolvedValueOnce({ data: { items: [file, { ...file, id: "other", sha256: "" }], has_more: false } })
    .mockImplementationOnce(() => new Promise(() => {}))
    .mockResolvedValueOnce({ data: photo("abc") });
  render(<CustomerFiles customerId="customer" canManage={false} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Some file details");
  fireEvent.click(screen.getByText("View photo"));
  fireEvent.click(screen.getByText("Stop transfer"));
  expect(get.mock.calls[1][1]?.signal?.aborted).toBe(true);
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("View photo"));
  expect(await screen.findByRole("img")).toHaveAttribute("alt", "yard.jpg");
});

it.each([true, false])("rechecks access after a missing file before restoring pending uploads (access=%s)", async allowed => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(page).mockRejectedValueOnce({ response: { status: 404 } });
  if (allowed) get.mockResolvedValueOnce(page);
  else get.mockRejectedValueOnce({ response: { status: 403 } });
  vi.mocked(apiClient.post).mockRejectedValueOnce(new Error("offline"));
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("def", "pending.jpg")] } });
  await screen.findByText("Retry unverified files");
  fireEvent.click(screen.getByText("View photo"));
  await screen.findByText(/That file is unavailable/);
  await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
  if (allowed) {
    expect(await screen.findByText("Retry unverified files")).toBeEnabled();
    expect(screen.getByText("View photo")).toBeEnabled();
  } else {
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
    expect(screen.queryByLabelText("Upload results")).toBeNull();
    get.mockResolvedValueOnce(page);
    fireEvent.click(screen.getByText("Refresh files"));
    await screen.findByText("yard.jpg");
    expect(screen.queryByText("Retry unverified files")).toBeNull();
  }
});

it("distinguishes same-name versions and keeps a verified download if the browser cannot preview it", async () => {
  const other = { ...file, id: "another", sha256: createHash("sha256").update("def").digest("hex") };
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [file, other], has_more: false } })
    .mockResolvedValueOnce({ data: photo("def") });
  render(<CustomerFiles customerId="customer" canManage={false} />);
  expect(await screen.findByText(/File another/)).toBeVisible();
  fireEvent.click(screen.getAllByText("View photo")[1]);
  const link = await screen.findByRole("link", { name: "Download" });
  expect(link).toHaveFocus();
  expect(get.mock.calls[1][0]).toBe("/api/v1/customers/customer/files/another");
  fireEvent.error(screen.getByRole("img"));
  expect(screen.getByText(/Photo preview unavailable/)).toBeVisible();
  expect(link).toHaveAttribute("download", "yard.jpg");
  fireEvent.click(screen.getByText("Close"));
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:photo");
});

it("filters file types across pages and clears both filters together", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [file], has_more: true } })
    .mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ data: { items: [], has_more: false } })
    .mockResolvedValueOnce(page);
  render(<CustomerFiles customerId="customer" canManage={false} />);
  fireEvent.click(await screen.findByText("More files"));
  await screen.findByText("Previous files");
  fireEvent.change(screen.getByLabelText("File name"), { target: { value: " yard " } });
  fireEvent.change(screen.getByLabelText("File type"), { target: { value: "documents" } });
  expect(await screen.findByText("No files match these filters.")).toBeVisible();
  expect(get.mock.calls[2][1]?.params).toEqual({
    branch_id: "branch", category: "documents", filename: "yard", page: 1,
  });
  fireEvent.click(screen.getByText("Clear file search"));
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(screen.getByLabelText("File type")).toHaveValue("");
  expect(get.mock.calls[3][1]?.params).toEqual({ branch_id: "branch", page: 1 });
});

it("opens a verified PDF with the stored media type and revokes its link on close", async () => {
  const content = "%PDF-1.4\n%%EOF";
  const pdf = { ...file, filename: "permit.pdf", media_type: "application/pdf",
    size_bytes: content.length, sha256: createHash("sha256").update(content).digest("hex") };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [pdf], has_more: false } })
    .mockResolvedValueOnce({ data: photo(content.replace("1.4", "1.5")) })
    .mockResolvedValueOnce({ data: photo(content, "file", "application/octet-stream") });
  render(<CustomerFiles customerId="customer" canManage={false} />);
  fireEvent.click(await screen.findByText("View PDF"));
  await screen.findByText(/integrity check failed/);
  expect(screen.queryByRole("link")).toBeNull();
  fireEvent.click(screen.getByText("View PDF"));
  const open = await screen.findByRole("link", { name: "Open PDF in new tab" });
  expect(URL.createObjectURL).toHaveBeenCalledWith(expect.objectContaining({ type: "application/pdf" }));
  expect(open).toHaveAttribute("target", "_blank");
  expect(open).toHaveAttribute("rel", "noopener noreferrer");
  expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("download", "permit.pdf");
  fireEvent.click(screen.getByText("Close"));
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:photo");
  expect(screen.queryByRole("link")).toBeNull();
});

const east = { id: "east", address_line_1: "12 Elm", city: "Albany", state: "NY", postal_code: "12207" };
const west = { ...east, id: "west", address_line_1: "90 Pine" };
const linked = { ...file, location_ids: ["east"] };
const unlinked = { ...file, location_ids: [] };
const empty = { data: { items: [], has_more: false } };

it("links and unlinks a saved file without another upload or file deletion", async () => {
  const unlinkedPage = { data: { items: [unlinked], has_more: false } };
  vi.mocked(apiClient.get).mockResolvedValueOnce(unlinkedPage)
    .mockResolvedValueOnce({ data: { items: [linked], has_more: false } })
    .mockResolvedValueOnce(unlinkedPage);
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: linked });
  vi.mocked(apiClient.delete).mockResolvedValueOnce({ data: unlinked });
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} />);
  fireEvent.click(await screen.findByText(/No linked locations/));
  fireEvent.click(screen.getByRole("button", { name: /Link yard.jpg to 12 Elm/ }));
  expect(await screen.findByText("File linked to the location.")).toBeVisible();
  const url = "/api/v1/customers/customer/files/photo/locations/east";
  const config = expect.objectContaining({ params: { branch_id: "branch" } });
  expect(apiClient.put).toHaveBeenCalledWith(url, null, config);
  fireEvent.click(await screen.findByText(/Linked locations \(1\)/));
  fireEvent.click(screen.getByRole("button", { name: /Unlink yard.jpg from 12 Elm/ }));
  expect(await screen.findByText(/customer file is still saved/)).toBeVisible();
  expect(apiClient.delete).toHaveBeenCalledWith(url, config);
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it("keeps the original site on retry after changing the location filter", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(empty);
  const post = vi.mocked(apiClient.post).mockRejectedValueOnce(new Error("lost"))
    .mockResolvedValueOnce({ data: linked, status: 200 });
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} initialSite="east" />);
  await screen.findByText("No files match these filters.");
  expect(apiClient.get).toHaveBeenCalledWith(expect.any(String),
    expect.objectContaining({ params: { branch_id: "branch", page: 1, location_id: "east" } }));
  const upload = photo("abc");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [upload] } });
  await screen.findByText(/Retry location 12 Elm/);
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "west" } });
  fireEvent.click(await screen.findByText("Retry unverified files"));
  expect(await screen.findByText(/Already saved as yard.jpg. Linked to 12 Elm/)).toBeVisible();
  expect(post).toHaveBeenCalledTimes(2);
  for (const call of post.mock.calls) expect(call[2]).toMatchObject({ params: { location_id: "east" } });
  expect(screen.getByLabelText("File location")).toHaveValue("west");
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: photo("abc") });
  const open = await screen.findByLabelText("Open saved file yard.jpg");
  await waitFor(() => expect(open).toBeEnabled());
  fireEvent.click(open);
  expect(await screen.findByRole("img")).toBeVisible();
  expect(vi.mocked(apiClient.get).mock.calls.at(-1)?.[1]?.params).toMatchObject({ location_id: "east" });
});

it("rejects unrelated results on a site page and recovers through all customer files", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [unlinked], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [linked], has_more: false } });
  render(<CustomerFiles customerId="customer" canManage={false} sites={[east, west]} initialSite="east" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  expect(screen.queryByText("yard.jpg")).toBeNull();
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "" } });
  fireEvent.click(await screen.findByText(/Linked locations/));
  expect(screen.getByText(/12 Elm.*Linked/)).toBeVisible();
  expect(screen.queryByText("Unlink location")).toBeNull();
});

it("allows looking up retired sites without adding new uploads", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [linked], has_more: false } });
  render(<CustomerFiles customerId="customer" canManage sites={[{ ...east, active: false }]} initialSite="east" />);
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(screen.queryByText("Add photo or document")).toBeNull();
  expect(screen.getByText("View photo")).toBeEnabled();
});

it("resets the visible collection on a new location deep link for the same customer", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [linked], has_more: false } })
    .mockResolvedValueOnce(empty);
  const view = (id: string) => <CustomerFiles customerId="customer" canManage sites={[east, west]} initialSite={id} />;
  const mounted = render(view("east"));
  await screen.findByText("yard.jpg");
  mounted.rerender(view("west"));
  expect(screen.queryByText("yard.jpg")).toBeNull();
  expect(await screen.findByText("No files match these filters.")).toBeVisible();
  expect(screen.getByLabelText("File location")).toHaveValue("west");
});

it("rechecks customer access after a site disappears and never silently retries without a site", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(empty);
  const post = vi.mocked(apiClient.post).mockRejectedValueOnce({ response: { status: 404 } });
  render(<CustomerFiles customerId="customer" canManage sites={[east]} initialSite="east" />);
  await screen.findByText("No files match these filters.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc"), photo("def")] } });
  expect(await screen.findByText("Check the original location before retrying.")).toBeVisible();
  expect(screen.getByText("Not sent.")).toBeVisible();
  expect(screen.getByLabelText("File location")).toHaveValue("");
  expect(post).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("button", { name: "Add photo or document" })).toBeEnabled();
});

it("opens a directory file independently of its page and rejects a different result", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(page)
    .mockResolvedValueOnce(page).mockResolvedValueOnce(empty).mockResolvedValueOnce(page);
  const view = (id: string) => <CustomerFiles customerId="customer" canManage initialFile={id} />;
  const mounted = render(view("photo"));
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(get.mock.calls[0][1]).toMatchObject({ params: { file_id: "photo", page: 1 } });
  expect(screen.queryByText("Add photo or document")).toBeNull();
  mounted.rerender(view("other"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  expect(screen.queryByText("yard.jpg")).toBeNull();
  fireEvent.click(screen.getByText("Refresh files"));
  expect(await screen.findByText("The selected file is unavailable for this customer.")).toBeVisible();
  fireEvent.click(screen.getByText("Show all customer files"));
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(screen.getByRole("button", { name: "Add photo or document" })).toBeEnabled();
});

it("moves one retired link in a single request and preserves the file", async () => {
  const moved = { ...file, location_ids: ["west"] };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [linked], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [moved], has_more: false } });
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: moved });
  render(<CustomerFiles customerId="customer" canManage sites={[{ ...east, active: false }, west]} />);
  fireEvent.click(await screen.findByText(/Linked locations/));
  const destination = screen.getByLabelText(/Move yard.jpg from 12 Elm/);
  expect(apiClient.put).not.toHaveBeenCalled();
  fireEvent.change(destination, { target: { value: "west" } });
  fireEvent.click(screen.getByRole("button", { name: /Move yard.jpg from 12 Elm.*to 90 Pine/ }));
  expect(await screen.findByText(/Moved yard.jpg from 12 Elm.*to 90 Pine/)).toBeVisible();
  expect(apiClient.put).toHaveBeenCalledWith("/api/v1/customers/customer/files/photo/locations/east/move",
    { destination_id: "west" }, expect.objectContaining({ params: { branch_id: "branch" } }));
  expect(apiClient.delete).not.toHaveBeenCalled();
  expect(apiClient.post).not.toHaveBeenCalled();
  expect(await screen.findByText("yard.jpg")).toBeVisible();
});

it.each(["stale", "disappeared", "old-link-retained"])("refreshes after an unconfirmed move (%s)", async reason => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [linked], has_more: false } })
    .mockResolvedValueOnce(empty);
  if (reason === "old-link-retained") {
    vi.mocked(apiClient.put).mockResolvedValueOnce({ data: { ...file, location_ids: ["west", "east"] } });
  } else {
    vi.mocked(apiClient.put).mockRejectedValueOnce({ response: { status: reason === "stale" ? 409 : 404 } });
  }
  render(<CustomerFiles customerId="customer" canManage initialSite="east" sites={[east, west]} />);
  fireEvent.click(await screen.findByText(/Linked locations/));
  fireEvent.change(screen.getByLabelText(/Move yard.jpg from 12 Elm/), { target: { value: "west" } });
  fireEvent.click(screen.getByRole("button", { name: /Move yard.jpg from 12 Elm.*to 90 Pine/ }));
  expect(await screen.findByText(/The file location changed|Location change unconfirmed/)).toBeVisible();
  expect(await screen.findByText(reason === "disappeared" ? "No files saved here yet." : "No files match these filters.")).toBeVisible();
  expect(screen.getByLabelText("File location")).toHaveValue(reason === "disappeared" ? "" : "east");
  expect(screen.queryByText(/Moved yard.jpg/)).toBeNull();
  expect(apiClient.get).toHaveBeenCalledTimes(2);
});

it("lets staff retry one pending file at another location without changing the rest", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(empty);
  const post = vi.mocked(apiClient.post).mockRejectedValueOnce({ response: { status: 404 } })
    .mockResolvedValueOnce({ data: { ...file, location_ids: ["west"] }, status: 201 })
    .mockResolvedValueOnce({ data: { ...unlinked, filename: "first.jpg",
      sha256: createHash("sha256").update("def").digest("hex") }, status: 201 });
  const first = photo("def", "first.jpg");
  const second = photo("abc");
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} initialSite="east" />);
  await screen.findByText("No files match these filters.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [first, second] } });
  fireEvent.change(await screen.findByLabelText("Retry destination for yard.jpg"), { target: { value: "west" } });
  expect(screen.getByLabelText("Retry destination for first.jpg")).toHaveValue("east");
  fireEvent.click(screen.getByLabelText("Retry only yard.jpg"));
  expect(await screen.findByText(/Saved yard.jpg. Linked to 90 Pine/)).toBeVisible();
  expect(post.mock.calls[1][1]).toBe(second);
  expect(post.mock.calls[1][2]).toMatchObject({ params: { location_id: "west" } });
  fireEvent.change(screen.getByLabelText("Retry destination for first.jpg"), { target: { value: "" } });
  fireEvent.click(screen.getByText("Retry unverified files"));
  expect(await screen.findByText("Saved first.jpg.")).toBeVisible();
  expect(post.mock.calls[2][1]).toBe(first);
  expect(post.mock.calls[2][2]).toMatchObject({ params: { location_id: undefined } });
  expect(screen.getByText(/Saved yard.jpg. Linked to 90 Pine/)).toBeVisible();
  expect(screen.queryByText("Retry unverified files")).toBeNull();
});

it.each([true, false])("rechecks access when refreshing a missing site with pending files (access=%s)", async allowed => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(empty)
    .mockRejectedValueOnce({ response: { status: 404 } });
  if (allowed) get.mockResolvedValueOnce(empty);
  else get.mockRejectedValueOnce({ response: { status: 403 } });
  vi.mocked(apiClient.post).mockRejectedValueOnce(new Error("offline"));
  render(<CustomerFiles customerId="customer" canManage initialSite="east" sites={[east, west]} />);
  await screen.findByText("No files match these filters.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc")] } });
  await screen.findByText("Retry unverified files");
  fireEvent.click(screen.getByText("Refresh files"));
  await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
  expect(get.mock.calls[2][1]).toMatchObject({ params: { page: 1, location_id: undefined } });
  if (allowed) {
    expect(await screen.findByLabelText("Retry destination for yard.jpg")).toHaveValue("east");
    expect(screen.getByLabelText("File location")).toHaveValue("");
  } else {
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
    get.mockResolvedValueOnce(empty);
    fireEvent.click(screen.getByText("Refresh files"));
    await screen.findByText("No files saved here yet.");
    expect(screen.queryByText("Retry unverified files")).toBeNull();
  }
  expect(apiClient.post).toHaveBeenCalledTimes(1);
});

it("rechecks saved links when a move is stopped before confirmation", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [linked], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [{ ...file, location_ids: ["west"] }], has_more: false } });
  const put = vi.mocked(apiClient.put).mockImplementationOnce(() => new Promise(() => {}));
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} />);
  fireEvent.click(await screen.findByText(/Linked locations/));
  fireEvent.change(screen.getByLabelText(/Move yard.jpg from 12 Elm/), { target: { value: "west" } });
  fireEvent.click(screen.getByRole("button", { name: /Move yard.jpg from 12 Elm.*to 90 Pine/ }));
  fireEvent.click(screen.getByText("Stop transfer"));
  expect(put.mock.calls[0][2]?.signal?.aborted).toBe(true);
  expect(await screen.findByText(/Location change interrupted/)).toBeVisible();
  fireEvent.click(await screen.findByText(/Linked locations/));
  expect(screen.getByLabelText(/Unlink yard.jpg from 90 Pine/)).toBeEnabled();
  expect(put).toHaveBeenCalledTimes(1);
});

it("assigns a file without a location and removes it from the filtered results", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ data: { items: [unlinked], has_more: false } }).mockResolvedValueOnce(empty);
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: linked });
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "without-location" } });
  fireEvent.click(await screen.findByText(/No linked locations/));
  fireEvent.click(screen.getByRole("button", { name: /Link yard.jpg to 12 Elm/ }));
  expect(await screen.findByText("No files match these filters.")).toBeVisible();
  expect(screen.getByLabelText("File location")).toHaveValue("without-location");
  for (const [, config] of get.mock.calls.slice(1)) {
    expect(config?.params).toMatchObject({ without_location: true, location_id: undefined, page: 1 });
  }
  expect(apiClient.put).toHaveBeenCalledWith("/api/v1/customers/customer/files/photo/locations/east", null,
    expect.objectContaining({ params: { branch_id: "branch" } }));
});

it("never treats a file filter as an upload destination or accepts linked files under it", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(page).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ data: { items: [linked], has_more: false } });
  vi.mocked(apiClient.post).mockResolvedValueOnce({ data: unlinked, status: 201 });
  render(<CustomerFiles customerId="customer" canManage sites={[east]} />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "without-location" } });
  await screen.findByText("No files match these filters.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc")] } });
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  expect(vi.mocked(apiClient.post).mock.calls[0][2]?.params).toMatchObject({ location_id: undefined });
  expect(screen.queryByText("View photo")).toBeNull();
});

it("uses the latest location status even when the work summary still shows an active site", async () => {
  const listing = { items: [linked], has_more: false, location_id: "east", location_active: false };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: listing })
    .mockResolvedValueOnce({ data: { ...listing, location_active: true } });
  render(<CustomerFiles customerId="customer" canManage sites={[east]} initialSite="east" />);
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(screen.getByText(/This location is inactive/)).toBeVisible();
  expect(screen.queryByText("Add photo or document")).toBeNull();
  fireEvent.click(screen.getByText("Refresh files"));
  await screen.findByText("yard.jpg");
  expect(screen.getByRole("button", { name: "Add photo or document" })).toBeEnabled();
});

it("rejects an empty page confirmed for another location before enabling uploads", async () => {
  vi.mocked(apiClient.get).mockResolvedValue({ data: {
    items: [], has_more: false, location_id: "west", location_active: true,
  } });
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} initialSite="east" />);
  expect(await screen.findByText(/Could not load customer files/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Add photo or document" })).toBeDisabled();
});

it("keeps a retired site's retry pending while sending unrelated files to the selected location", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ data: { ...empty.data, location_id: "east", location_active: false } })
    .mockResolvedValue(empty);
  const post = vi.mocked(apiClient.post).mockRejectedValueOnce(new Error("offline"))
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({ status: 201, data: { ...file, location_ids: ["west"] } });
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} initialSite="east" />);
  await screen.findByText("No files match these filters.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: {
    files: [photo("def", "old.jpg"), photo("abc")],
  } });
  await screen.findByLabelText("Retry destination for yard.jpg");
  fireEvent.click(screen.getByText("Refresh files"));
  await screen.findByText(/This location is inactive/);
  fireEvent.change(screen.getByLabelText("Retry destination for yard.jpg"), { target: { value: "west" } });
  fireEvent.click(screen.getByText("Retry unverified files"));
  expect(await screen.findByText(/Saved yard.jpg. Linked to 90 Pine/)).toBeVisible();
  expect(screen.getByText(/Choose a different destination/)).toBeVisible();
  expect(screen.getByLabelText("Retry destination for old.jpg")).toHaveValue("east");
  expect(post).toHaveBeenCalledTimes(3);
  expect(post.mock.calls[2][2]).toMatchObject({ params: { location_id: "west" } });
});

it("saves and clears captions without uploading a new file or losing the active filter", async () => {
  const blank = { ...file, caption: "", caption_version: 0 };
  const named = { ...file, caption: "East pump", caption_version: 1 };
  const cleared = { ...blank, caption_version: 2 };
  const get = vi.mocked(apiClient.get)
    .mockResolvedValueOnce({ data: { items: [blank], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [named], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [named], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [], has_more: false } });
  const put = vi.mocked(apiClient.put)
    .mockResolvedValueOnce({ data: named }).mockResolvedValueOnce({ data: cleared });
  render(<CustomerFiles customerId="customer" canManage />);
  fireEvent.click(await screen.findByText("Add caption"));
  fireEvent.change(screen.getByLabelText("File caption"), { target: { value: " East pump " } });
  fireEvent.click(screen.getByText("Save caption"));
  expect(await screen.findByText("East pump")).toBeVisible();
  expect(put).toHaveBeenCalledWith("/api/v1/customers/customer/files/photo/caption",
    { caption: "East pump", version: 0, sha256: file.sha256 }, expect.objectContaining({ params: { branch_id: "branch" } }));
  fireEvent.change(screen.getByLabelText("File name"), { target: { value: "pump" } });
  fireEvent.submit(screen.getByLabelText("File name").closest("form")!);
  fireEvent.click(await screen.findByText("Edit caption"));
  fireEvent.change(screen.getByLabelText("File caption"), { target: { value: "" } });
  fireEvent.click(screen.getByText("Clear caption"));
  expect(await screen.findByText("No files match this name.")).toBeVisible();
  expect(put.mock.calls[1][1]).toEqual({ caption: "", version: 1, sha256: file.sha256 });
  expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ filename: "pump" });
  expect(apiClient.post).not.toHaveBeenCalled();
});

it("retains the draft and requires explicit replacement after another operator edits the caption", async () => {
  const initial = { ...file, caption: "First", caption_version: 1 };
  const newer = { ...file, caption: "Other edit", caption_version: 2 };
  const final = { ...file, caption: "My draft", caption_version: 3 };
  const get = vi.mocked(apiClient.get)
    .mockResolvedValueOnce({ data: { items: [initial], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [newer], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [final], has_more: false } });
  const put = vi.mocked(apiClient.put)
    .mockRejectedValueOnce({ response: { status: 409 } })
    .mockResolvedValueOnce({ data: final });
  render(<CustomerFiles customerId="customer" canManage />);
  fireEvent.click(await screen.findByText("Edit caption"));
  fireEvent.change(screen.getByLabelText("File caption"), { target: { value: "My draft" } });
  fireEvent.click(screen.getByText("Save caption"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Other edit");
  expect(get.mock.calls[1][1]?.params).toMatchObject({ file_id: "photo", branch_id: "branch" });
  expect(screen.getByLabelText("File caption")).toHaveValue("My draft");
  expect(put).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Replace current caption"));
  expect(await screen.findByText("My draft")).toBeVisible();
  expect(put.mock.calls[1][1]).toEqual({ caption: "My draft", version: 2, sha256: file.sha256 });
});

it("keeps a caption draft on an interrupted response and removes it on lost permission", async () => {
  const initial = { ...file, caption: "", caption_version: 0 };
  vi.mocked(apiClient.get).mockResolvedValue({ data: { items: [initial], has_more: false } });
  const put = vi.mocked(apiClient.put)
    .mockRejectedValueOnce(new Error("timeout"))
    .mockRejectedValueOnce({ response: { status: 403 } });
  const view = render(<CustomerFiles customerId="customer" canManage />);
  fireEvent.click(await screen.findByText("Add caption"));
  fireEvent.change(screen.getByLabelText("File caption"), { target: { value: "Private" } });
  fireEvent.click(screen.getByText("Save caption"));
  expect(await screen.findByText(/draft is available/)).toBeVisible();
  fireEvent.click(screen.getByText("Save caption"));
  await screen.findByRole("alert");
  expect(put.mock.calls[1][1]).toEqual(put.mock.calls[0][1]);
  expect(screen.queryByLabelText("File caption")).toBeNull();
  view.rerender(<CustomerFiles customerId="customer" canManage={false} />);
  await screen.findByText("yard.jpg");
  expect(screen.queryByText("Add caption")).toBeNull();
});

it("holds a corrected name for confirmation while other files retry and keeps the original location", async () => {
  const body = "%PDF-1.4\npermit\n%%EOF\n";
  const damaged = photo(body, "Site:permit.jpg", "image/jpeg");
  const other = photo("abc");
  const saved = { ...linked, id: "permit", filename: "Café plan.pdf", media_type: "application/pdf",
    size_bytes: damaged.size, sha256: createHash("sha256").update(body).digest("hex") };
  vi.mocked(apiClient.get).mockResolvedValue(empty);
  const post = vi.mocked(apiClient.post)
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({ data: linked, status: 201 })
    .mockRejectedValueOnce(new Error("lost receipt"))
    .mockResolvedValueOnce({ data: saved, status: 200 });
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} initialSite="east" />);
  await screen.findByText("No files match these filters.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [damaged, other] } });
  const retry = await screen.findByRole("button", { name: "Retry unverified files" });
  await waitFor(() => expect(retry).toBeEnabled());
  const input = screen.getByLabelText("Upload name for Site:permit.jpg");
  expect(input).toHaveValue("Site-permit");
  expect(screen.getByText(".pdf")).toBeVisible();
  expect(post.mock.calls.map(call => call[1])).toEqual([other]);
  for (const bad of ["", ".hidden", "../name", "x".repeat(177), "bad:plan"]) {
    fireEvent.change(input, { target: { value: bad } });
    expect(screen.getByRole("button", { name: /^Upload Site:permit/ })).toBeDisabled();
  }
  fireEvent.change(input, { target: { value: "Café plan" } });
  fireEvent.click(retry);
  await screen.findByText(/Saved yard.jpg/);
  expect(post.mock.calls.map(call => call[1])).toEqual([other, other]);
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "west" } });
  fireEvent.click(await screen.findByLabelText("Upload Site:permit.jpg as Café plan.pdf"));
  await screen.findByText("Could not verify the transfer.");
  fireEvent.click(screen.getByText("Retry unverified files"));
  expect(await screen.findByText(/Already saved as Café plan.pdf. Linked to 12 Elm/)).toBeVisible();
  expect(post).toHaveBeenCalledTimes(4);
  for (const [, data, config] of post.mock.calls.slice(2)) {
    expect(data).toBe(damaged);
    expect(config).toMatchObject({ params: { location_id: "east", branch_id: "branch" },
      headers: { "X-File-Name": "Caf%C3%A9%20plan.pdf", "X-Content-SHA256": saved.sha256 } });
  }
  expect(screen.getByLabelText("File location")).toHaveValue("west");
});

it("keeps an extensionless document local until confirmed and discards it on customer change", async () => {
  vi.mocked(apiClient.get).mockResolvedValue(empty);
  const view = render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("No files saved here yet.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), {
    target: { files: [photo("%PDF-1.4\npermit\n%%EOF", "Private permit", "")] },
  });
  expect(await screen.findByLabelText("Upload name for Private permit")).toHaveValue("Private permit");
  expect(screen.queryByText("Retry unverified files")).toBeNull();
  view.rerender(<CustomerFiles customerId="other" canManage />);
  await screen.findByText("No files saved here yet.");
  expect(screen.queryByLabelText("Upload results")).toBeNull();
  expect(apiClient.post).not.toHaveBeenCalled();
});

it("checks unfiltered picker selections locally and sends only the document explicitly confirmed", async () => {
  const body = "%PDF-1.4\npermit\n%%EOF";
  const pdf = photo(body, "Plan.PDF", "application/pdf");
  const missing = photo(body, "drawing", "");
  vi.mocked(apiClient.get).mockResolvedValue(empty);
  const post = vi.mocked(apiClient.post).mockResolvedValueOnce({ status: 201, data: {
    ...unlinked, id: "permit", filename: "New name.PDF", media_type: "application/pdf",
    size_bytes: pdf.size, sha256: createHash("sha256").update(body).digest("hex"),
  } });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("No files saved here yet.");
  fireEvent.click(screen.getByText(/missing from the picker/));
  const picker = screen.getByLabelText("Choose files to check before upload");
  expect(picker).not.toHaveAttribute("accept");
  fireEvent.change(picker, { target: { files: [missing, pdf, photo("not a PDF", "wrong.pdf")] } });
  expect(await screen.findByText(/non-empty JPEG/)).toBeVisible();
  expect(post).not.toHaveBeenCalled();
  expect(screen.queryByText("Retry unverified files")).toBeNull();
  expect(screen.queryByLabelText("Upload name for wrong.pdf")).toBeNull();
  fireEvent.change(screen.getByLabelText("Upload name for Plan.PDF"), { target: { value: "New name" } });
  fireEvent.click(screen.getByLabelText("Upload Plan.PDF as New name.PDF"));
  expect(await screen.findByText("Saved New name.PDF.")).toBeVisible();
  expect(screen.getByLabelText("Upload name for drawing")).toHaveValue("drawing");
  expect(post).toHaveBeenCalledTimes(1);
  expect(post.mock.calls[0][1]).toBe(pdf);
  expect(post.mock.calls[0][2]?.headers).toMatchObject({ "X-File-Name": "New%20name.PDF" });
});

const activeFile = { ...file, caption: "Gate", caption_version: 2, archived: false, archive_version: 0, location_ids: ["east"] };
const archivedFile = { ...activeFile, archived: true, archive_version: 1 };

it("confirms visibility changes and restores the same file with its caption and links", async () => {
  const restored = { ...activeFile, archive_version: 2 };
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { ...page.data, items: [activeFile] } })
    .mockResolvedValueOnce(empty).mockResolvedValueOnce({ data: { ...page.data, items: [archivedFile] } })
    .mockResolvedValueOnce(empty).mockResolvedValueOnce({ data: { ...page.data, items: [restored] } });
  const put = vi.mocked(apiClient.put).mockResolvedValueOnce({ data: archivedFile }).mockResolvedValueOnce({ data: restored });
  render(<CustomerFiles customerId="customer" canManage sites={[east, west]} />);
  fireEvent.click(await screen.findByLabelText("Archive yard.jpg"));
  fireEvent.click(screen.getByText("Cancel"));
  expect(put).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText("Archive yard.jpg"));
  fireEvent.click(screen.getByText("Confirm archive"));
  expect(await screen.findByText("No files saved here yet.")).toBeVisible();
  expect(put).toHaveBeenCalledWith("/api/v1/customers/customer/files/photo/archive",
    { archived: true, version: 0, sha256: file.sha256 }, expect.objectContaining({ params: { branch_id: "branch" } }));
  fireEvent.click(screen.getByText("Archived files"));
  expect(await screen.findByText("Gate")).toBeVisible();
  expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ archived_only: true, branch_id: "branch" });
  fireEvent.click(screen.getByText(/Linked locations/));
  expect(screen.getByText(/12 Elm.*Linked/)).toBeVisible();
  for (const action of ["Edit caption", "View photo", "Unlink location", "Add photo or document"]) {
    expect(screen.queryByText(action)).toBeNull();
  }
  fireEvent.click(screen.getByLabelText("Restore yard.jpg"));
  fireEvent.click(screen.getByText("Confirm restore"));
  expect(await screen.findByText("No archived files.")).toBeVisible();
  expect(put.mock.calls.at(-1)?.[1]).toEqual({ archived: false, version: 1, sha256: file.sha256 });
  fireEvent.click(screen.getByText("Active files"));
  expect(await screen.findByText("View photo")).toBeVisible();
  expect(screen.getByText("Gate")).toBeVisible();
  expect(apiClient.delete).not.toHaveBeenCalled();
});

it("refuses archive results on an active list and hides archive controls from readers", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { ...page.data, items: [archivedFile] } })
    .mockResolvedValueOnce({ data: { ...page.data, items: [activeFile] } });
  render(<CustomerFiles customerId="customer" canManage={false} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  expect(screen.queryByText("yard.jpg")).toBeNull();
  fireEvent.click(screen.getByText("Refresh files"));
  expect(await screen.findByText("View photo")).toBeVisible();
  expect(screen.queryByText("Archived files")).toBeNull();
  expect(screen.queryByText("Archive file")).toBeNull();
});

it.each(["stop", "stale", "wrong file"])("rechecks the active list after an unconfirmed archive (%s)", async reason => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { ...page.data, items: [activeFile] } }).mockResolvedValueOnce(empty);
  if (reason === "stop") vi.mocked(apiClient.put).mockImplementationOnce(() => new Promise(() => {}));
  if (reason === "stale") vi.mocked(apiClient.put).mockRejectedValueOnce({ response: { status: 409 } });
  if (reason === "wrong file") vi.mocked(apiClient.put).mockResolvedValueOnce({ data: { ...archivedFile, id: "other" } });
  render(<CustomerFiles customerId="customer" canManage />);
  fireEvent.click(await screen.findByLabelText("Archive yard.jpg"));
  fireEvent.click(screen.getByText("Confirm archive"));
  if (reason === "stop") fireEvent.click(screen.getByText("Stop transfer"));
  expect(await screen.findByText("No files saved here yet.")).toBeVisible();
  expect(screen.getByText(/File change unconfirmed/)).toBeVisible();
  expect(screen.queryByText("Archived yard.jpg.")).toBeNull();
});

it("locates the archived original of a renamed upload without silently restoring or linking it", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ data: { ...page.data, items: [archivedFile] } });
  vi.mocked(apiClient.post).mockRejectedValueOnce({
    response: { status: 409, data: { detail: { code: "FILE_ARCHIVED", file_id: "photo" } } },
  });
  render(<CustomerFiles customerId="customer" canManage sites={[west]} initialSite="west" />);
  await screen.findByText("No files match these filters.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc", "renamed.jpg")] } });
  fireEvent.click(await screen.findByText("Find archived copy"));
  expect(await screen.findByLabelText("Restore yard.jpg")).toBeVisible();
  expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ archived_only: true, file_id: "photo", location_id: undefined });
  expect(apiClient.put).not.toHaveBeenCalled();
});

it.each([
  { customer_id: "other" }, { branch_id: "other" }, { archived: true }, { id: "different" },
  { filename: "different.jpg" }, { caption: "different" }, { location_ids: ["new-site"] },
])("withholds stale saved search previews before requesting bytes for %o", async change => {
  const match = { ...file, has_location: false, caption: "" };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: {
    items: [{ ...match, archived: false, location_ids: [], ...change }], has_more: false,
  } });
  const refresh = vi.fn();
  render(<SavedFilePreview match={match} close={vi.fn()} refresh={refresh} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("changed or is no longer available");
  expect(apiClient.get).toHaveBeenCalledTimes(1);
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Refresh saved results"));
  expect(refresh).toHaveBeenCalledOnce();
});

it("checks the exact property link before opening a saved result even if another link survives", async () => {
  const match = { ...file, has_location: true, caption: "", matching_locations: ["Maple"], matching_location_ids: ["site-a"] };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: {
    items: [{ ...file, caption: "", archived: false, location_ids: ["site-b"] }], has_more: false,
  } });
  render(<SavedFilePreview match={match} close={vi.fn()} refresh={vi.fn()} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("changed or is no longer available");
  expect(apiClient.get).toHaveBeenCalledTimes(1);
});

it("keeps customer files usable when the browser cannot create a preview URL", async () => {
  vi.mocked(URL.createObjectURL).mockImplementationOnce(() => { throw new Error(); });
  vi.mocked(apiClient.get).mockResolvedValueOnce(page).mockResolvedValueOnce({ data: photo("abc") });
  render(<CustomerFiles customerId="customer" canManage={false} />);
  fireEvent.click(await screen.findByText("View photo"));
  expect(await screen.findByRole("alert")).toHaveTextContent("browser could not open");
  fireEvent.click(screen.getByText("Close"));
  expect(screen.getByText("View photo")).toBeEnabled();
});

it("cancels a saved file during body verification without allocating a URL", async () => {
  const match = { ...file, has_location: false, caption: "" };
  let finish!: (value: ArrayBuffer) => void;
  const arrayBuffer = vi.fn(() => new Promise<ArrayBuffer>(resolve => { finish = resolve; }));
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: {
    items: [{ ...match, archived: false, location_ids: [] }], has_more: false,
  } }).mockResolvedValueOnce({ data: { size: file.size_bytes, arrayBuffer } });
  const result = render(<SavedFilePreview match={match} close={vi.fn()} refresh={vi.fn()} />);
  await waitFor(() => expect(arrayBuffer).toHaveBeenCalledOnce());
  const signal = vi.mocked(apiClient.get).mock.calls[1][1]?.signal;
  result.unmount();
  expect(signal?.aborted).toBe(true);
  finish(new TextEncoder().encode("abc").buffer);
  await arrayBuffer.mock.results[0].value;
  await webcrypto.subtle.digest("SHA-256", new Uint8Array());
  expect(URL.createObjectURL).not.toHaveBeenCalled();
});

it("keeps a failed job upload bound to its job when retried from the customer list", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValue({ data: { items: [], has_more: false } });
  get.mockResolvedValueOnce({ data: { items: [], has_more: false } })
    .mockResolvedValueOnce({ data: { job_id: "job", job_only: true, items: [], has_more: false } });
  const send = vi.mocked(apiClient.post).mockResolvedValueOnce({ status: 201, data: { ...file, linked_job_id: "other" } })
    .mockResolvedValueOnce({ status: 200, data: { ...file, linked_job_id: "job" } });
  render(<CustomerFiles customerId="customer" canManage jobId="job" />);
  await screen.findByText("No files saved here yet.");
  const view = screen.getByLabelText("Job file view");
  fireEvent.change(view, { target: { value: "linked" } });
  await screen.findByText("No matching files linked to this job.");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [photo("abc")] } });
  expect(await screen.findByText(/Retry will link to this job/)).toBeVisible();
  fireEvent.change(view, { target: { value: "customer" } });
  fireEvent.click(await screen.findByText("Retry unverified files"));
  expect(await screen.findByText("Already saved as yard.jpg. Linked to this job.")).toBeVisible();
  expect(send).toHaveBeenCalledTimes(2);
  for (const call of send.mock.calls) expect(call[2]?.params).toMatchObject({ job_id: "job", branch_id: "branch" });
});

it("withholds another job's files and restores ordinary customer browsing after a failed job read", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ data: { ...page.data, job_id: "job", job_only: true, items: [{ ...file, linked_job_id: "other" }] } })
    .mockResolvedValueOnce(page);
  render(<CustomerFiles customerId="customer" canManage={false} jobId="job" />);
  await screen.findByText("yard.jpg");
  const view = screen.getByLabelText("Job file view");
  expect(screen.queryByText("Manage job links across customer files")).toBeNull();
  fireEvent.change(view, { target: { value: "linked" } });
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load customer files");
  expect(screen.queryByText("yard.jpg")).toBeNull();
  fireEvent.change(view, { target: { value: "customer" } });
  expect(await screen.findByText("yard.jpg")).toBeVisible();
});

const fileJobPage = {
  customer_id: "customer", branch_id: "branch", file_id: "photo",
  archived: false, archive_version: 0, page: 1, job_number: "", has_more: false,
  items: [{ id: "j1", job_number: "JOB-000001", linked: true }],
};
const fileWithLinks = { ...file, archive_version: 0, archived: false, location_ids: [] };
const loadedFiles = { data: { ...page.data, items: [fileWithLinks] } };

it("checks all job links again before archival and opens a job with an exact file return", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(loadedFiles)
    .mockResolvedValueOnce({ data: { ...fileJobPage, has_more: true } })
    .mockResolvedValueOnce({ data: { ...fileJobPage, page: 2, items: [{ id: "j2", job_number: "JOB-000002", linked: true }] } })
    .mockResolvedValueOnce({ data: fileJobPage });
  render(<MemoryRouter><CustomerFiles customerId="customer" canManage canReadJobs /></MemoryRouter>);
  fireEvent.click(await screen.findByText("View linked jobs"));
  expect(await screen.findByRole("link", { name: "JOB-000001" }))
    .toHaveAttribute("href", "/jobs/j1?returnTo=%2Fcustomers%2Fcustomer%23file-photo");
  fireEvent.click(screen.getByText("More linked jobs"));
  expect(await screen.findByText("JOB-000002")).toBeVisible();
  expect(get).toHaveBeenLastCalledWith("/api/v1/customers/customer/files/photo/jobs",
    expect.objectContaining({ params: expect.objectContaining({ branch_id: "branch", page: 2 }) }));
  fireEvent.click(screen.getByLabelText("Archive yard.jpg"));
  expect(await screen.findByText("JOB-000001")).toBeVisible();
  expect(screen.queryByText("JOB-000002")).toBeNull();
  expect(screen.queryByText("Remove job link")).toBeNull();
  expect(screen.getByText(/every linked location and job/)).toBeVisible();
  expect(screen.getByText("Confirm archive")).toBeVisible();
  expect(get).toHaveBeenCalledTimes(4);
});

const exactJob = "12345678-abcd-4321-9876-123456789abc";

it.each([
  ["job-000002", "j2", { job_number: "JOB-000002" }],
  [exactJob.toUpperCase(), exactJob, { job_id: exactJob }],
  [exactJob.replaceAll("-", ""), exactJob, { job_id: exactJob }],
] as const)("looks up %s on a customer file and links and unlinks it", async (term, id, params) => {
  const candidate = { id, job_number: "JOB-000002", linked: false };
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(loadedFiles)
    .mockResolvedValueOnce({ data: { ...fileJobPage, items: [] } })
    .mockResolvedValueOnce({ data: { ...fileJobPage, items: [candidate], ...params } })
    .mockResolvedValueOnce(loadedFiles)
    .mockResolvedValueOnce({ data: { ...fileJobPage, items: [{ ...candidate, linked: true }] } })
    .mockResolvedValueOnce(loadedFiles);
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: { ...fileWithLinks, linked_job_id: id } });
  vi.mocked(apiClient.delete).mockResolvedValueOnce({ data: fileWithLinks });
  render(<MemoryRouter><CustomerFiles customerId="customer" canManage canReadJobs /></MemoryRouter>);
  fireEvent.click(await screen.findByText("View linked jobs"));
  expect(await screen.findByText("No linked jobs.")).toBeVisible();
  const input = screen.getByLabelText("Job number or ID for yard.jpg");
  fireEvent.change(input, { target: { value: "JOB-00" } });
  expect(screen.getByRole("button", { name: "Find job to link" })).toBeDisabled();
  fireEvent.change(input, { target: { value: term } });
  fireEvent.click(screen.getByText("Find job to link"));
  fireEvent.click(await screen.findByLabelText("Link yard.jpg to JOB-000002"));
  expect(get.mock.calls[2][1]?.params).toEqual({ branch_id: "branch", page: 1, ...params });
  const path = `/api/v1/customers/customer/files/photo/jobs/${id}`;
  expect(apiClient.put).toHaveBeenCalledWith(path, undefined, expect.objectContaining({ params: { branch_id: "branch" } }));
  fireEvent.click(await screen.findByText("View linked jobs"));
  fireEvent.click(await screen.findByLabelText("Unlink yard.jpg from JOB-000002"));
  expect(await screen.findByText(/Job link removed/)).toBeVisible();
  expect(apiClient.delete).toHaveBeenCalledWith(path, expect.objectContaining({ params: { branch_id: "branch" } }));
});

it("hides the old file link action during edits and rejects a different job or missing ID echo", async () => {
  const candidate = { id: exactJob, job_number: "JOB-000002", linked: false };
  const hit = { ...fileJobPage, job_id: exactJob, items: [candidate] };
  vi.mocked(apiClient.get).mockResolvedValueOnce(loadedFiles)
    .mockResolvedValueOnce({ data: fileJobPage })
    .mockResolvedValueOnce({ data: hit })
    .mockResolvedValueOnce({ data: { ...hit, items: [{ ...candidate, id: "other" }] } })
    .mockResolvedValueOnce({ data: { ...hit, job_id: undefined } });
  render(<MemoryRouter><CustomerFiles customerId="customer" canManage canReadJobs /></MemoryRouter>);
  fireEvent.click(await screen.findByText("View linked jobs"));
  await screen.findByText("JOB-000001");
  const input = screen.getByLabelText("Job number or ID for yard.jpg");
  fireEvent.change(input, { target: { value: exactJob } });
  expect(screen.queryByText("Remove job link")).toBeNull();
  fireEvent.click(screen.getByText("Find job to link"));
  await screen.findByText("Link file to job");
  fireEvent.change(input, { target: { value: "JOB-00" } });
  expect(screen.queryByText("Link file to job")).toBeNull();
  fireEvent.change(input, { target: { value: exactJob } });
  fireEvent.click(await screen.findByText("Retry job links"));
  expect(await screen.findByText(/Job links unavailable/)).toBeVisible();
  expect(screen.queryByText("Link file to job")).toBeNull();
  expect(screen.getByText("View photo")).toBeEnabled();
});

it.each([{ file_id: "other" }, { customer_id: "other" }, { branch_id: "other" }, { archive_version: 1 },
  { items: [{ ...fileJobPage.items[0], linked: false }] }])("isolates mismatched job link responses %o", async change => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(loadedFiles)
    .mockResolvedValueOnce({ data: { ...fileJobPage, ...change } }).mockResolvedValueOnce({ data: fileJobPage }).mockResolvedValueOnce(loadedFiles);
  const ui = (allow: boolean) => <MemoryRouter><CustomerFiles customerId="customer" canManage={false} canReadJobs={allow} /></MemoryRouter>;
  const view = render(ui(true));
  fireEvent.click(await screen.findByText("View linked jobs"));
  const retry = await screen.findByText("Retry job links");
  expect(screen.queryByText("JOB-000001")).toBeNull();
  fireEvent.click(retry);
  expect(await screen.findByText("JOB-000001")).toBeVisible();
  expect(screen.queryByText("Find job to link")).toBeNull();
  expect(screen.queryByText("Remove job link")).toBeNull();
  expect(screen.getByText("View photo")).toBeEnabled();
  view.rerender(ui(false));
  expect(screen.queryByText("JOB-000001")).toBeNull();
  expect(await screen.findByText("View photo")).toBeVisible();
  expect(screen.queryByText("View linked jobs")).toBeNull();
});

it("requires a new confirmation with refreshed file details after a concurrent change", async () => {
  const updated = { ...activeFile, archive_version: 4, caption: "New work order", caption_version: 3 };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { ...page.data, items: [activeFile] } })
    .mockResolvedValueOnce({ data: { ...page.data, items: [updated] } }).mockResolvedValueOnce(empty);
  const put = vi.mocked(apiClient.put)
    .mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: "FILE_REVIEW_CHANGED" } } } })
    .mockResolvedValueOnce({ data: { ...updated, archive_version: 5, archived: true } });
  render(<CustomerFiles customerId="customer" canManage />);
  fireEvent.click(await screen.findByLabelText("Archive yard.jpg"));
  fireEvent.click(screen.getByText("Confirm archive"));
  expect(await screen.findByText("New work order")).toBeVisible();
  expect(screen.getByText(/The file changed before confirmation/)).toBeVisible();
  expect(screen.queryByText("Confirm archive")).toBeNull();
  expect(put).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByLabelText("Archive yard.jpg"));
  fireEvent.click(screen.getByText("Confirm archive"));
  expect(await screen.findByText("Archived yard.jpg.")).toBeVisible();
  expect(put.mock.calls[1][1]).toEqual({ archived: true, version: 4, sha256: file.sha256 });
});

it("checks the exact archived file from activity and refreshes the timeline on restore", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ data: { items: [archivedFile], has_more: false } }).mockResolvedValueOnce(empty);
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: { ...activeFile, archive_version: 2 } });
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(<QueryClientProvider client={client}>
    <CustomerFiles customerId="customer" canManage initialFile={file.id} />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText("Check archived files for this file"));
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  expect(get.mock.calls[1][1]?.params).toMatchObject({ file_id: file.id, archived_only: true, branch_id: "branch" });
  expect(invalidate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Confirm restore"));
  expect(await screen.findByText("Restored yard.jpg to active files.")).toBeVisible();
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["customer-timeline", "customer"] });
  client.clear();
});

it("keeps archive lookup private when a reader opens an unavailable activity file", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(empty);
  render(<CustomerFiles customerId="customer" canManage={false} initialArchived initialFile={file.id} />);
  expect(await screen.findByText("The selected file is unavailable for this customer.")).toBeVisible();
  expect(screen.queryByText("Check archived files for this file")).toBeNull();
  expect(apiClient.get).toHaveBeenCalledOnce();
});

it("keeps an unsent upload across withheld pages and verifies the original file on retry", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ data: { items: [null], withheld: 19, has_more: true } })
    .mockResolvedValueOnce({ data: { items: [file], has_more: false } })
    .mockResolvedValueOnce(page);
  const send = vi.mocked(apiClient.post).mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({ data: file, status: 201 });
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("No files saved here yet.");
  const original = photo("abc");
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files: [original] } });
  await screen.findByText("Retry unverified files");
  fireEvent.click(screen.getByText("Refresh files"));
  expect(await screen.findByRole("alert")).toHaveTextContent("20 withheld");
  expect(screen.getByLabelText("Choose customer file")).toBeDisabled();
  expect(screen.queryByText("Retry unverified files")).toBeNull();
  fireEvent.click(screen.getByText("More files"));
  fireEvent.click(await screen.findByText("Retry unverified files"));
  expect(get.mock.calls[2][1]?.params).toMatchObject({ page: 2 });
  expect(await screen.findByText("Saved yard.jpg.")).toBeVisible();
  expect(send.mock.calls.map(call => call[1])).toEqual([original, original]);
});

it("isolates duplicate IDs, broken links and server omissions without disabling a verified site file", async () => {
  const duplicate = { ...linked, id: "conflict", filename: "conflict.jpg" };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: {
    items: [linked, duplicate, { ...duplicate, sha256: "" }, { ...linked, id: "lost", location_ids: [] }],
    location_id: "east", location_active: true, has_more: false, withheld: 2,
  } }).mockResolvedValueOnce({ data: photo("abc") });
  render(<CustomerFiles customerId="customer" sites={[east]} initialSite="east" canManage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("5 withheld");
  expect(screen.queryByText("conflict.jpg")).toBeNull();
  expect(screen.getByLabelText("Choose customer file")).toBeEnabled();
  fireEvent.click(screen.getByText("View photo"));
  expect(await screen.findByRole("img")).toHaveAttribute("alt", "yard.jpg");
  expect(vi.mocked(apiClient.get).mock.calls.at(-1)?.[1]?.params).toMatchObject({ location_id: "east" });
});

it("distinguishes an unreadable exact file from an absent file", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [], withheld: 1, has_more: false } });
  render(<CustomerFiles customerId="customer" initialFile="photo" canManage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("1 withheld");
  expect(screen.queryByText("Check archived files for this file")).toBeNull();
  expect(screen.queryByText("The selected file is unavailable for this customer.")).toBeNull();
  expect(screen.getByText("Show all customer files")).toBeEnabled();
});

const jobFiles = { data: { ...empty.data, job_id: "job", job_only: true } };

async function chooseJobUpload(files: File[], atSite = false) {
  render(<CustomerFiles customerId="customer" jobId="job" sites={[west]} canManage />);
  await screen.findByText("No files saved here yet.");
  fireEvent.change(screen.getByLabelText("Job file view"), { target: { value: "linked" } });
  await screen.findByText("No matching files linked to this job.");
  if (atSite) {
    fireEvent.change(screen.getByLabelText("File location"), { target: { value: "west" } });
    await screen.findByText("No files match these filters.");
  }
  fireEvent.change(screen.getByLabelText("Choose customer file"), { target: { files } });
}

it("requires explicit retry after restoring a duplicate to confirm both requested links", async () => {
  const restored = { ...activeFile, archive_version: 2 };
  vi.mocked(apiClient.get).mockResolvedValueOnce(empty).mockResolvedValueOnce(jobFiles).mockResolvedValueOnce(jobFiles)
    .mockResolvedValueOnce({ data: { ...page.data, items: [archivedFile] } }).mockResolvedValue(empty);
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: restored });
  const send = vi.mocked(apiClient.post).mockRejectedValueOnce({
    response: { status: 409, data: { detail: { code: "FILE_ARCHIVED", file_id: "photo" } } },
  }).mockResolvedValueOnce({ status: 200, data: { ...restored, location_ids: ["east", "west"], linked_job_id: "job" } });
  const selected = photo("abc", "renamed.jpg");
  await chooseJobUpload([selected], true);
  fireEvent.click(await screen.findByText("Find archived copy"));
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  fireEvent.click(screen.getByText("Confirm restore"));
  expect(await screen.findByText("Restored. Retry to confirm the requested links.")).toBeVisible();
  expect(send).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("Retry destination for renamed.jpg")).toHaveValue("west");
  expect(screen.getByLabelText("Link renamed.jpg to this job on retry")).toBeChecked();
  fireEvent.click(screen.getByText("Retry unverified files"));
  expect(await screen.findByText(/Already saved as yard.jpg.*90 Pine.*Linked to this job/)).toBeVisible();
  expect(send).toHaveBeenCalledTimes(2);
  for (const call of send.mock.calls) {
    expect(call[1]).toBe(selected);
    expect(call[2]?.params).toMatchObject({ job_id: "job", location_id: "west", branch_id: "branch" });
  }
});

it("withholds an archived copy whose digest differs from the selected upload", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(empty).mockResolvedValueOnce(jobFiles)
    .mockResolvedValueOnce({ data: { ...page.data, items: [{ ...archivedFile, sha256: "0".repeat(64) }] } });
  vi.mocked(apiClient.post).mockRejectedValueOnce({
    response: { status: 409, data: { detail: { code: "FILE_ARCHIVED", file_id: "photo" } } },
  });
  await chooseJobUpload([photo("abc")]);
  fireEvent.click(await screen.findByText("Find archived copy"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  expect(screen.queryByText("Restore file")).toBeNull();
  expect(apiClient.put).not.toHaveBeenCalled();
});

it("keeps an unsent batch after a missing job and changes only the explicitly chosen retry", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(empty).mockResolvedValueOnce(jobFiles)
    .mockResolvedValueOnce(jobFiles).mockResolvedValue(empty);
  const send = vi.mocked(apiClient.post).mockRejectedValueOnce({ response: { status: 404 } })
    .mockResolvedValueOnce({ status: 201, data: { ...file, location_ids: ["west"] } });
  await chooseJobUpload([photo("abc"), photo("def", "next.jpg")], true);
  expect(await screen.findByText("Not sent.")).toBeVisible();
  expect(get.mock.calls.at(-1)?.[1]?.params).not.toHaveProperty("job_id");
  expect(screen.getByLabelText("Job file view")).toHaveValue("customer");
  expect(send).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByLabelText("Link yard.jpg to this job on retry"));
  fireEvent.click(screen.getByLabelText("Retry only yard.jpg"));
  expect(await screen.findByText(/Saved yard.jpg. Linked to 90 Pine/)).toBeVisible();
  expect(send.mock.calls[1][2]?.params).toEqual({ branch_id: "branch", location_id: "west" });
  expect(screen.getByLabelText("Link next.jpg to this job on retry")).toBeChecked();
  expect(screen.getByLabelText("Retry destination for next.jpg")).toHaveValue("west");
  expect(send).toHaveBeenCalledTimes(2);
});

it("discards pending job files if the customer access recheck fails", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce(empty).mockResolvedValueOnce(jobFiles)
    .mockRejectedValueOnce({ response: { status: 403 } }).mockResolvedValueOnce(empty);
  vi.mocked(apiClient.post).mockRejectedValueOnce({ response: { status: 404 } });
  await chooseJobUpload([photo("abc")]);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  fireEvent.click(screen.getByText("Refresh files"));
  await screen.findByText("No files saved here yet.");
  expect(screen.queryByText("Retry unverified files")).toBeNull();
  expect(apiClient.post).toHaveBeenCalledTimes(1);
});

it("opens archived directory links directly and checks the exact active file after a confirmed restore", async () => {
  const restored = { ...activeFile, archive_version: 2 };
  const get = vi.mocked(apiClient.get)
    .mockResolvedValueOnce({ data: { items: [archivedFile], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [restored], has_more: false } });
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: restored });
  render(<CustomerFiles customerId="customer" canManage initialArchived initialFile={file.id} />);
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  expect(get.mock.calls[0][1]?.params).toMatchObject({ file_id: file.id, archived_only: true });
  expect(screen.queryByRole("link", { name: "Download" })).toBeNull();
  fireEvent.click(screen.getByText("Confirm restore"));
  expect(await screen.findByText("Restored yard.jpg to active files.")).toBeVisible();
  expect(await screen.findByRole("button", { name: "View photo" })).toBeEnabled();
  expect(get.mock.calls[1][1]?.params).toMatchObject({ file_id: file.id, branch_id: "branch" });
  expect(get.mock.calls[1][1]?.params).not.toHaveProperty("archived_only");
});

it("keeps the archived file selected when reviewing its linked jobs before restore", async () => {
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [archivedFile], has_more: false } })
    .mockResolvedValueOnce({ data: { ...fileJobPage, archived: true, archive_version: 1 } });
  render(<MemoryRouter><CustomerFiles customerId="customer" canManage canReadJobs initialFile="photo" initialArchived /></MemoryRouter>);
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  expect(await screen.findByRole("link", { name: "JOB-000001" }))
    .toHaveAttribute("href", "/jobs/j1?returnTo=%2Fcustomers%2Fcustomer%23archived-file-photo");
  expect(screen.queryByText("Remove job link")).toBeNull();
  expect(apiClient.put).not.toHaveBeenCalled();
});

it.each(["absent", "without-location"])("never broadens a missing property file link (%s)", async initialSite => {
  const get = vi.mocked(apiClient.get).mockResolvedValue(empty);
  render(<CustomerFiles customerId="customer" canManage initialArchived initialSite={initialSite}
    requireKnownSite siteRouteKey="landing" sites={[east, west]} />);
  expect(screen.getByText(/selected file location is missing/)).toBeVisible();
  expect(get).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "west" } });
  expect(await screen.findByText("No files match these filters.")).toBeVisible();
  expect(get).toHaveBeenCalledOnce();
  expect(get.mock.calls[0][1]?.params).toMatchObject({ location_id: "west", archived_only: true });
});

it("retains a removed location after a 404 until the operator changes the scope", async () => {
  const get = vi.mocked(apiClient.get).mockRejectedValueOnce({ response: { status: 404 } }).mockResolvedValueOnce(empty);
  render(<CustomerFiles customerId="customer" canManage initialSite="east" requireKnownSite sites={[east, west]} />);
  expect(await screen.findByText(/This file location is unavailable/)).toBeVisible();
  expect(screen.getByLabelText("File location")).toHaveValue("east");
  expect(get).toHaveBeenCalledOnce();
  expect(screen.getByLabelText("Choose customer file")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "" } });
  expect(await screen.findByText("No files saved here yet.")).toBeVisible();
  expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ location_id: undefined });
});

it.each([false, true])("preserves both file and location through a linked job (archived %s)", async archived => {
  const item = { ...(archived ? archivedFile : fileWithLinks), location_ids: ["west", "east"] };
  const get = vi.mocked(apiClient.get)
    .mockResolvedValueOnce({ data: { items: [item], has_more: false, location_id: "east", location_active: true } })
    .mockResolvedValueOnce({ data: { ...fileJobPage, archived, archive_version: item.archive_version } })
    .mockResolvedValueOnce(empty);
  render(<MemoryRouter><CustomerFiles customerId="customer" canManage canReadJobs initialFile="photo"
    initialSite="east" sites={[east, west]} requireKnownSite siteRouteKey="link" initialArchived={archived} /></MemoryRouter>);
  fireEvent.click(await screen.findByText("View linked jobs"));
  const back = "/customers/customer#" + (archived ? "archived-" : "") + "location-files-east/file-photo";
  expect(await screen.findByRole("link", { name: "JOB-000001" }))
    .toHaveAttribute("href", "/jobs/j1?returnTo=" + encodeURIComponent(back));
  expect(get.mock.calls[0][1]?.params).toMatchObject({ file_id: "photo", location_id: "east" });
  fireEvent.click(screen.getByText(archived ? "Show archived files at this location" : "Show files at this location"));
  expect(await screen.findByText("No files match these filters.")).toBeVisible();
  expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ file_id: undefined, location_id: "east" });
});

it("requires an explicit customer lookup when a selected file was moved away from the site", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ data: { items: [{ ...fileWithLinks, location_ids: ["west"] }], has_more: false } });
  render(<CustomerFiles customerId="customer" canManage initialFile="photo"
    initialSite="east" sites={[east, west]} requireKnownSite siteRouteKey="link" />);
  expect(await screen.findByText("The selected file is unavailable at this location.")).toBeVisible();
  expect(get).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByText("Check this file across customer locations"));
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(get.mock.calls[1][1]?.params).toMatchObject({ file_id: "photo", location_id: undefined });
});

it("keeps the selected file through a site-specific restore and a confirmed move", async () => {
  const restored = { ...activeFile, archive_version: 2 };
  const moved = { ...restored, location_ids: ["west"] };
  const get = vi.mocked(apiClient.get)
    .mockResolvedValueOnce({ data: { items: [archivedFile], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [restored], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [moved], has_more: false } });
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: restored }).mockResolvedValueOnce({ data: moved });
  render(<CustomerFiles customerId="customer" canManage initialArchived initialFile="photo"
    initialSite="east" sites={[east, west]} requireKnownSite siteRouteKey="link" />);
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  fireEvent.click(screen.getByText("Confirm restore"));
  fireEvent.click(await screen.findByText(/Linked locations.*Manage links/));
  fireEvent.change(screen.getByLabelText(/Move yard.jpg from 12 Elm/), { target: { value: "west" } });
  fireEvent.click(screen.getByRole("button", { name: /Move yard.jpg from 12 Elm.*to 90 Pine/ }));
  expect(await screen.findByText(/File location · 90 Pine/)).toBeVisible();
  expect(await screen.findByText("yard.jpg")).toBeVisible();
  expect(get.mock.calls.map(([, config]) => config?.params)).toMatchObject([
    { location_id: "east", file_id: "photo", archived_only: true },
    { location_id: "east", file_id: "photo" },
    { location_id: "west", file_id: "photo" },
  ]);
});

it("keeps an unresolved customer-only duplicate across selections and opens the restored original", async () => {
  const restored = { ...activeFile, archive_version: 2 };
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ data: { items: [archivedFile], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [restored], has_more: false } });
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: restored });
  const send = vi.mocked(apiClient.post).mockRejectedValueOnce({
    response: { status: 409, data: { detail: { code: "FILE_ARCHIVED", file_id: "photo" } } },
  }).mockRejectedValueOnce(new Error("offline"));
  render(<CustomerFiles customerId="customer" canManage />);
  await screen.findByText("No files saved here yet.");
  const picker = screen.getByLabelText("Choose customer file");
  fireEvent.change(picker, { target: { files: [photo("abc", "renamed.jpg")] } });
  await screen.findByText("Find archived copy");
  fireEvent.change(picker, { target: { files: [photo("def", "next.jpg")] } });
  await screen.findByText("Retry unverified files");
  fireEvent.click(screen.getByText("Find archived copy"));
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  fireEvent.click(screen.getByText("Confirm restore"));
  expect(await screen.findByText("View photo")).toBeEnabled();
  expect(get.mock.calls.at(-1)?.[1]?.params).toMatchObject({ file_id: file.id, branch_id: "branch" });
  expect(get.mock.calls.at(-1)?.[1]?.params).not.toHaveProperty("archived_only");
  expect(screen.getByText("Retry unverified files")).toBeEnabled();
  expect(screen.queryByText("Find archived copy")).toBeNull();
  expect(send).toHaveBeenCalledTimes(2);
});

it.each([{ caption: "Unexpected" }, { location_ids: ["west"] }, { filename: "different.jpg" }])(
  "does not confirm a restore with changed file details %o", async change => {
    vi.mocked(apiClient.get).mockResolvedValue({ data: { items: [archivedFile], has_more: false } });
    vi.mocked(apiClient.put).mockResolvedValueOnce({ data: { ...activeFile, archive_version: 2, ...change } });
    render(<CustomerFiles customerId="customer" canManage initialFile={file.id} initialArchived />);
    fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
    fireEvent.click(screen.getByText("Confirm restore"));
    expect(await screen.findByText(/File change unconfirmed/)).toBeVisible();
    expect(screen.queryByText("Restored yard.jpg to active files.")).toBeNull();
  },
);

it("keeps the restored digest bound when rechecking the active copy", async () => {
  const restored = { ...activeFile, archive_version: 2 };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [archivedFile], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [{ ...restored, sha256: "a".repeat(64) }], has_more: false } });
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: restored });
  render(<CustomerFiles customerId="customer" canManage initialFile={file.id} initialArchived />);
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  fireEvent.click(screen.getByText("Confirm restore"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  expect(screen.queryByText("Restored yard.jpg to active files.")).toBeNull();
  expect(screen.queryByText("View photo")).toBeNull();
});

it("accepts the same property links in a different order on restore", async () => {
  const original = { ...archivedFile, location_ids: ["west", "east"] };
  const restored = { ...activeFile, location_ids: ["east", "west"], archive_version: 2 };
  vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [original], has_more: false } })
    .mockResolvedValueOnce({ data: { items: [restored], has_more: false } });
  vi.mocked(apiClient.put).mockResolvedValueOnce({ data: restored });
  render(<CustomerFiles customerId="customer" canManage initialFile={file.id} initialArchived sites={[east, west]} />);
  fireEvent.click(await screen.findByLabelText("Restore yard.jpg"));
  fireEvent.click(screen.getByText("Confirm restore"));
  expect(await screen.findByText("View photo")).toBeEnabled();
  expect(screen.getByText("Restored yard.jpg to active files.")).toBeVisible();
  fireEvent.click(screen.getByText("Linked locations (2) · Manage links"));
  expect(screen.getByText(/12 Elm.*Linked/)).toBeVisible();
  expect(screen.getByText(/90 Pine.*Linked/)).toBeVisible();
});

it("retains every matched property on the body request and rejects a stale result", async () => {
  const match = { ...file, has_location: true, matching_locations: ["Elm", "Pine"], matching_location_ids: ["east", "west"] };
  const detail = { ...file, archived: false, archive_version: 2, location_ids: ["west", "east", "third"] };
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce({ data: { items: [detail], has_more: false } })
    .mockRejectedValueOnce({ response: { status: 404 } });
  render(<SavedFilePreview match={match} close={vi.fn()} refresh={vi.fn()} />);
  await screen.findByText(/saved file changed/);
  expect(screen.queryByRole("link", { name: "Download" })).toBeNull();
  const [url, config] = get.mock.calls[1];
  const params = new URL(axios.getUri({ ...config, url }), "https://example.test").searchParams;
  expect(params.getAll("location_id")).toEqual(["east", "west"]);
  expect(params.get("expected_version")).toBe("2");
});

it("preserves the no-location filter on the body request", async () => {
  const get = vi.mocked(apiClient.get).mockResolvedValueOnce(page)
    .mockResolvedValueOnce({ data: { items: [unlinked], has_more: false } })
    .mockResolvedValueOnce({ data: photo("abc") });
  render(<CustomerFiles customerId="customer" canManage sites={[east]} />);
  await screen.findByText("yard.jpg");
  fireEvent.change(screen.getByLabelText("File location"), { target: { value: "without-location" } });
  await screen.findByText(/No linked locations/);
  fireEvent.click(screen.getByText("View photo"));
  expect(await screen.findByRole("img")).toBeVisible();
  expect(get.mock.calls.at(-1)?.[1]?.params).toEqual({ branch_id: "branch", without_location: true });
});
