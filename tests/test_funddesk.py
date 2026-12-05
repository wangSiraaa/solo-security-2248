from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import funddesk.chain as chain
from funddesk.objections import load_objections, open_objection, resolve_objection
from funddesk.receipts import compute_run_fingerprint, make_sealed_receipt, register_citation, register_receipt
from funddesk.roles import Actor, PermissionError, parse_actor
from funddesk.vouchers import FundDeskError, grant_voucher, load_vouchers, remaining_voucher_units, set_freeze
from funddesk.writeoffs import (
    correct_attribution,
    merge_shares,
    pre_record_share,
    project_summary,
    writeoff_from_receipt,
)
from funddesk.query import query_books

ROOT = Path(__file__).resolve().parents[1]

GRANTOR = Actor("grantor", "grant-test")
CUSTODIAN = Actor("custodian", "custody-test")
WRITEOFF = Actor("writeoff", "writeoff-test")
REVIEW = Actor("review", "review-test")

EVIDENCE = {
    "actually_used_entrypoint": "mojiao.reviewed_resolver:resolve",
    "wordlist_id": "school-promised-2026Q4",
    "wordlist_version": "2.1.0",
    "wordlist_sha256": "a" * 64,
    "contract_id": "caller/modern-v2",
    "contract_sha256": "b" * 64,
    "covered_word_ids": ["W-1001", "W-1002", "W-1003"],
    "cost_units": 6,
}


class FundDeskTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        # Redirect every fund-desk state/ledger location into a temp directory.
        self.fund_dir = Path(self.tmp) / "fund-desk"
        chain.FUND_DIR = self.fund_dir
        chain.LEDGER_PATH = self.fund_dir / "fund-ledger.jsonl"
        chain.STATE_DIR = self.fund_dir / "state"
        chain.RECEIPT_DIR = self.fund_dir / "receipts"
        chain.REPORT_DIR = self.fund_dir / "reports"
        import funddesk.vouchers as vouchers
        import funddesk.receipts as receipts
        import funddesk.writeoffs as writeoffs
        import funddesk.objections as objections

        vouchers.PROJECTS_PATH = chain.STATE_DIR / "projects.json"
        vouchers.VOUCHERS_PATH = chain.STATE_DIR / "vouchers.json"
        vouchers.WRITEOFFS_PATH = chain.STATE_DIR / "writeoffs.json"
        receipts.RECEIPTS_INDEX_PATH = chain.RECEIPT_DIR / "receipts-index.json"
        receipts.CITATIONS_PATH = chain.RECEIPT_DIR / "citations.json"
        writeoffs.ALLOTMENTS_PATH = chain.STATE_DIR / "allotments.json"
        writeoffs.CORRECTIONS_PATH = chain.STATE_DIR / "corrections.json"
        writeoffs.WORKSHOPS_PATH = chain.STATE_DIR / "workshop-admissions.json"
        objections.OBJECTIONS_PATH = chain.STATE_DIR / "objections.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _receipt(self, receipt_id: str, school: str, group: str, project: str | None, evidence: dict | None = None) -> dict:
        return make_sealed_receipt(
            receipt_id=receipt_id,
            case_id="CASE-TEST",
            school=school,
            course_group=group,
            project_id=project,
            evidence=evidence or EVIDENCE,
        )


class RoleTests(FundDeskTestBase):
    def test_role_capabilities_are_separated(self) -> None:
        with self.assertRaises(PermissionError):
            grant_voucher(WRITEOFF, project_id="P", course_group="g", school="s", units=1)
        with self.assertRaises(PermissionError):
            set_freeze(GRANTOR, voucher_id="V-1", freeze=True, reason="x")
        self.assertEqual(parse_actor("writeoff:clerk-9").actor_id, "clerk-9")
        with self.assertRaises(ValueError):
            parse_actor("unknown-role:x")

    def test_grant_and_remaining(self) -> None:
        grant_voucher(GRANTOR, project_id="P1", course_group="g1", school="s1", units=5)
        grant_voucher(GRANTOR, project_id="P1", course_group="g1", school="s1", units=3)
        self.assertEqual(sorted(load_vouchers()), ["V-P1-001", "V-P1-002"])
        self.assertEqual(remaining_voucher_units("P1"), 8)


