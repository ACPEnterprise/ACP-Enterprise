import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { QboMigrationRoute } from "./QboMigrationRoute";

let allowed = true;
let packageReceipt = "f".repeat(64);
let admissionPlanSha = "b".repeat(64);
let familyPlanDigest = "6".repeat(64);
const mutateAsync = vi.fn();
const decideAsync = vi.fn();
vi.mock("../auth", () => ({ useHasPermission: () => allowed }));
vi.mock("../hooks/useQboNativeApplication", () => ({
  useQboApplicationLedger: () => ({ isPending: false, isError: false, data: {
    source_evidence: { available: true, acquired_at: "2026-08-31T21:00:00Z", total_source_records: 3, source_families: [{ source_family: "invoice", total_source: 3 }], native_admission_ready: true, source_manifest_sha256: "a".repeat(64), bounded_snapshot_sha256: "1".repeat(64), admission_plan_sha256: admissionPlanSha, admission_plan_digest: "c".repeat(64), family_plan_digest: familyPlanDigest, accountant_register_sha256: "d".repeat(64), accountant_register_digest: "e".repeat(64), reconciliation_register_sha256: "7".repeat(64), archive_controls_sha256: "8".repeat(64), population_authority_version: "all-county-qbo-population/v1", population_authority_digest: "9".repeat(64), population_authority_sha256: "0".repeat(64), package_receipt_sha256: packageReceipt },
    families: [{ source_family: "invoice", total_source: 3, applied: 1, bound: 1, quarantined: 1, provider_unavailable: 0, unsupported: 0, rejected: 0, unexplained: 0, safe_majority_applied_percentage: 66.67 }],
    last_execution: { total_dispositions: 3, last_applied_at: "2026-09-29T10:00:00Z" }, qbo_write_performed: false, accounting_posting_performed: false,
  }}),
  useQboReviewQueue: () => ({ isPending: false, isError: false, data: [{ id: "review-1", source_family: "invoice", provider_record_id: "850", provider_version: "2", reference_number: "INV-850", source_date: "2026-05-01", source_amount: "850.00", source_entity_names: ["Example Customer"], candidate_native_ids: [], conflicting_fields: ["source_version"], exact_conflict: "The same source version has contradictory content.", affected_dependents: ["payment-1"], allowed_actions: [{ action: "HOLD_FOR_ACCOUNTANT", required_authority: "ACCOUNTANT" }], current_decision: null, unlocks: 1, state: "OPEN" }] }),
  useApplyQboSafeMajority: () => ({ mutateAsync, isPending: false, isSuccess: false, isError: false }),
  useDecideQboReview: () => ({ mutateAsync: decideAsync, isPending: false, isError: false }),
}));

describe("QboMigrationRoute", () => {
  beforeEach(() => { allowed = true; packageReceipt = "f".repeat(64); admissionPlanSha = "b".repeat(64); familyPlanDigest = "6".repeat(64); mutateAsync.mockReset(); decideAsync.mockReset(); });

  it("shows truthful counts and requires explicit confirmation before application", () => {
    render(<QboMigrationRoute />);
    expect(screen.getByRole("heading", { name: /QuickBooks migration and reconciliation/i })).toBeVisible();
    expect(screen.getAllByText("66.67%")).toHaveLength(2);
    expect(screen.getByText(/contradictory content/i)).toBeVisible();
    const button = screen.getByRole("button", { name: /Apply safe majority/i });
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(button);
    expect(mutateAsync).toHaveBeenCalledWith({
      source_manifest_sha256: "a".repeat(64),
      bounded_snapshot_sha256: "1".repeat(64),
      admission_plan_sha256: "b".repeat(64),
      admission_plan_digest: "c".repeat(64),
      family_plan_digest: "6".repeat(64),
      accountant_register_sha256: "d".repeat(64),
      accountant_register_digest: "e".repeat(64),
      reconciliation_register_sha256: "7".repeat(64),
      archive_controls_sha256: "8".repeat(64),
      population_authority_version: "all-county-qbo-population/v1",
      population_authority_digest: "9".repeat(64),
      population_authority_sha256: "0".repeat(64),
      package_receipt_sha256: "f".repeat(64),
    });
    expect(screen.getByText(/Required authority:/i)).toHaveTextContent("accountant");
    fireEvent.change(screen.getByLabelText("Decision reason"), {
      target: { value: "Await accountant confirmation" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Record decision" }));
    expect(decideAsync).toHaveBeenCalledWith({
      reviewItemId: "review-1",
      input: {
        action: "HOLD_FOR_ACCOUNTANT",
        reason: "Await accountant confirmation",
        target_native_id: undefined,
        evidence_reference: undefined,
        supersedes_decision_id: undefined,
      },
    });
  });

  it("fails closed without reconciliation authority", () => {
    allowed = false;
    render(<QboMigrationRoute />);
    expect(screen.getByText(/reconciliation permission is required/i)).toBeVisible();
  });

  it("requires a fresh confirmation when the protected package changes", () => {
    const view = render(<QboMigrationRoute />);
    let confirmation = screen.getByRole("checkbox");
    fireEvent.click(confirmation);
    expect(confirmation).toBeChecked();

    packageReceipt = "9".repeat(64);
    view.rerender(<QboMigrationRoute />);

    confirmation = screen.getByRole("checkbox");
    expect(confirmation).not.toBeChecked();
    expect(screen.getByRole("button", { name: /Apply safe majority/i })).toBeDisabled();

    packageReceipt = "f".repeat(64);
    view.rerender(<QboMigrationRoute />);

    confirmation = screen.getByRole("checkbox");
    expect(confirmation).not.toBeChecked();
    expect(screen.getByRole("button", { name: /Apply safe majority/i })).toBeDisabled();
  });

  it("requires a fresh confirmation when a linked package artifact changes", () => {
    const view = render(<QboMigrationRoute />);
    let confirmation = screen.getByRole("checkbox");
    fireEvent.click(confirmation);
    expect(confirmation).toBeChecked();

    admissionPlanSha = "8".repeat(64);
    view.rerender(<QboMigrationRoute />);

    confirmation = screen.getByRole("checkbox");
    expect(confirmation).not.toBeChecked();
  });

  it("requires a fresh confirmation when family authority changes", () => {
    const view = render(<QboMigrationRoute />);
    let confirmation = screen.getByRole("checkbox");
    fireEvent.click(confirmation);
    expect(confirmation).toBeChecked();

    familyPlanDigest = "5".repeat(64);
    view.rerender(<QboMigrationRoute />);

    confirmation = screen.getByRole("checkbox");
    expect(confirmation).not.toBeChecked();
  });
});
