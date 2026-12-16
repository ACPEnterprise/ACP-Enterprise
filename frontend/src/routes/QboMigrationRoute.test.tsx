import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { QboMigrationRoute } from "./QboMigrationRoute";

let allowed = true;
const mutateAsync = vi.fn();
const decideAsync = vi.fn();
const authorityEvidence = {
  admission_plan_sha256: "e".repeat(64), admission_plan_digest: "f".repeat(64),
  family_plan_digest: "1".repeat(64), accountant_register_sha256: "2".repeat(64),
  accountant_register_digest: "3".repeat(64), reconciliation_register_sha256: "4".repeat(64),
  archive_controls_sha256: "5".repeat(64), package_receipt_sha256: "6".repeat(64),
};
const applicationAuthority = (manifest: string) => ({
  source_manifest_sha256: manifest,
  admission_plan_sha256: authorityEvidence.admission_plan_sha256,
  admission_plan_digest: authorityEvidence.admission_plan_digest,
  accountant_register_sha256: authorityEvidence.accountant_register_sha256,
  accountant_register_digest: authorityEvidence.accountant_register_digest,
  package_receipt_sha256: authorityEvidence.package_receipt_sha256,
});
const sourceEvidence = () => ({ available: true, source_run_id: "run-a", source_manifest_sha256: "a".repeat(64), bounded_snapshot_sha256: "b".repeat(64), acquired_at: "2026-08-31T21:00:00Z", total_source_records: 3, source_families: [{ source_family: "invoice", total_source: 3 }], native_admission_ready: true, ...authorityEvidence });
let currentSourceEvidence = sourceEvidence();
vi.mock("../auth", () => ({ useHasPermission: () => allowed }));
vi.mock("../hooks/useQboNativeApplication", () => ({
  useQboApplicationLedger: () => ({ isPending: false, isError: false, data: {
    source_evidence: currentSourceEvidence,
    families: [{ source_family: "invoice", total_source: 3, applied: 1, bound: 1, quarantined: 1, provider_unavailable: 0, unsupported: 0, rejected: 0, unexplained: 0, safe_majority_applied_percentage: 66.67 }],
    last_execution: { total_dispositions: 3, last_applied_at: "2026-09-29T10:00:00Z" }, qbo_write_performed: false, accounting_posting_performed: false,
  }}),
  useQboReviewQueue: () => ({ isPending: false, isError: false, data: [{ id: "review-1", source_family: "invoice", provider_record_id: "850", provider_version: "2", reference_number: "INV-850", source_date: "2026-05-01", source_amount: "850.00", source_entity_names: ["Example Customer"], candidate_native_ids: [], conflicting_fields: ["source_version"], exact_conflict: "The same source version has contradictory content.", affected_dependents: ["payment-1"], allowed_actions: [{ action: "HOLD_FOR_ACCOUNTANT", required_authority: "ACCOUNTANT" }], current_decision: null, unlocks: 1, state: "OPEN" }] }),
  useApplyQboSafeMajority: () => ({ mutateAsync, isPending: false, isSuccess: false, isError: false }),
  useDecideQboReview: () => ({ mutateAsync: decideAsync, isPending: false, isError: false }),
}));

describe("QboMigrationRoute", () => {
  beforeEach(() => { allowed = true; currentSourceEvidence = sourceEvidence(); mutateAsync.mockReset(); decideAsync.mockReset(); });

  it("shows truthful counts and requires explicit confirmation before application", () => {
    render(<QboMigrationRoute />);
    expect(screen.getByRole("heading", { name: /QuickBooks migration and reconciliation/i })).toBeVisible();
    expect(screen.getAllByText("66.67%")).toHaveLength(2);
    expect(screen.getByText(/contradictory content/i)).toBeVisible();
    const button = screen.getByRole("button", { name: /Apply safe majority/i });
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(button);
    expect(mutateAsync).toHaveBeenCalledWith(applicationAuthority("a".repeat(64)));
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

  it("requires renewed confirmation when the exact source authority changes", () => {
    const view = render(<QboMigrationRoute />);
    const checkbox = screen.getByRole("checkbox");
    const button = screen.getByRole("button", { name: /Apply safe majority/i });
    fireEvent.click(checkbox);
    expect(checkbox).toBeChecked();
    expect(button).toBeEnabled();

    currentSourceEvidence = {
      ...sourceEvidence(),
      source_run_id: "run-b",
      source_manifest_sha256: "c".repeat(64),
      bounded_snapshot_sha256: "d".repeat(64),
      total_source_records: 2,
      source_families: [{ source_family: "invoice", total_source: 2 }],
    };
    view.rerender(<QboMigrationRoute />);

    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(screen.getByRole("button", { name: /Apply safe majority/i })).toBeDisabled();
    expect(mutateAsync).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: /Apply safe majority/i }));
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    expect(mutateAsync).toHaveBeenCalledWith(applicationAuthority("c".repeat(64)));

    currentSourceEvidence = sourceEvidence();
    view.rerender(<QboMigrationRoute />);
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(screen.getByRole("button", { name: /Apply safe majority/i })).toBeDisabled();
  });
});
