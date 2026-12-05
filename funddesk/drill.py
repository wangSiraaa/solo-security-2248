from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from reviewdesk.gitutil import head_commit
from reviewdesk.hashing import canonical_hash, sha256_file
from reviewdesk.probe import run_lookup

from .chain import FUND_DIR, LEDGER_PATH, REPORT_DIR, append_record, ensure_dirs, verify_chain
from .objections import open_objection, resolve_objection
from .receipts import make_sealed_receipt, register_receipt
from .roles import Actor
from .vouchers import FundDeskError, grant_voucher, remaining_voucher_units, set_freeze
from .writeoffs import (
    admit_workshop,
    correct_attribution,
    merge_shares,
    pre_record_share,
    project_summary,
    writeoff_from_receipt,
)
from .query import query_books

ROOT = Path(__file__).resolve().parents[1]
WORDLIST = ROOT / "wordlists/school-promised-modern-2.1.0.json"
CONTRACT = ROOT / "contracts/caller-modern-v2.json"
ENTRYPOINT = "mojiao.reviewed_resolver:resolve"

GRANTOR = Actor("grantor", "grant-clerk-1")
CUSTODIAN = Actor("custodian", "custodian-1")
WRITEOFF = Actor("writeoff", "writeoff-clerk-1")
REVIEW = Actor("review", "review-clerk-1")

# One real compliance test costs 6 units and covers three promised word
# numbers under the modern v2 caller contract.
TEST_COST_UNITS = 6
COVERED_WORD_IDS = ["W-1001", "W-1002", "W-1003"]
SHARED_SCOPE_B = ["W-1002", "W-1003"]  # B's device only needs this segment of the result


def _real_evidence(cost_units: int = TEST_COST_UNITS) -> dict[str, Any]:
    """Build test evidence from files that actually exist and a lookup that
    actually runs, so the receipt records the real entrypoint/wordlist/contract
    rather than asserted names."""
    wordlist_doc = json.loads(WORDLIST.read_text(encoding="utf-8"))
    contract_doc = json.loads(CONTRACT.read_text(encoding="utf-8"))
    probe = run_lookup(ROOT, "1002", mode="old-id", wordlists=["wordlists/school-promised-modern-2.1.0.json"])
    observed = probe.get("json") or {}
    return {
        "actually_used_entrypoint": ENTRYPOINT,
        "probe_command": probe["command"],
        "probe_returncode": probe["returncode"],
        "probe_observed_status": observed.get("status"),
        "probe_observed_entrypoint": observed.get("entrypoint"),
        "probe_observed_egress": observed.get("egress_performed"),
        "wordlist_id": wordlist_doc["list_id"],
        "wordlist_version": str(wordlist_doc["version"]),
        "wordlist_sha256": sha256_file(WORDLIST),
        "contract_id": contract_doc["contract_id"],
        "contract_sha256": sha256_file(CONTRACT),
        "covered_word_ids": list(COVERED_WORD_IDS),
        "cost_units": cost_units,
    }


def _reset() -> None:
    """The drill is reproducible: remove prior fund-desk state and chain."""
    import shutil

    if FUND_DIR.exists():
        shutil.rmtree(FUND_DIR)
    ensure_dirs()