class ReceiptIdempotencyTests(FundDeskTestBase):
    def test_second_paper_same_run_becomes_non_chargeable_citation(self) -> None:
        grant_voucher(GRANTOR, project_id="P1", course_group="g1", school="s1", units=10)
        first = register_receipt(WRITEOFF, receipt_doc=self._receipt("R1", "s1", "g1", "P1"))
        self.assertFalse(first["duplicate_run"])
        second = register_receipt(
            WRITEOFF, receipt_doc=self._receipt("R2", "s2", "g2", "P2"), duplicate_paper_id="paper-2"
        )
        self.assertTrue(second["duplicate_run"])
        self.assertFalse(second["citation"]["chargeable"])
        self.assertEqual(second["citation"]["original_receipt_id"], "R1")
        # Only one original run exists for the fingerprint; re-filing the same
        # paper is idempotent and does not grow the citation list.
        again = register_citation(
            WRITEOFF,
            run_fingerprint=first["receipt"]["run_fingerprint"],
            citing_receipt_id="R2",
            citing_course_group="g2",
            citing_school="s2",
            paper_id="paper-2",
        )
        self.assertTrue(again["duplicate"])

    def test_citation_requires_an_existing_run(self) -> None:
        with self.assertRaises(FundDeskError):
            register_citation(
                WRITEOFF,
                run_fingerprint="f" * 64,
                citing_receipt_id="RX",
                citing_course_group="g",
                citing_school="s",
                paper_id="p",
            )

    def test_fingerprint_identity_matches_real_identity_inputs(self) -> None:
        fp1 = compute_run_fingerprint(EVIDENCE)
        reordered = dict(EVIDENCE)
        reordered["covered_word_ids"] = list(reversed(EVIDENCE["covered_word_ids"]))
        self.assertEqual(fp1, compute_run_fingerprint(reordered))
        changed = dict(EVIDENCE)
        changed["contract_sha256"] = "c" * 64
        self.assertNotEqual(fp1, compute_run_fingerprint(changed))


class WriteoffBoundaryTests(FundDeskTestBase):
    def _setup_run(self) -> str:
        grant_voucher(GRANTOR, project_id="P1", course_group="g1", school="s1", units=10)
        registered = register_receipt(WRITEOFF, receipt_doc=self._receipt("R1", "s1", "g1", "P1"))
        return registered["receipt"]["run_fingerprint"]

    def test_real_debit_needs_exact_coverage_and_consumes_units(self) -> None:
        fp = self._setup_run()
        result = writeoff_from_receipt(
            WRITEOFF, voucher_id="V-P1-001", run_fingerprint=fp, requested_word_ids=["W-1001", "W-1002"], units=4, case_id="P1"
        )
        self.assertEqual(result["voucher"]["remaining_units"], 6)
        # Asking for a word number the test never covered is refused.
        with self.assertRaises(FundDeskError):
            writeoff_from_receipt(
                WRITEOFF, voucher_id="V-P1-001", run_fingerprint=fp, requested_word_ids=["W-9999"], units=1, case_id="P1"
            )
        self.assertEqual(remaining_voucher_units("P1"), 6)

    def test_other_project_citation_alone_cannot_debit(self) -> None:
        fp = self._setup_run()
        grant_voucher(GRANTOR, project_id="P2", course_group="g2", school="s2", units=10)
        register_receipt(WRITEOFF, receipt_doc=self._receipt("R2", "s2", "g2", "P2"), duplicate_paper_id="paper-2")
        with self.assertRaises(FundDeskError):
            writeoff_from_receipt(
                WRITEOFF, voucher_id="V-P2-001", run_fingerprint=fp, requested_word_ids=["W-1001"], units=6, case_id="P2"
            )
        # No units moved: the second project still has its full grant.
        self.assertEqual(remaining_voucher_units("P2"), 10)

    def test_frozen_voucher_refuses_debit_but_coverage_is_kept(self) -> None:
        fp = self._setup_run()
        set_freeze(CUSTODIAN, voucher_id="V-P1-001", freeze=True, reason="paper proves another item")
        self.assertEqual(remaining_voucher_units("P1"), 0)
        with self.assertRaises(FundDeskError):
            writeoff_from_receipt(
                WRITEOFF, voucher_id="V-P1-001", run_fingerprint=fp, requested_word_ids=["W-1001"], units=2, case_id="P1"
            )
        set_freeze(CUSTODIAN, voucher_id="V-P1-001", freeze=False, reason="ownership complete")
        result = writeoff_from_receipt(
            WRITEOFF, voucher_id="V-P1-001", run_fingerprint=fp, requested_word_ids=["W-1001"], units=2, case_id="P1"
        )
        self.assertEqual(result["voucher"]["remaining_units"], 8)

    def test_share_cannot_exceed_single_test_cost_and_holds_consume_nothing(self) -> None:
        fp = self._setup_run()
        pre_record_share(WRITEOFF, run_fingerprint=fp, project_id="P1", course_group="g1", units=4, word_scope=["W-1001"])
        self.assertEqual(remaining_voucher_units("P1"), 10)
        with self.assertRaises(FundDeskError):
            pre_record_share(WRITEOFF, run_fingerprint=fp, project_id="P1", course_group="g1", units=3, word_scope=["W-1002"])
        with self.assertRaises(FundDeskError):
            pre_record_share(
                WRITEOFF, run_fingerprint=fp, project_id="P1", course_group="g1", units=1, word_scope=["W-9999"]
            )

    def test_merge_requires_whole_ownership_of_the_one_cost(self) -> None:
        fp = self._setup_run()
        pre_record_share(WRITEOFF, run_fingerprint=fp, project_id="P1", course_group="g1", units=4, word_scope=["W-1001"])
        with self.assertRaises(FundDeskError):
            merge_shares(WRITEOFF, run_fingerprint=fp, case_id="C")
        pre_record_share(WRITEOFF, run_fingerprint=fp, project_id="P1", course_group="g1", units=2, word_scope=["W-1002", "W-1003"])
        merged = merge_shares(WRITEOFF, run_fingerprint=fp, case_id="C")
        self.assertEqual(merged["total_units"], 6)


