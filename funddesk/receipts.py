from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from reviewdesk.hashing import canonical_hash, sha256_text

from . import seals as fund_seals
from .chain import RECEIPT_DIR, append_record, ensure_dirs, utc_now
from .roles import Actor
from .vouchers import Coverage, FundDeskError

RECEIPTS_INDEX_PATH = RECEIPT_DIR / "receipts-index.json"
CITATIONS_PATH = RECEIPT_DIR / "citations.json"

# A test receipt is evidence of one real compliance test. A later duplicate
# ("副联") of the same run is only a citation of that run; it can never open a
# second chargeable event.
KIND_ORIGINAL = "original_test_run"
KIND_CITATION = "citation_of_earlier_run"


def _read(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    ensure_dirs()
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_index() -> dict[str, dict[str, Any]]:
    """Maps run_fingerprint -> the one and only original receipt summary."""
    return _read(RECEIPTS_INDEX_PATH, {})


def load_citations() -> list[dict[str, Any]]:
    return _read(CITATIONS_PATH, [])


def compute_run_fingerprint(evidence: dict[str, Any]) -> str:
    """Identity of the test that actually ran: real entrypoint + word list +
    caller contract + the covered word numbers. Two papers describing the same
    fingerprint are the same test, not two tests."""
    return canonical_hash(
        {
            "actually_used_entrypoint": evidence["actually_used_entrypoint"],
            "wordlist_id": evidence["wordlist_id"],
            "wordlist_version": str(evidence["wordlist_version"]),
            "wordlist_sha256": evidence["wordlist_sha256"],
            "contract_id": evidence["contract_id"],
            "contract_sha256": evidence["contract_sha256"],
            "covered_word_ids": sorted(evidence["covered_word_ids"]),
        }
    )


def register_receipt(actor: Actor, *, receipt_doc: dict[str, Any], duplicate_paper_id: str | None = None) -> dict[str, Any]:
    """Register one sealed compliance-test receipt.

    Idempotency rule: if another receipt already carries the same run
    fingerprint, the new paper is filed as a citation (副联) and explicitly
    cannot become a second chargeable test. The first registered paper stays
    the sole original run.
    """
    actor.require("register.receipt")
    seal_check = fund_seals.verify_sealed_payload(receipt_doc)
    if not seal_check.get("ok"):
        raise FundDeskError(f"receipt signature verification failed: {seal_check.get('reason')}")

    evidence = receipt_doc["test_evidence"]
    fingerprint = compute_run_fingerprint(evidence)
    if receipt_doc.get("run_fingerprint") and receipt_doc["run_fingerprint"] != fingerprint:
        raise FundDeskError("receipt's declared run_fingerprint does not match its evidence hash")

    index = load_index()
    if fingerprint in index:
        # Same run re-submitted: file as a duplicate citation, never a second original.
        cited = register_citation(
            actor,
            run_fingerprint=fingerprint,
            citing_receipt_id=receipt_doc["receipt_id"],
            citing_course_group=receipt_doc["course_group"],
            citing_school=receipt_doc["school"],
            paper_id=duplicate_paper_id or receipt_doc["receipt_id"],
            note="duplicate paper of an already registered run; cannot establish a second chargeable test",
        )
        return {
            "citation": cited["citation"],
            "duplicate_run": True,
            "paper_already_on_file": cited["duplicate"],
            "record_seq": cited["record_seq"],
        }

    receipt = {
        "receipt_id": receipt_doc["receipt_id"],
        "case_id": receipt_doc.get("case_id"),
        "run_fingerprint": fingerprint,
        "school": receipt_doc["school"],
        "course_group": receipt_doc["course_group"],
        "project_id": receipt_doc.get("project_id"),
        "test_kind": KIND_ORIGINAL,
        "evidence": evidence,
        "cost_units": evidence["cost_units"],
        "sealed_receipt_sha256": sha256_text(json.dumps(receipt_doc, ensure_ascii=False, sort_keys=True)),
        "registered_at": utc_now(),
        "registered_by": actor.actor_id,
    }
    index[fingerprint] = receipt
    _write(RECEIPTS_INDEX_PATH, index)
    record = append_record(
        "test_receipt_original",
        {
            "receipt_id": receipt["receipt_id"],
            "run_fingerprint": fingerprint,
            "school": receipt["school"],
            "course_group": receipt["course_group"],
            "project_id": receipt["project_id"],
            "actually_used_entrypoint": evidence["actually_used_entrypoint"],
            "wordlist_id": evidence["wordlist_id"],
            "wordlist_version": str(evidence["wordlist_version"]),
            "wordlist_sha256": evidence["wordlist_sha256"],
            "contract_id": evidence["contract_id"],
            "contract_sha256": evidence["contract_sha256"],
            "covered_word_ids": sorted(evidence["covered_word_ids"]),
            "cost_units": evidence["cost_units"],
            "sealed_receipt_sha256": receipt["sealed_receipt_sha256"],
            "by": actor.actor_id,
        },
        case_id=receipt["case_id"],
    )
    return {"receipt": receipt, "duplicate_run": False, "record_seq": record["seq"]}


def register_citation(
    actor: Actor,
    *,
    run_fingerprint: str,
    citing_receipt_id: str,
    citing_course_group: str,
    citing_school: str,
    paper_id: str,
    note: str = "",
    shared_scope: list[str] | None = None,
) -> dict[str, Any]:
    """File a later paper that references an earlier real test (a 副联 or a
    shared-test matching certificate). A citation is never itself a test run
    and can never redeem a voucher on its own."""
    actor.require("register.citation")
    index = load_index()
    if run_fingerprint not in index:
        raise FundDeskError(
            f"cannot cite run {run_fingerprint[:12]}…: no original registered test with that fingerprint; "
            "a citation needs a verifiable earlier run"
        )
    original = index[run_fingerprint]
    citations = load_citations()
    # Idempotent: the same paper may be re-submitted without growing the book.
    for existing in citations:
        if existing["paper_id"] == paper_id and existing["run_fingerprint"] == run_fingerprint:
            return {"citation": existing, "duplicate": True, "record_seq": None}
    citation = {
        "paper_id": paper_id,
        "citing_receipt_id": citing_receipt_id,
        "run_fingerprint": run_fingerprint,
        "original_receipt_id": original["receipt_id"],
        "citing_school": citing_school,
        "citing_course_group": citing_course_group,
        "test_kind": KIND_CITATION,
        "shared_scope_word_ids": sorted(shared_scope) if shared_scope else sorted(original["evidence"]["covered_word_ids"]),
        "chargeable": False,
        "note": note,
        "registered_at": utc_now(),
        "registered_by": actor.actor_id,
    }
    citations.append(citation)
    _write(CITATIONS_PATH, citations)
    record = append_record(
        "test_receipt_citation",
        {
            "paper_id": paper_id,
            "citing_receipt_id": citing_receipt_id,
            "run_fingerprint": run_fingerprint,
            "original_receipt_id": original["receipt_id"],
            "citing_school": citing_school,
            "citing_course_group": citing_course_group,
            "shared_scope_word_ids": citation["shared_scope_word_ids"],
            "chargeable": False,
            "note": note,
            "by": actor.actor_id,
        },
        case_id=original.get("case_id"),
    )
    return {"citation": citation, "duplicate": False, "record_seq": record["seq"]}


def coverage_for(fingerprint: str) -> Coverage:
    index = load_index()
    if fingerprint not in index:
        raise FundDeskError(f"no registered original test with fingerprint {fingerprint[:12]}…")
    evidence = index[fingerprint]["evidence"]
    return Coverage(
        run_fingerprint=fingerprint,
        receipt_id=index[fingerprint]["receipt_id"],
        entrypoint=evidence["actually_used_entrypoint"],
        wordlist_id=evidence["wordlist_id"],
        wordlist_version=str(evidence["wordlist_version"]),
        wordlist_sha256=evidence["wordlist_sha256"],
        contract_id=evidence["contract_id"],
        contract_sha256=evidence["contract_sha256"],
        covered_word_ids=list(evidence["covered_word_ids"]),
        cost_units=evidence["cost_units"],
    )


def make_sealed_receipt(
    *,
    receipt_id: str,
    case_id: str,
    school: str,
    course_group: str,
    project_id: str | None,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """Helper used by the drill/CLI to produce an Ed25519-sealed receipt."""
    return fund_seals.seal_payload(
        {
            "receipt_id": receipt_id,
            "case_id": case_id,
            "school": school,
            "course_group": course_group,
            "project_id": project_id,
            "issued_at": utc_now(),
            "run_fingerprint": compute_run_fingerprint(evidence),
            "test_evidence": evidence,
        }
    )
