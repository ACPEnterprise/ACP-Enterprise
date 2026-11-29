from __future__ import annotations

import csv
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "pricebook_foundation_reconcile",
    ROOT / "scripts" / "pricebook_foundation_reconcile.py",
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PricingFoundationReconciliationTest(unittest.TestCase):
    def test_reconciliation_links_evidence_without_selecting_authority(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet = root / "build.json"
            services = root / "services.csv"
            corroboration = root / "services-copy.csv"
            materials = root / "materials.csv"
            packet.write_text(
                json.dumps(
                    {
                        "service_candidates": [
                            {
                                "service_code": "SVC-1",
                                "name": "Diagnostic",
                                "customer_description": "Diagnostic",
                                "price_candidates": {"standard": "125.00"},
                                "price_derivation": "OWNER_OVERRIDE",
                            },
                            {
                                "service_code": "SVC-2",
                                "name": "Unmatched service",
                                "customer_description": "Unmatched service",
                                "price_candidates": {"standard": "250.00"},
                                "price_derivation": "FORMULA",
                            },
                        ],
                        "vendor_material_import": {
                            "unique_candidate_identity_count": 1,
                            "candidates": [
                                {
                                    "vendor_sku": "PART-1",
                                    "description": "Supply line",
                                    "cost_evidence": "4.125",
                                    "customer_price": None,
                                },
                                {
                                    "vendor_sku": "PART-1",
                                    "description": "Supply line",
                                    "cost_evidence": "4.125",
                                    "customer_price": None,
                                },
                            ],
                        },
                        "source_registrations": [
                            {
                                "source_key": "flat_rate_price_book",
                                "observed_identity": "owner.xlsx",
                                "sha256": "a" * 64,
                                "bytes": 1,
                                "authority_classification": "OWNER_PRICING_SOURCE",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            service_rows = [
                {
                    "uuid": "service-1",
                    "category": "Service",
                    "name": "Different provider name",
                    "description": "Different provider description",
                    "price": "$130.00",
                    "cost": "$10.00",
                    "taxable": "false",
                    "unit_of_measure": "",
                    "task_code": "SVC-1",
                }
            ]
            self._write_csv(services, service_rows)
            self._write_csv(corroboration, service_rows)
            self._write_csv(
                materials,
                [
                    {
                        "uuid": "material-1",
                        "name": "Supply line",
                        "description": "Supply line",
                        "part_number": "PART-1",
                        "price": "$20.00",
                        "cost": "$4.13",
                    },
                    {
                        "uuid": "material-2",
                        "name": "New material",
                        "description": "New material",
                        "part_number": "PART-2",
                        "price": "$30.00",
                        "cost": "$5.00",
                    },
                ],
            )

            result = MODULE.reconcile(
                build_packet_path=packet,
                hcp_services_path=services,
                hcp_services_corroboration_path=corroboration,
                hcp_materials_path=materials,
                observed_at="2026-11-29T00:00:00-05:00",
            )

        self.assertEqual(result["service_reconciliation"]["exact_review_links"], 1)
        self.assertEqual(
            result["service_reconciliation"][
                "selling_price_different_on_exact_links"
            ],
            1,
        )
        self.assertEqual(
            result["material_reconciliation"][
                "exact_part_and_description_review_links"
            ],
            2,
        )
        self.assertEqual(
            result["material_reconciliation"]["unique_hcp_materials_linked"], 1
        )
        self.assertEqual(
            result["material_reconciliation"]["cost_equal_to_cent"], 2
        )
        self.assertEqual(
            result["material_reconciliation"][
                "hcp_materials_without_exact_build_1_link"
            ],
            1,
        )
        self.assertTrue(
            result["source_custody"]["hcp_services_corroboration"][
                "commercial_projection_equal"
            ]
        )
        self.assertFalse(result["boundaries"]["hcp_prices_authoritative"])
        self.assertEqual(result["boundaries"]["prices_selected_or_activated"], 0)

    @staticmethod
    def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
        with path.open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    unittest.main()
