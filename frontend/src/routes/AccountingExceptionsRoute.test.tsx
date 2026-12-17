import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as hooks from "../hooks/useAccountingOperations";
import { AccountingExceptionsRoute } from "./AccountingExceptionsRoute";

let permissions = new Set<string>();
vi.mock("../auth", () => ({ useHasPermission: (code: string) => permissions.has(code) }));
vi.mock("../hooks/useAccountingOperations");

const query = (data: unknown) => ({ data, isPending: false, isError: false });
const population = {
  id: "population-1",
  source_system: "quickbooks_online",
  population_key: "all-county-ledger",
  version: 4,
  as_of: "2026-12-01T00:00:00Z",
  record_count: 20748,
  manifest_digest: "a".repeat(64),
  evidence_digest: "b".repeat(64),
  status: "sealed",
  created_at: "2026-12-01T00:00:00Z",
};
const exception = {
  id: "exception-1",
  population_id: "population-1",
  exception_identity: "payment-73",
  family: "payment",
  classification: "unlinked_payment",
  severity: "warning",
  status: "open",
  operation_restriction: "source_identity",
  source_identity: "qbo-payment-73",
  native_identity: null,
  amount: "125.00",
  currency: "USD",
  description: "The source payment has no verified invoice relationship.",
  evidence_digest: "c".repeat(64),
  recommendation: null,
  recommendation_digest: null,
  resolution: null,
  resolution_digest: null,
  version: 1,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

describe("AccountingExceptionsRoute", () => {
  const recommend = vi.fn().mockResolvedValue({});
  const resolve = vi.fn().mockResolvedValue({});
  beforeEach(() => {
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_RECONCILE"]);
    vi.clearAllMocks();
    vi.mocked(hooks.useAccountingSourcePopulations).mockReturnValue(query([population]) as never);
    vi.mocked(hooks.useAccountingOperationalExceptions).mockReturnValue(query([exception]) as never);
    vi.mocked(hooks.useAccountingIntelligenceEvidence).mockReturnValue(query({ contract: "twelvehats.accounting-intelligence-evidence.v1", company_id: "company-1", populations: [population], exceptions: [exception], open_exception_count: 1, blocking_exception_count: 0, restrictions_are_bounded: true, limitations: ["recommendations are not accounting adjustments"] }) as never);
    vi.mocked(hooks.useAccountingExceptionMutations).mockReturnValue({ recommend: { mutateAsync: recommend, isPending: false }, resolve: { mutateAsync: resolve, isPending: false } } as never);
  });

  it("discloses exact population evidence and records a non-posting recommendation", async () => {
    const user = userEvent.setup();
    render(<AccountingExceptionsRoute />);
    expect(screen.getByText("20,748")).toBeInTheDocument();
    expect(screen.getByText("payment-73")).toBeInTheDocument();
    expect(screen.getByText(/recommendations are not accounting adjustments/i)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Source-backed rationale"), "Hold pending source relationship evidence.");
    await user.click(screen.getByRole("button", { name: "Record recommendation" }));
    expect(recommend).toHaveBeenCalledWith(expect.objectContaining({ id: "exception-1", expectedVersion: 1, recommendation: "Hold pending source relationship evidence." }));
    expect(resolve).not.toHaveBeenCalled();
  });

  it("retains an active investigation outside the recent register and binds its original version", () => {
    const current = { ...population, id: "population-2", version: 5 };
    vi.mocked(hooks.useAccountingOperationalExceptions).mockReturnValue(query([]) as never);
    vi.mocked(hooks.useAccountingSourcePopulations).mockReturnValue(query([current]) as never);
    vi.mocked(hooks.useAccountingIntelligenceEvidence).mockReturnValue(query({
      populations: [current],
      historical_populations: [{ ...population, status: "superseded" }],
      exceptions: [exception],
      open_exception_count: 1,
      blocking_exception_count: 0,
      limitations: [],
    }) as never);
    render(<AccountingExceptionsRoute />);
    expect(screen.getByText(/v4 \(superseded\)/)).toBeVisible();
    expect(screen.getByText(/Source record · qbo-payment-73/)).toBeVisible();
    expect(screen.getByText(/Investigation owner · Intelligence/)).toBeVisible();
    expect(screen.queryByText(/No governed source exceptions/)).not.toBeInTheDocument();
  });

  it("withholds terminal actions without finance approval", () => {
    render(<AccountingExceptionsRoute />);
    expect(screen.queryByRole("button", { name: "Approve resolution" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject recommendation" })).not.toBeInTheDocument();
  });

  it("fails closed without accounting read authority", () => {
    permissions.clear();
    render(<AccountingExceptionsRoute />);
    expect(screen.getByText(/not authorized to inspect accounting evidence/i)).toBeInTheDocument();
  });

  it("separates recommendation authority from terminal finance disposition", async () => {
    const user = userEvent.setup();
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_FINANCE_APPROVE"]);
    render(<AccountingExceptionsRoute />);

    expect(screen.queryByRole("button", { name: "Record recommendation" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Source-backed rationale"), "Hold the affected source identity only.");
    await user.click(screen.getByRole("button", { name: "Approve resolution" }));

    expect(resolve).toHaveBeenCalledWith(expect.objectContaining({
      id: "exception-1",
      expectedVersion: 1,
      disposition: "resolved",
      resolution: "Hold the affected source identity only.",
    }));
    expect(recommend).not.toHaveBeenCalled();
  });

  it("fails closed on stale-version rejection and does not imply resolution", async () => {
    const user = userEvent.setup();
    permissions = new Set(["COMPANY_ACCOUNTING_READ", "COMPANY_ACCOUNTING_FINANCE_APPROVE"]);
    resolve.mockRejectedValueOnce(new Error("stale version"));
    render(<AccountingExceptionsRoute />);

    await user.type(screen.getByLabelText("Source-backed rationale"), "Reviewed against exact source evidence.");
    await user.click(screen.getByRole("button", { name: "Approve resolution" }));

    expect(await screen.findByText(/changed or the action was rejected/i)).toBeVisible();
    expect(screen.getByLabelText("Source-backed rationale")).toHaveValue("Reviewed against exact source evidence.");
    expect(screen.queryByText(/Approved disposition/i)).not.toBeInTheDocument();
  });

  it("does not render unapproved protected source payload fields", () => {
    vi.mocked(hooks.useAccountingIntelligenceEvidence).mockReturnValue(query({
      contract: "twelvehats.accounting-intelligence-evidence.v1",
      company_id: "company-1",
      populations: [population],
      exceptions: [{ ...exception, protected_source_payload: "raw-source-must-not-render" }],
      open_exception_count: 1,
      blocking_exception_count: 0,
      restrictions_are_bounded: true,
      limitations: ["recommendations are not accounting adjustments"],
    }) as never);
    vi.mocked(hooks.useAccountingOperationalExceptions).mockReturnValue(query([
      { ...exception, protected_source_payload: "raw-source-must-not-render" },
    ]) as never);

    render(<AccountingExceptionsRoute />);
    expect(screen.queryByText(/raw-source-must-not-render/i)).not.toBeInTheDocument();
  });
});
