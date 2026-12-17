import { createHash } from "node:crypto";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "../../api/client";
import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";
import { RecoveredAttachment } from "./HcpHistoryDetails";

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
});
