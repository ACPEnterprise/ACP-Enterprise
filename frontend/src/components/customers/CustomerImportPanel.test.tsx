import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { activeCompanyId } from "../../api/client";
import { admitCustomerImport, getImportReview, stageCustomerImport } from "../../api/customerImports";
import { useCustomerCleanMajorityAdmission, useCustomerPopulationRefresh } from "../../hooks/useCustomers";
import { CustomerImportPanel } from "./CustomerImportPanel";

vi.mock("../../api/client", () => ({ activeCompanyId: vi.fn() }));
const company = { id: "company-1", default_branch_id: "branch-1", branches: [] };
vi.mock("../../auth", () => ({
  useAuth: () => ({
    activeCompany: company,
  }),
}));
vi.mock("../../api/customerImports", () => ({
  admitCustomerImport: vi.fn(),
  getImportReview: vi.fn(),
  stageCustomerImport: vi.fn(),
}));
vi.mock("../../api/errors", () => ({
  getOperatorApiError: (_error: unknown, fallback: string) => ({
    title: fallback,
    message: "The operation could not be completed.",
  }),
}));
vi.mock("../../hooks/useCustomers", () => ({
  useCustomerCleanMajorityAdmission: vi.fn(),
  useCustomerPopulationRefresh: vi.fn(),
}));

const staged = (batchId: string) => ({
  batch_id: batchId,
  status: "staged" as const,
  source_rows: 1,
  ready: 1,
  duplicates: 0,
  held: 0,
  rejected: 0,
  reused: false,
  source_sha256: "a".repeat(64),
  mapping_sha256: "b".repeat(64),
  file_format: "csv" as const,
});

function renderPanel() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <CustomerImportPanel />
    </QueryClientProvider>,
  );
}

describe("CustomerImportPanel", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    company.default_branch_id = "branch-1";
    vi.mocked(activeCompanyId).mockReturnValue("company-1");
    vi.mocked(useCustomerPopulationRefresh).mockReturnValue({
      mutate: vi.fn(), isPending: false, isError: false, error: null, data: undefined,
    } as never);
    vi.mocked(useCustomerCleanMajorityAdmission).mockReturnValue({
      mutate: vi.fn(), isPending: false, isError: false, error: null, data: undefined,
    } as never);

  });

  it("lets the server infer Excel headers and resumes a paused batch to completion", async () => {
    vi.mocked(stageCustomerImport).mockResolvedValue({ ...staged("batch"), status: "paused", reused: true });
    vi.mocked(admitCustomerImport).mockResolvedValue({
      batch_id: "batch", status: "completed", created: 1, matched: 0,
      held: 0, replayed: 0, rejected: 0, processed: 1,
    });
    renderPanel();
    fireEvent.change(screen.getByLabelText("Choose file"), {
      target: { files: [new File(["test"], "customers.xlsx")] },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Continue import" }));
    expect(stageCustomerImport).toHaveBeenCalledWith(expect.any(File), expect.any(String),
      expect.objectContaining({ mapping: {}, branchId: "branch-1" }));
    expect(await screen.findByText("Import complete")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Continue import" })).toBeNull();
    expect(admitCustomerImport).toHaveBeenCalledWith("batch", "company-1", "branch-1");
  });

  it("pages through held rows and recovers a failed read without losing admission", async () => {
    vi.mocked(stageCustomerImport).mockResolvedValue({ ...staged("batch"), held: 21, source_rows: 22 });
    const row = { row_number: 2, source_record_id: "first", disposition: "held" as const,
      reason_code: "incomplete_service_address", processed: true };
    vi.mocked(getImportReview)
      .mockResolvedValueOnce({ batch_id: "batch", has_more: true, rows: [row] })
      .mockRejectedValueOnce(new Error("private canary"))
      .mockResolvedValueOnce({ batch_id: "batch", has_more: false, rows: [
        { ...row, row_number: 23, source_record_id: "last", reason_code: "private canary" },
      ] });
    renderPanel();
    fireEvent.change(screen.getByLabelText("Choose file"), {
      target: { files: [new File(["ID,Name\n1,Name"], "customers.csv")] },
    });
    fireEvent.click(await screen.findByText("Show review rows"));
    expect(await screen.findByText("Incomplete service address")).toBeVisible();
    fireEvent.click(screen.getByText("More review rows"));
    fireEvent.click(await screen.findByText("Retry review"));
    expect(await screen.findByText("last")).toBeVisible();
    expect(screen.queryByText("first")).toBeNull();
    expect(screen.queryByText(/private canary/)).toBeNull();
    expect(screen.getByRole("button", { name: "Admit ready customers" })).toBeEnabled();
    expect(getImportReview).toHaveBeenLastCalledWith("batch", 2, expect.any(AbortSignal));
  });

  it("never offers another admission for a completed file", async () => {
    vi.mocked(stageCustomerImport).mockResolvedValue({ ...staged("batch"), status: "completed", reused: true });
    renderPanel();
    fireEvent.change(screen.getByLabelText("Choose file"), {
      target: { files: [new File(["ID,Name\n1,Name"], "customers.csv")] },
    });
    expect(await screen.findByText("Import complete")).toBeVisible();
    expect(screen.queryByText("Admit ready customers")).toBeNull();
  });

  it("clears the file and cancels validation when the branch changes", async () => {
    vi.mocked(stageCustomerImport).mockImplementation(() => new Promise(() => {}));
    const client = new QueryClient();
    const panel = () => <QueryClientProvider client={client}><CustomerImportPanel /></QueryClientProvider>;
    const view = render(panel());
    fireEvent.change(screen.getByLabelText("Choose file"), {
      target: { files: [new File(["ID,Name\n1,Name"], "one.csv")] },
    });
    await screen.findByText("one.csv");
    const signal = vi.mocked(stageCustomerImport).mock.calls[0]?.[2].signal;
    company.default_branch_id = "branch-2";
    view.rerender(panel());
    expect(signal?.aborted).toBe(true);
    expect(screen.queryByText("one.csv")).toBeNull();
    expect(screen.queryByText("Admit ready customers")).toBeNull();
  });

  it("does not let an older validation response replace a newer file", async () => {
    let resolveFirst: ((value: ReturnType<typeof staged>) => void) | undefined;
    vi.mocked(stageCustomerImport)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockResolvedValueOnce(staged("batch-new"));

    renderPanel();
    const input = screen.getByLabelText("Choose file") as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(["ID,Name\ncus-old,Old"], "old.csv", { type: "text/csv" })] },
    });
    await screen.findByText("old.csv");

    fireEvent.change(input, {
      target: { files: [new File(["ID,Name\ncus-new,New"], "new.csv", { type: "text/csv" })] },
    });
    resolveFirst?.(staged("batch-old"));

    await waitFor(() => expect(screen.getByText("new.csv")).toBeInTheDocument());
    expect(screen.queryByText("old.csv")).not.toBeInTheDocument();
    expect(stageCustomerImport).toHaveBeenCalledTimes(2);
  });
});
