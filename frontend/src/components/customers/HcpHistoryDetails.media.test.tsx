import { createHash } from "node:crypto";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";
import { HcpHistoryDetails, RecoveredAttachment } from "./HcpHistoryDetails";

vi.mock("../../api/client", () => ({
  apiClient: { get: vi.fn() },
}));

const get = vi.mocked(apiClient.get);

function bytes(...values: number[]) {
  const body = new Blob([new Uint8Array(values)], { type: "image/jpeg" });
  Object.defineProperty(body, "arrayBuffer", {
    value: async () => new Uint8Array(values).buffer,
  });
  return body;
}

function digest(body: Blob) {
  return body.arrayBuffer().then((value) => createHash("sha256").update(new Uint8Array(value)).digest("hex"));
}

type Attachment = HcpCustomerSourceHistory["jobs"][number]["attachments"][number];

async function attachment(body: Blob, overrides: Partial<Attachment> = {}): Promise<Attachment> {
  return {
    source_id: "attachment-1",
    file_name: "fixture.jpg",
    file_type: "image/jpeg",
    size_bytes: body.size,
    content_sha256: await digest(body),
    status: "RECOVERED",
    body_available: true,
    conflict_reason: null,
    view_url: "/api/v1/migration/source-history/attachments/attachment-1",
    ...overrides,
  };
}

