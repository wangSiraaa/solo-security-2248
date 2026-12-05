from __future__ import annotations

from typing import Any

from .chain import load_records
from .objections import load_objections
from .receipts import load_citations, load_index
from .vouchers import load_vouchers, load_writeoffs
from .writeoffs import load_allotments, load_corrections, load_workshops


def query_books(*, receipt_id: str | None = None, course_group: str | None = None, project_id: str | None = None) -> dict[str, Any]:
    """Return both ledgers around the matching write-offs.

    ``pre_correction_book`` shows every write-off as originally booked
    (including ones later superseded); ``post_correction_book`` shows only the
    currently live attribution after corrections. Both are filtered by
    receipt id and/or course group and/or project id.
    """
    writeoffs = load_writeoffs()

    def matches(item: dict[str, Any]) -> bool:
        if receipt_id and item.get("receipt_id") != receipt_id:
            return False
        if course_group and item.get("course_group") != course_group:
            return False
        if project_id and item.get("project_id") != project_id:
            return False
        return True

    matched = [item for item in writeoffs if matches(item)]
    pre_book = [
        {
            "writeoff_id": item["writeoff_id"],
            "receipt_id": item["receipt_id"],
            "run_fingerprint": item["run_fingerprint"],
            "project_id": item["project_id"],
            "course_group": item["course_group"],
            "voucher_id": item["voucher_id"],
            "units": item["units"],
            "booked_at": item["at"],
            "superseded_by": item.get("superseded_by"),
            "status": "superseded" if item.get("superseded_by") else "live",
        }
        for item in matched
    ]
    post_book = [
        {
            "writeoff_id": item["writeoff_id"],
            "receipt_id": item["receipt_id"],
            "run_fingerprint": item["run_fingerprint"],
            "project_id": item["project_id"],
            "course_group": item["course_group"],
            "voucher_id": item["voucher_id"],
            "units": item["units"],
            "booked_at": item["at"],
            "corrects": item.get("corrects"),
        }
        for item in matched
        if not item.get("superseded_by")
    ]
    pre_total = sum(item["units"] for item in pre_book)
    pre_live_total = sum(item["units"] for item in pre_book if item["status"] == "live")
    post_total = sum(item["units"] for item in post_book)
    # Corrections supersede rather than delete: the live (non-superseded)
    # entries in the old book must equal the whole post-correction book.
    units_conserved = pre_live_total == post_total

    vouchers = list(load_vouchers().values())
    if project_id:
        vouchers = [v for v in vouchers if v["project_id"] == project_id]
    if course_group:
        vouchers = [v for v in vouchers if v["course_group"] == course_group]

    fingerprints = {item["run_fingerprint"] for item in matched}
    receipts_index = load_index()
    receipts = [summary for fp, summary in receipts_index.items() if not fingerprints or fp in fingerprints]
    if receipt_id:
        receipts = [summary for summary in receipts_index.values() if summary["receipt_id"] == receipt_id]
    citations = [
        c
        for c in load_citations()
        if (not receipt_id or c["citing_receipt_id"] == receipt_id or c["original_receipt_id"] == receipt_id)
        and (not course_group or c["citing_course_group"] == course_group)
    ]
    allotments = [
        a
        for a in load_allotments()
        if (not course_group or a["course_group"] == course_group)
        and (not project_id or a["project_id"] == project_id)
        and (not fingerprints or a["run_fingerprint"] in fingerprints)
    ]
    corrections = [
        c
        for c in load_corrections()
        if (not receipt_id or c["receipt_id"] == receipt_id)
        and (not course_group or c["from_course_group"] == course_group or c["to_course_group"] == course_group)
        and (not project_id or c["from_project_id"] == project_id or c["to_project_id"] == project_id)
    ]
    # A correction can move attribution to another project/group: keep the
    # superseded original visible in the pre-correction book of the old filter.
    moved_ids = {c["original_writeoff_id"] for c in corrections}
    for item in writeoffs:
        if item["writeoff_id"] in moved_ids and not any(m["writeoff_id"] == item["writeoff_id"] for m in matched):
            if receipt_id and item.get("receipt_id") != receipt_id:
                continue
            if course_group and item.get("course_group") != course_group:
                continue
            if project_id and item.get("project_id") != project_id:
                continue
            matched.append(item)
    objections = [
        o
        for o in load_objections()
        if (not course_group or o["course_group"] == course_group)
        and (not project_id or o["case_id"] == project_id)
    ]
    workshops = [
        w
        for w in load_workshops()
        if (not course_group or w["course_group"] == course_group)
        and (not project_id or w["project_id"] == project_id)
    ]

    return {
        "filter": {"receipt_id": receipt_id, "course_group": course_group, "project_id": project_id},
        "pre_correction_book": pre_book,
        "pre_correction_total_units": pre_total,
        "pre_correction_live_total_units": pre_live_total,
        "post_correction_book": post_book,
        "post_correction_total_units": post_total,
        "units_conserved": units_conserved,
        "vouchers": vouchers,
        "original_receipts": receipts,
        "citations_non_chargeable": citations,
        "allotments": allotments,
        "corrections": corrections,
        "objections": objections,
        "workshop_admissions": workshops,
        "chain_records": len(load_records()),
    }


def audit_trail() -> dict[str, Any]:
    """Full materialized view: every chain record plus every state object."""
    return {
        "chain": load_records(),
        "vouchers": load_vouchers(),
        "writeoffs": load_writeoffs(),
        "receipts_index": load_index(),
        "citations": load_citations(),
        "allotments": load_allotments(),
        "corrections": load_corrections(),
        "objections": load_objections(),
        "workshop_admissions": load_workshops(),
    }