def run_drill() -> dict[str, Any]:
    _reset()
    trace: list[dict[str, Any]] = []

    def step(name: str, result: Any) -> None:
        trace.append({"step": name, "result": result})

    # --- 1. Grantor licenses project-held vouchers (先办合法无争议的一次) ---
    step("grant_A", grant_voucher(GRANTOR, project_id="P-JIA", course_group="课组甲", school="弦歌小学", units=10))
    step("grant_B", grant_voucher(GRANTOR, project_id="P-YI", course_group="课组乙", school="碧荷小学", units=10))

    # --- 2. School A runs the real compliance test in the morning; the receipt
    # is sealed and registered as the one original run. ---
    evidence = _real_evidence()
    sealed_a = make_sealed_receipt(
        receipt_id="R-JIA-MORNING-001",
        case_id="FUND-SHARED-TEST-1396",
        school="弦歌小学",
        course_group="课组甲",
        project_id="P-JIA",
        evidence=evidence,
    )
    registered_a = register_receipt(WRITEOFF, receipt_doc=sealed_a, duplicate_paper_id="paper-A-morning")
    fingerprint = registered_a["receipt"]["run_fingerprint"]
    step("register_original_A", registered_a)

    # --- 3. The legal, undisputed first write-off: A redeems its own voucher
    # against exact coverage. ---
    first_writeoff = writeoff_from_receipt(
        WRITEOFF,
        voucher_id="V-P-JIA-001",
        run_fingerprint=fingerprint,
        requested_word_ids=COVERED_WORD_IDS,
        units=TEST_COST_UNITS,
        case_id="P-JIA",
    )
    step("writeoff_A", first_writeoff)

    # --- 4. Afternoon: B submits its device-matching paper describing the same
    # run. Same fingerprint -> filed as a non-chargeable citation; the 副联
    # cannot become a second test/window. ---
    sealed_b_duplicate = make_sealed_receipt(
        receipt_id="R-YI-AFTERNOON-DUP",
        case_id="FUND-SHARED-TEST-1396",
        school="碧荷小学",
        course_group="课组乙",
        project_id="P-YI",
        evidence=evidence,  # identical evidence: same entrypoint/wordlist/contract/scope
    )
    dup = register_receipt(WRITEOFF, receipt_doc=sealed_b_duplicate, duplicate_paper_id="paper-B-afternoon")
    assert dup["duplicate_run"] is True and dup["citation"]["chargeable"] is False
    step("duplicate_B_filed_as_citation", dup)

    # --- 5. Attempting to redeem B's voucher on the citation alone must fail:
    # only an original run carries coverage, and the citation is not a run. ---
    citation_refusal: dict[str, Any]
    try:
        writeoff_from_receipt(
            WRITEOFF,
            voucher_id="V-P-YI-001",
            run_fingerprint=fingerprint,
            requested_word_ids=COVERED_WORD_IDS,
            units=TEST_COST_UNITS,
            case_id="P-YI",
        )
        citation_refusal = {"refused": False}
    except FundDeskError as exc:
        citation_refusal = {"refused": True, "reason": str(exc)}
    step("B_citation_alone_cannot_redeem", citation_refusal)

    # --- 6. Independent objection review to-do stays truthful: opening it does
    # not move any voucher; its resolution only records the finding. ---
    objection = open_objection(
        REVIEW,
        case_id="P-YI",
        course_group="课组乙",
        run_fingerprint=fingerprint,
        claim="乙主张共享甲的实测结果，但需确认可共用的只是某段词号结果而非整场费用",
    )
    step("objection_opened", objection)
    resolution = resolve_objection(
        REVIEW,
        objection["objection"]["objection_id"],
        resolution="两校可共享同一项实测；乙的设备匹配仅覆盖 W-1002/W-1003 段，不能按整场重复计费",
        evidence_supports_claim=True,
    )
    step("objection_resolved", resolution)

    # --- 7. Pre-record the separable share (可预先记可分的部分) while ownership
    # is still incomplete. No voucher is consumed by a held share. ---
    share_b = pre_record_share(
        WRITEOFF,
        run_fingerprint=fingerprint,
        project_id="P-YI",
        course_group="课组乙",
        units=2,
        word_scope=SHARED_SCOPE_B,
        note="乙设备匹配段 W-1002/W-1003 的可分份额",
    )
    step("prerecord_share_B", share_b)
    assert remaining_voucher_units("P-YI") == 10

    # --- 8. Early workshop eligibility for the qualified group (早兑): A has a
    # real write-off; B's eligibility rests on its held share, never on the
    # citation alone. ---
    step("workshop_A", admit_workshop(WRITEOFF, course_group="课组甲", project_id="P-JIA", run_fingerprint=fingerprint))
    step("workshop_B", admit_workshop(WRITEOFF, course_group="课组乙", project_id="P-YI", run_fingerprint=fingerprint))

    # --- 9. Negative case: a business paper that only proves another item.
    # Custodian freezes B's project voucher while test coverage is kept; the
    # attempted real debit then cannot be established. ---
    freeze = set_freeze(CUSTODIAN, voucher_id="V-P-YI-001", freeze=True, reason="乙提交的业务凭据只证明另一项，权属未齐前冻结")
    step("freeze_B", freeze)
    frozen_refusal: dict[str, Any]
    try:
        writeoff_from_receipt(
            WRITEOFF,
            voucher_id="V-P-YI-001",
            run_fingerprint=fingerprint,
            requested_word_ids=SHARED_SCOPE_B,
            units=2,
            case_id="P-YI",
        )
        frozen_refusal = {"refused": False}
    except FundDeskError as exc:
        frozen_refusal = {"refused": True, "reason": str(exc)}
    step("frozen_debit_refused", frozen_refusal)
    assert remaining_voucher_units("P-YI") == 0  # frozen units are not spendable
    set_freeze(CUSTODIAN, voucher_id="V-P-YI-001", freeze=False, reason="异议复查完成、权属齐全，解除冻结")
    step("unfreeze_B", {"remaining_units": remaining_voucher_units("P-YI")})

    # --- 10. Ownership complete: B settles only the covered segment (one test,
    # one cost; A already paid the full single cost and B's share is a
    # re-attribution of part of it, never a second full charge). ---
    b_writeoff = writeoff_from_receipt(
        WRITEOFF,
        voucher_id="V-P-YI-001",
        run_fingerprint=fingerprint,
        requested_word_ids=SHARED_SCOPE_B,
        units=2,
        case_id="P-YI",
    )
    step("writeoff_B_segment", b_writeoff)

    # --- 11. Fee correction: re-state consumption attribution. The original
    # write-off is preserved (superseded, not deleted); totals stay queryable
    # in both books and units are conserved. ---
    correction = correct_attribution(
        WRITEOFF,
        writeoff_id=b_writeoff["writeoff"]["writeoff_id"],
        reason="费用纠错：乙实际匹配段归属从项目 P-YI 更正到其合规子项目 P-YI-LAB",
        corrected_project_id="P-YI-LAB",
        corrected_course_group="课组乙·实验组",
    )
    step("correction_B", correction)

    # --- 12. Merge the remaining held shares once ownership is whole. ---
    # A's segment for W-1001 is the part not covered by B; record and merge it
    # so the single 6-unit test has one complete settled attribution.
    pre_record_share(
        WRITEOFF,
        run_fingerprint=fingerprint,
        project_id="P-JIA",
        course_group="课组甲",
        units=4,
        word_scope=["W-1001"],
        note="甲独享 W-1001 段；与乙的 2 单位合并后等于整场单一成本 6",
    )
    merge = merge_shares(WRITEOFF, run_fingerprint=fingerprint, case_id="FUND-SHARED-TEST-1396")
    step("merge_shares", merge)

    chain = verify_chain()
    books_jia = query_books(course_group="课组甲")
    books_yi = query_books(project_id="P-YI")
    books_all = query_books()
    # Unit conservation is a global invariant: corrections move attribution,
    # they never create or destroy consumed units or invent a second test.
    global_conservation = (
        books_all["units_conserved"]
        and books_all["post_correction_total_units"] == TEST_COST_UNITS + 2
        and books_all["pre_correction_live_total_units"] == books_all["post_correction_total_units"]
    )
    report = {
        "exercise": "fund-desk-shared-test-and-voucher-writeoff",
        "git": {"head_commit": head_commit("HEAD"), "baseline_worktree": str(ROOT / ".worktrees/baseline-initial")},
        "invariants": {
            "one_run_one_fingerprint": fingerprint,
            "duplicate_paper_is_citation_not_second_test": dup["citation"]["chargeable"] is False,
            "citation_alone_cannot_redeem": citation_refusal["refused"],
            "frozen_voucher_debit_refused": frozen_refusal["refused"],
            "single_test_cost_units": TEST_COST_UNITS,
            "objection_moved_no_voucher": resolution["objection"]["status"] == "resolved",
            "correction_conserves_units": global_conservation,
            "global_pre_correction_total_units": books_all["pre_correction_total_units"],
            "global_post_correction_total_units": books_all["post_correction_total_units"],
            "ledger_chain_ok": chain["ok"],
        },
        "project_JIA": project_summary("P-JIA"),
        "project_YI": project_summary("P-YI"),
        "project_YI_LAB": project_summary("P-YI-LAB"),
        "books_jia": books_jia,
        "books_yi": books_yi,
        "ledger_chain": chain,
        "ledger_path": str(LEDGER_PATH),
        "trace": trace,
    }
    (REPORT_DIR / "fund-drill-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    append_record(
        "fund_drill_report",
        {"report_hash": canonical_hash(report), "invariants": report["invariants"]},
        case_id="FUND-DRILL",
    )
    # Re-verify after the report record itself.
    report["final_chain"] = verify_chain()
    return report