describe("RecoveredAttachment source evidence integrity", () => {
  beforeEach(() => {
    get.mockReset();
    vi.stubGlobal("IntersectionObserver", class {
      private readonly callback: IntersectionObserverCallback;
      constructor(callback: IntersectionObserverCallback) {
        this.callback = callback;
      }
      observe(element: Element) {
        this.callback([{ isIntersecting: true, target: element } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
      }
      disconnect() {}
      unobserve() {}
      takeRecords() { return []; }
      root = null;
      rootMargin = "0px";
      thresholds = [0];
    });
    vi.stubGlobal("crypto", {
      subtle: {
        digest: vi.fn(async (_algorithm: string, value: ArrayBuffer) => {
          const result = createHash("sha256").update(new Uint8Array(value)).digest();
          return result.buffer.slice(result.byteOffset, result.byteOffset + result.byteLength);
        }),
      },
    });
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn() });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
  });

  it("checks only the requested file and discards the old preview after a listing change", async () => {
    const body = bytes(1, 2, 3);
    const pending = await attachment(body, {
      source_id: "doc #1", status: "VERIFICATION_PENDING", verification_key: "a".repeat(64),
      body_available: false, view_url: null,
    });
    const history = (key: string) => ({
      source_customer_id: "owner", source_manifest_sha256: "pin", counts: {},
      appointments: [], estimates: [], invoices: [],
      jobs: [{ source_id: "job", source_customer_id: "owner", attachments: [
        { ...pending, verification_key: key }, { ...pending, source_id: "other", file_name: "other.jpg" },
      ] }],
    }) as unknown as HcpCustomerSourceHistory;
    const refresh = vi.fn();
    get.mockResolvedValueOnce({ data: bytes(7, 8, 9) } as never).mockResolvedValueOnce({ data: body } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:checked");
    const view = render(<HcpHistoryDetails history={history("a".repeat(64))} compact retryFiles={refresh} />);
    fireEvent.click(screen.getByText("Browse files across jobs"));
    const gallery = within(screen.getByRole("region", { name: "Files across historical jobs" }));
    fireEvent.change(gallery.getByLabelText("Historical file filter"), { target: { value: "available" } });
    expect(get).not.toHaveBeenCalled();
    expect(screen.queryByText("Some imported files are unavailable")).toBeNull();
    fireEvent.click(gallery.getByText("Verify and open fixture.jpg"));
    expect(await gallery.findByText("Retry fixture.jpg")).toBeVisible();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
    fireEvent.click(gallery.getByText("Retry fixture.jpg"));
    expect(await gallery.findByText("Download fixture.jpg")).toBeVisible();
    expect(get).toHaveBeenCalledTimes(2);
    for (const [url, config] of get.mock.calls) {
      expect(url).toBe("/api/v1/migration/source-history/attachments/doc%20%231");
      expect(config?.params).toEqual({ verification_key: "a".repeat(64) });
    }
    fireEvent.click(screen.getByText("Refresh imported file list"));
    expect(refresh).toHaveBeenCalledOnce();
    view.rerender(<HcpHistoryDetails history={history("b".repeat(64))} compact retryFiles={refresh} />);
    expect(gallery.queryByText("Download fixture.jpg")).toBeNull();
    expect(gallery.getByText("Verify and open fixture.jpg")).toBeVisible();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:checked");
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("releases offscreen bytes and verifies a fresh response when returning", async () => {
    let intersect!: (visible: boolean) => void;
    vi.stubGlobal("IntersectionObserver", class {
      constructor(callback: IntersectionObserverCallback) {
        intersect = visible => callback([{ isIntersecting: visible } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
      }
      observe() {}
      disconnect() {}
    });
    const body = bytes(1, 2, 3);
    const record = await attachment(body);
    get.mockResolvedValueOnce({ data: body } as never)
      .mockResolvedValueOnce({ data: bytes(3, 2, 1) } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:first");
    render(<RecoveredAttachment attachment={record} scopeIdentity="manifest:customer:job" />);
    expect(get).not.toHaveBeenCalled();
    act(() => intersect(true));
    expect(await screen.findByRole("link")).toHaveAttribute("href", "blob:first");
    act(() => intersect(false));
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:first");
    expect(screen.queryByRole("link")).toBeNull();
    act(() => intersect(true));
    expect(await screen.findByText(/could not be opened/)).toBeVisible();
    expect(get).toHaveBeenCalledTimes(2);
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
  });

  it("retries an interrupted transfer and rechecks bytes before enabling download", async () => {
    const body = bytes(4, 5, 6);
    const record = await attachment(body);
    get.mockRejectedValueOnce(new Error("timeout"))
      .mockResolvedValueOnce({ data: bytes(4, 5, 7) } as never)
      .mockResolvedValueOnce({ data: body } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:retry");
    render(<RecoveredAttachment attachment={record} scopeIdentity="manifest:customer:job" />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry fixture.jpg" }));
    const retry = await screen.findByRole("button", { name: "Retry fixture.jpg" });
    expect(URL.createObjectURL).not.toHaveBeenCalled();
    fireEvent.click(retry);
    expect(await screen.findByRole("link")).toHaveAttribute("href", "blob:retry");
    expect(get).toHaveBeenCalledTimes(3);
    expect(URL.createObjectURL).toHaveBeenCalledOnce();
  });

  it("revokes and refetches when the digest changes at the same URL", async () => {
    const firstBody = bytes(1, 2, 3);
    const replacementBody = bytes(4, 5, 6);
    const first = await attachment(firstBody);
    const replacement = await attachment(replacementBody);
    get.mockResolvedValueOnce({ data: firstBody } as never).mockResolvedValueOnce({ data: replacementBody } as never);
    vi.mocked(URL.createObjectURL).mockReturnValueOnce("blob:first").mockReturnValueOnce("blob:replacement");

    const view = render(<RecoveredAttachment attachment={first} scopeIdentity="manifest:customer:job" />);
    expect(await screen.findByRole("link")).toHaveAttribute("href", "blob:first");

    view.rerender(<RecoveredAttachment attachment={replacement} scopeIdentity="manifest:customer:job" />);
    expect(await screen.findByRole("link")).toHaveAttribute("href", "blob:replacement");
    expect(get).toHaveBeenCalledTimes(2);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:first");
  });

  it("ignores a late response from an earlier attachment version", async () => {
    const oldBody = bytes(7, 8, 9);
    const currentBody = bytes(10, 11, 12);
    const oldAttachment = await attachment(oldBody);
    const currentAttachment = await attachment(currentBody);
    let resolveOld!: (value: { data: Blob }) => void;
    get.mockReturnValueOnce(new Promise((resolve) => { resolveOld = resolve; }) as never)
      .mockResolvedValueOnce({ data: currentBody } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:current");

    const view = render(<RecoveredAttachment attachment={oldAttachment} scopeIdentity="manifest:customer:job" />);
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    view.rerender(<RecoveredAttachment attachment={currentAttachment} scopeIdentity="manifest:customer:job" />);
    expect(await screen.findByRole("link")).toHaveAttribute("href", "blob:current");

    resolveOld({ data: oldBody });
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("link")).toHaveAttribute("href", "blob:current");
  });

  it("fails closed for wrong-size and same-size wrong-hash bodies", async () => {
    const expectedBody = bytes(1, 3, 5);
    const evidence = await attachment(expectedBody);
    get.mockResolvedValueOnce({ data: bytes(1, 3) } as never)
      .mockResolvedValueOnce({ data: bytes(2, 4, 6) } as never);

    const view = render(<RecoveredAttachment attachment={evidence} scopeIdentity="manifest:customer:job" />);
    expect(await screen.findByText(/could not be opened/i)).toBeVisible();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();

    view.rerender(<RecoveredAttachment attachment={evidence} scopeIdentity="manifest-2:customer:job" />);
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/could not be opened/i)).toBeVisible();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it.each([
    ["invalid verification key", { verification_key: "bad" }],
    ["held status", { status: "HELD" }],
    ["conflict", { conflict_reason: "custody conflict" }],
    ["wrong source ID", { view_url: "/api/v1/migration/source-history/attachments/attachment-2" }],
    ["cross-origin URL", { view_url: "https://example.invalid/api/v1/migration/source-history/attachments/attachment-1" }],
    ["noncanonical route", { view_url: "/api/v1/other/attachments/attachment-1" }],
  ])("does not fetch a malformed DTO with %s", async (_label, overrides) => {
    const body = bytes(1, 2, 3);
    const evidence = await attachment(body, overrides);
    render(<RecoveredAttachment attachment={evidence} scopeIdentity="manifest:customer:job" />);

    expect(await screen.findByText(/could not be opened/i)).toBeVisible();
    expect(get).not.toHaveBeenCalled();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it.each([
    [null, "application/octet-stream", "attachment-1.pdf"],
    ["Site plan", "application/pdf", "Site plan.pdf"],
    ["Site plan", "image/png", "Site plan"],
    ["Saved.original", "application/pdf", "Saved.original"],
  ])("uses verified PDF bytes to suggest a local name for %s with type %s", async (file_name, file_type, expected) => {
    const body = bytes(...new TextEncoder().encode("%PDF-1.7\n%%EOF\n"));
    const evidence = await attachment(body, { file_name, file_type });
    get.mockResolvedValueOnce({ data: body } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:checked");
    const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      render(<RecoveredAttachment attachment={evidence} scopeIdentity="manifest:customer:job" />);
      fireEvent.click(await screen.findByRole("button", { name: "Download " + expected }));
      expect(clicked.mock.contexts[0]).toMatchObject({ href: "blob:checked", download: expected });
      expect(evidence.file_name).toBe(file_name);
      if (file_type === "application/octet-stream") expect(screen.queryByRole("link")).toBeNull();
    } finally {
      clicked.mockRestore();
    }
  });

  it("downloads only the verified body with its own filename and no active preview", async () => {
    const body = bytes(6, 7, 8);
    const evidence = await attachment(body, { file_name: "old/report.html", file_type: "text/html" });
    get.mockResolvedValueOnce({ data: body } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:verified");
    const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      const view = render(<RecoveredAttachment attachment={evidence} scopeIdentity="tenant:customer:job" />);
      fireEvent.click(await screen.findByRole("button", { name: "Download report.html" }));
      expect(clicked).toHaveBeenCalledTimes(1);
      expect(clicked.mock.contexts[0]).toMatchObject({ href: "blob:verified", download: "report.html" });
      expect(screen.queryByRole("link")).toBeNull();
      expect(URL.createObjectURL).toHaveBeenCalledWith(expect.objectContaining({ type: "application/octet-stream" }));
      view.rerender(<RecoveredAttachment attachment={{ ...evidence, body_available: false }} scopeIdentity="tenant:customer:job" />);
      expect(screen.queryByRole("button")).toBeNull();
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:verified");
    } finally {
      clicked.mockRestore();
    }
  });

  it("keeps a verified download when the browser cannot render a photo", async () => {
    const body = bytes(1, 2, 3);
    get.mockResolvedValueOnce({ data: body } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:photo");
    render(<RecoveredAttachment attachment={await attachment(body)} scopeIdentity="manifest:customer:job" />);
    fireEvent.error(await screen.findByRole("img"));
    expect(screen.getByText(/Preview unavailable/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Download fixture.jpg" })).toBeEnabled();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("finds files across owned jobs, pages held references, and focuses the exact parent", async () => {
    const body = bytes(1, 2, 3);
    const recovered = await attachment(body, {
      source_id: "doc #1?%", view_url: "/api/v1/migration/source-history/attachments/doc%20%231%3F%25",
      file_name: "Warranty.pdf", file_type: "application/pdf",
    });
    get.mockResolvedValue({ data: body } as never);
    vi.mocked(URL.createObjectURL).mockReturnValue("blob:doc");
    const history = {
      source_customer_id: "owner", source_manifest_sha256: "pin", counts: {}, held_job_count: 1, held_estimate_count: 2,
      appointments: [], estimates: [], invoices: [], locations: [{ source_id: null, address: "Unknown Road" }],
      jobs: [
        { source_id: "first", number: "J-1", source_customer_id: "owner", service_date: "2026-03-01",
          tags: ["Permit"], assigned_employee_names: ["José Tran"],
          attachments: Array.from({ length: 9 }, (_, index) => ({
            source_id: "held-" + index, file_name: "yard-" + index + ".jpg", status: "HELD", body_available: false,
          })) },
        { source_id: "second", number: "J-2", source_customer_id: "owner", service_date: "2025-02-01",
          source_location_id: null, source_location: { address: "Oak Street" }, attachments: [recovered] },
        { source_id: "other", source_customer_id: "foreign", attachments: [{ ...recovered, file_name: "private.pdf" }] },
      ],
    } as unknown as HcpCustomerSourceHistory;
    render(<HcpHistoryDetails history={history} compact />);
    expect(screen.getByText(/2 historical estimates are withheld/)).toBeVisible();
    expect(screen.getByText(/One job is withheld/)).toBeVisible();
    fireEvent.change(screen.getByLabelText("Filter historical jobs"), { target: { value: "jose permit" } });
    expect(screen.getByText("Job tags · Permit")).toBeVisible();
    fireEvent.change(screen.getByLabelText("Filter historical jobs"), { target: { value: "J-1" } });
    fireEvent.click(screen.getByText("Browse files across jobs"));
    const gallery = within(screen.getByRole("region", { name: "Files across historical jobs" }));
    expect(gallery.getByText("1–8 of 10 historical files")).toBeVisible();
    fireEvent.click(gallery.getByText("More historical files"));
    expect(await gallery.findByText("Download Warranty.pdf")).toBeVisible();
    expect(gallery.queryByText(/private.pdf|Unknown Road/)).toBeNull();
    const category = gallery.getByLabelText("Historical file filter");
    fireEvent.change(category, { target: { value: "photos" } });
    expect(gallery.getByText("1–8 of 9 historical files")).toBeVisible();
    fireEvent.change(category, { target: { value: "available" } });
    expect(gallery.getByText("1–1 of 1 historical files")).toBeVisible();
    const search = gallery.getByLabelText("Search historical files");
    fireEvent.change(search, { target: { value: "Oak Street, 2025-02 Warranty J-2" } });
    expect(await gallery.findByText("Download Warranty.pdf")).toBeVisible();
    fireEvent.change(category, { target: { value: "missing" } });
    expect(gallery.getByText("No matching historical files")).toBeVisible();
    fireEvent.change(category, { target: { value: "documents" } });
    fireEvent.click(gallery.getByText("View job J-2"));
    expect(screen.queryByLabelText("Files across historical jobs")).toBeNull();
    expect(screen.getByText("Job J-2").closest("article")).toHaveFocus();
    expect(await screen.findByText("Download Warranty.pdf")).toBeVisible();
    expect(get.mock.calls.every(([url]) => url === recovered.view_url)).toBe(true);
  });

  it("distinguishes a missing channel from a repeated number while keeping the job visible", () => {
    const view = (contact: object) => <HcpHistoryDetails history={{
      source_customer_id: "owner", source_manifest_sha256: "pin", counts: {},
      historical_contact: { display_name: "Test", ...contact },
      jobs: [{ source_id: "job", source_customer_id: "owner", number: "J-17", attachments: [] }],
      appointments: [], estimates: [], invoices: [],
    } as unknown as HcpCustomerSourceHistory} compact />;
    const result = render(view({}));
    expect(screen.getByText(/No phone or email appears/)).toBeVisible();
    result.rerender(view({ mobile_number: "(000) 000-0000" }));
    expect(screen.queryByText(/No phone or email appears/)).toBeNull();
    expect(screen.getByText(/Confirm the repeated-digit/)).toBeVisible();
    expect(screen.getByText("(000) 000-0000")).toBeVisible();
    result.rerender(view({ work_number: "7275550199" }));
    expect(screen.queryByText(/No phone or email appears|Confirm the repeated-digit/)).toBeNull();
    expect(screen.getByText("Job J-17")).toBeVisible();
  });

  it("separates withheld files from identifiable job photos and documents", () => {
    const history = {
      source_customer_id: "owner", source_manifest_sha256: "pin", counts: {},
      appointments: [], estimates: [], invoices: [],
      jobs: [{ source_id: "job", source_customer_id: "owner", attachments: [
        { source_id: null, conflict_reason: "attachment_relationship_held", body_available: false },
        { source_id: "photo", file_name: "porch.HEIF", file_type: "application/octet-stream; charset=binary" },
        { source_id: "document", file_name: "plan.pdf" },
      ] }],
    } as unknown as HcpCustomerSourceHistory;
    render(<HcpHistoryDetails history={history} compact />);
    fireEvent.click(screen.getByText("Browse files across jobs"));
    const gallery = within(screen.getByRole("region", { name: "Files across historical jobs" }));
    const category = gallery.getByLabelText("Historical file filter");
    fireEvent.change(category, { target: { value: "missing" } });
    expect(gallery.getByText(/File details withheld/)).toBeVisible();
    fireEvent.change(category, { target: { value: "documents" } });
    expect(gallery.getByText(/plan.pdf/)).toBeVisible();
    expect(gallery.getByText("1–1 of 1 historical files")).toBeVisible();
    fireEvent.change(category, { target: { value: "photos" } });
    expect(gallery.getByText(/porch.HEIF/)).toBeVisible();
    expect(gallery.getByText("1–1 of 1 historical files")).toBeVisible();
    expect(get).not.toHaveBeenCalled();
  });

  it("takes a file from a later gallery page to the top of its job even with identical names", () => {
    const history = {
      source_customer_id: "owner", source_manifest_sha256: "pin", counts: {},
      appointments: [], estimates: [], invoices: [],
      jobs: [{ source_id: "job", number: "J-1", source_customer_id: "owner",
        attachments: Array.from({ length: 10 }, (_, i) => ({
          source_id: "photo-" + i, file_name: "photo.jpg", status: "UNRESOLVED", body_available: false,
        })) }],
    } as unknown as HcpCustomerSourceHistory;
    render(<HcpHistoryDetails history={history} compact />);
    fireEvent.click(screen.getByText("Browse files across jobs"));
    fireEvent.click(screen.getByText("More historical files"));
    fireEvent.click(screen.getAllByText("View job J-1")[1]);
    expect(screen.getByText("Selected file · photo-9")).toBeVisible();
    expect(screen.getByText("1–8 of 10 files")).toBeVisible();
    fireEvent.click(screen.getByText("More job files"));
    expect(screen.queryByText("Selected file · photo-9")).toBeNull();
    expect(screen.getByText("9–10 of 10 files")).toBeVisible();
    expect(get).not.toHaveBeenCalled();
  });

  it("keeps the historical file browser on the selected property when opening a job", () => {
    const history = {
      source_customer_id: "owner", source_manifest_sha256: "pin", counts: {}, held_location_count: 2,
      appointments: [], estimates: [], invoices: [],
      locations: ["a", "b"].map(source_id => ({ source_id, address: "Oak Street" })),
      jobs: ["a", "b", null].map((source_location_id, index) => ({
        source_id: "job-" + index, source_customer_id: "owner", number: "J-" + index, source_location_id,
        attachments: [{ source_id: "file-" + index, file_name: "file-" + index + ".jpg", status: "HELD", body_available: false }],
      })),
    } as unknown as HcpCustomerSourceHistory;
    render(<HcpHistoryDetails history={history} compact />);
    expect(screen.getByText(/2 imported locations are withheld/)).toBeVisible();
    fireEvent.click(screen.getByText("Browse files across jobs"));
    const site = screen.getByLabelText("Historical service location");
    fireEvent.change(site, { target: { value: "missing" } });
    expect(screen.getByText("View job J-2")).toBeVisible();
    const gallery = () => within(screen.getByRole("region", { name: "Files across historical jobs" }));
    expect(gallery().getByText("No location ID in source")).toBeVisible();
    expect(screen.queryByText("View job J-0")).toBeNull();
    fireEvent.change(site, { target: { value: "id:b" } });
    fireEvent.change(screen.getByLabelText("Filter historical jobs"), { target: { value: "unrelated" } });
    expect(screen.getByText("1–1 of 1 historical files")).toBeVisible();
    expect(screen.queryByText("View job J-2")).toBeNull();
    expect(gallery().getByText("HCP location ID · b")).toBeVisible();
    fireEvent.click(screen.getByText("View job J-1"));
    expect(site).toHaveValue("id:b");
    expect(screen.getByText("Job J-1").closest("article")).toHaveFocus();
    expect(screen.queryByText("Job J-0")).toBeNull();
  });

  it("filters identical historical addresses by source location ID and keeps jobs without IDs available", () => {
    const history = {
      source_customer_id: "owner", source_manifest_sha256: "pin", counts: {},
      appointments: [], estimates: [], invoices: [],
      locations: ["a", "b"].map(source_id => ({ source_id, address: "Oak Street" })),
      jobs: ["a", "b", null].map((source_location_id, index) => ({
        source_id: "job-" + index, source_customer_id: "owner", number: "J-" + index, source_location_id,
      })),
    } as unknown as HcpCustomerSourceHistory;
    render(<HcpHistoryDetails history={history} compact />);
    const site = screen.getByLabelText("Historical service location");
    fireEvent.change(site, { target: { value: "id:b" } });
    expect(screen.getByText("Job J-1")).toBeVisible();
    expect(screen.queryByText("Job J-0")).toBeNull();
    fireEvent.change(site, { target: { value: "missing" } });
    expect(screen.getByText("Job J-2")).toBeVisible();
    expect(screen.queryByText("Job J-1")).toBeNull();
    fireEvent.click(screen.getByText("Clear job filter"));
    expect(screen.getByText("Job J-0")).toBeVisible();
  });
});