class CorrectionAndObjectionTests(FundDeskTestBase):
    def test_correction_restates_attribution_and_conserves_units_in_both_books(self) -> None:
        grant_voucher(GRANTOR, project_id="P1", course_group="g1", school="s1", units=10)
        registered = register_receipt(WRITEOFF, receipt_doc=self._receipt("R1", "s1", "g1", "P1"))
        fp = registered["receipt"]["run_fingerprint"]
        first = writeoff_from_receipt(
            WRITEOFF, voucher_id="V-P1-001", run_fingerprint=fp, requested_word_ids=["W-1001"], units=3, case_id="P1"
        )
        corrected = correct_attribution(
            WRITEOFF,
            writeoff_id=first["writeoff"]["writeoff_id"],
            reason="fee correction",
            corrected_project_id="P1-LAB",
            corrected_course_group="g1-lab",
        )
        self.assertTrue(corrected["correction"]["units_conserved"])
        books_old = query_books(project_id="P1")
        self.assertEqual(books_old["pre_correction_total_units"], 3)
        self.assertEqual(books_old["post_correction_total_units"], 0)
        self.assertTrue(books_old["units_conserved"])
        books_new = query_books(project_id="P1-LAB")
        self.assertEqual(books_new["post_correction_total_units"], 3)
        all_books = query_books()
        self.assertEqual(all_books["pre_correction_live_total_units"], all_books["post_correction_total_units"])
        # Correcting twice is rejected.
        with self.assertRaises(FundDeskError):
            correct_attribution(
                WRITEOFF,
                writeoff_id=first["writeoff"]["writeoff_id"],
                reason="again",
                corrected_project_id="X",
                corrected_course_group="x",
            )

    def test_objection_never_moves_vouchers(self) -> None:
        grant_voucher(GRANTOR, project_id="P1", course_group="g1", school="s1", units=10)
        opened = open_objection(REVIEW, case_id="P1", course_group="g1", run_fingerprint=None, claim="dispute")
        resolve_objection(REVIEW, opened["objection"]["objection_id"], resolution="noted", evidence_supports_claim=False)
        self.assertEqual(remaining_voucher_units("P1"), 10)
        self.assertEqual(load_objections()[0]["status"], "resolved")
        with self.assertRaises(PermissionError):
            open_objection(GRANTOR, case_id="P1", course_group="g1", run_fingerprint=None, claim="x")


class ChainTests(FundDeskTestBase):
    def test_fund_chain_verifies_and_tampering_breaks_it(self) -> None:
        grant_voucher(GRANTOR, project_id="P1", course_group="g1", school="s1", units=1)
        ok = chain.verify_chain()
        self.assertTrue(ok["ok"])
        records = chain.load_records()
        tampered = json.dumps({**records[0], "kind": "tampered"}, ensure_ascii=False, sort_keys=True)
        lines = chain.LEDGER_PATH.read_text(encoding="utf-8").splitlines()
        lines[0] = tampered
        chain.LEDGER_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertFalse(chain.verify_chain()["ok"])


if __name__ == "__main__":
    unittest.main()
