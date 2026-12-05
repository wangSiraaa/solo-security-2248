from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .chain import STATE_DIR, append_record, ensure_dirs, utc_now
from .receipts import coverage_for, load_index
from .roles import Actor
from .vouchers import (
    FundDeskError,
    load_vouchers,
    load_writeoffs,
    redeem_voucher,
    save_writeoffs,
)
ALLOTMENTS_PATH = STATE_DIR / "allotments.json"
CORRECTIONS_PATH = STATE_DIR / "corrections.json"
WORKSHOPS_PATH = STATE_DIR / "workshop-admissions.json"


def _read(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    ensure_dirs()
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_allotments() -> list[dict[str, Any]]:
    return _read(ALLOTMENTS_PATH, [])


def load_corrections() -> list[dict[str, Any]]:
    return _read(CORRECTIONS_PATH, [])


def load_workshops() -> list[dict[str, Any]]:
    return _read(WORKSHOPS_PATH, [])


def _find_original(fingerprint: str) -> dict[str, Any]:
    index = load_index()
    if fingerprint not in index:
        raise FundDeskError(f"no original registered test for fingerprint {fingerprint[:12]}…")
    return index[fingerprint]


def writeoff_from_receipt(
    actor: Actor,
    *,
    voucher_id: str,
    run_fingerprint: str,
    requested_word_ids: list[str],
    units: int,
    case_id: str,
) -> dict[str, Any]:
    """Redeem a voucher against one real test. This is the only operation that
    consumes voucher units, and it demands exact evidence coverage.

    Evidence-standing rule: the voucher's own project/course group must either
    own the original registered test or hold a pre-recorded share of this run.
    A citation (副联) of somebody else's run is not standing to debit.
    """
    original = _find_original(run_fingerprint)
    vouchers = load_vouchers()
    if voucher_id not in vouchers:
        raise FundDeskError(f"unknown voucher {voucher_id}")
    voucher = vouchers[voucher_id]
    owns_original = original["course_group"] == voucher["course_group"] and original.get("project_id") == voucher["project_id"]
    held_share = any(
        item["run_fingerprint"] == run_fingerprint
        and item["project_id"] == voucher["project_id"]
        and item["course_group"] == voucher["course_group"]
        and item["status"] in {"held", "merged"}
        for item in load_allotments()
    )
    if not owns_original and not held_share:
        reason = (
            f"project {voucher['project_id']} / {voucher['course_group']} has no original receipt or held share "
            f"for run {run_fingerprint[:12]}…; a citation of another group's test cannot establish a debit"
        )
        append_record(
            "redeem_refused",
            {
                "voucher_id": voucher_id,
                "project_id": voucher["project_id"],
                "requested_units": units,
                "receipt_id": original["receipt_id"],
                "run_fingerprint": run_fingerprint,
                "reason": reason,
                "by": actor.actor_id,
            },
            case_id=case_id,
        )
        raise FundDeskError(reason)
    coverage = coverage_for(run_fingerprint)
    result = redeem_voucher(
        actor,
        voucher_id=voucher_id,
        units=units,
        coverage=coverage,
        requested_word_ids=requested_word_ids,
        receipt_id=original["receipt_id"],
        case_id=case_id,
    )
    return result


def pre_record_share(
    actor: Actor,
    *,
    run_fingerprint: str,
    project_id: str,
    course_group: str,
    units: int,
    word_scope: list[str],
    note: str = "",
) -> dict[str, Any]:
    """Pre-record a separable share of a shared test (可预先记可分的部分).

    A share is only an attribution/hold entry: it consumes no voucher by
    itself. Shares against one run may not exceed the test's single cost.
    """
    actor.require("allot.share")
    original = _find_original(run_fingerprint)
    if units <= 0:
        raise FundDeskError("share units must be positive")
    evidence = original["evidence"]
    if any(word not in evidence["covered_word_ids"] for word in word_scope):
        raise FundDeskError("share scope contains word numbers the test did not cover")
    allotments = load_allotments()
    already = sum(item["units"] for item in allotments if item["run_fingerprint"] == run_fingerprint)
    if already + units > evidence["cost_units"]:
        raise FundDeskError(
            f"shares would total {already + units} > single test cost {evidence['cost_units']}; "
            "one test cannot be split into more than its one cost"
        )
    entry = {
        "allotment_id": f"A-{len(allotments) + 1:04d}",
        "run_fingerprint": run_fingerprint,
        "original_receipt_id": original["receipt_id"],
        "project_id": project_id,
        "course_group": course_group,
        "units": units,
        "word_scope": sorted(word_scope),
        "status": "held",
        "note": note,
        "created_at": utc_now(),
        "created_by": actor.actor_id,
    }
    allotments.append(entry)
    _write(ALLOTMENTS_PATH, allotments)
    record = append_record(
        "share_prerecorded",
        {
            "allotment_id": entry["allotment_id"],
            "run_fingerprint": run_fingerprint,
            "original_receipt_id": original["receipt_id"],
            "project_id": project_id,
            "course_group": course_group,
            "units": units,
            "word_scope": entry["word_scope"],
            "voucher_consumed": False,
            "note": note,
            "by": actor.actor_id,
        },
        case_id=project_id,
    )
    return {"allotment": entry, "record_seq": record["seq"]}


def merge_shares(actor: Actor, *, run_fingerprint: str, case_id: str) -> dict[str, Any]:
    """After ownership is complete, merge held shares into one settled
    attribution for the single test (等权属齐全后做归并)."""
    actor.require("merge.share")
    original = _find_original(run_fingerprint)
    allotments = load_allotments()
    pending = [item for item in allotments if item["run_fingerprint"] == run_fingerprint and item["status"] == "held"]
    if not pending:
        raise FundDeskError("no held shares to merge for this run")
    total = sum(item["units"] for item in pending)
    if total != original["evidence"]["cost_units"]:
        raise FundDeskError(
            f"held shares total {total} but the single test cost is {original['evidence']['cost_units']}; "
            "merge is allowed only once ownership covers the whole cost"
        )
    for item in pending:
        item["status"] = "merged"
        item["merged_at"] = utc_now()
    _write(ALLOTMENTS_PATH, allotments)
    settled = [
        {"project_id": item["project_id"], "course_group": item["course_group"], "units": item["units"], "word_scope": item["word_scope"]}
        for item in pending
    ]
    record = append_record(
        "shares_merged",
        {
            "run_fingerprint": run_fingerprint,
            "original_receipt_id": original["receipt_id"],
            "settled_attribution": settled,
            "total_units": total,
            "test_cost_units": original["evidence"]["cost_units"],
            "by": actor.actor_id,
        },
        case_id=case_id,
    )
    return {"settled_attribution": settled, "total_units": total, "record_seq": record["seq"]}


def correct_attribution(
    actor: Actor,
    *,
    writeoff_id: str,
    reason: str,
    corrected_project_id: str,
    corrected_course_group: str,
    corrected_units: int | None = None,
) -> dict[str, Any]:
    """Re-state consumption attribution after a legitimate fee correction
    (合理的费用纠错后重新说明消耗归属).

    The original write-off is never deleted; it is marked superseded and a
    correcting entry restates it, so both the pre- and post-correction books
    remain queryable. Unit totals are conserved (correction may re-state the
    split but cannot conjure a second test).
    """
    actor.require("correct.attribution")
    writeoffs = load_writeoffs()
    target = next((item for item in writeoffs if item["writeoff_id"] == writeoff_id), None)
    if target is None:
        raise FundDeskError(f"unknown write-off {writeoff_id}")
    if target.get("superseded_by"):
        raise FundDeskError(f"write-off {writeoff_id} was already corrected by {target['superseded_by']}")

    corrected_units = target["units"] if corrected_units is None else corrected_units
    if corrected_units <= 0:
        raise FundDeskError("corrected units must be positive")
    corrected = dict(target)
    corrected["writeoff_id"] = f"W-{len(writeoffs) + 1:04d}"
    corrected["project_id"] = corrected_project_id
    corrected["course_group"] = corrected_course_group
    corrected["units"] = corrected_units
    corrected["at"] = utc_now()
    corrected["by"] = actor.actor_id
    corrected["corrects"] = writeoff_id
    corrected["correction_reason"] = reason
    writeoffs.append(corrected)
    target["superseded_by"] = corrected["writeoff_id"]
    save_writeoffs(writeoffs)

    corrections = load_corrections()
    entry = {
        "correction_id": f"C-{len(corrections) + 1:04d}",
        "at": utc_now(),
        "original_writeoff_id": writeoff_id,
        "corrected_writeoff_id": corrected["writeoff_id"],
        "run_fingerprint": target["run_fingerprint"],
        "receipt_id": target["receipt_id"],
        "from_project_id": target["project_id"],
        "from_course_group": target["course_group"],
        "to_project_id": corrected_project_id,
        "to_course_group": corrected_course_group,
        "original_units": target["units"],
        "corrected_units": corrected_units,
        "units_conserved": corrected_units == target["units"],
        "reason": reason,
        "by": actor.actor_id,
    }
    corrections.append(entry)
    _write(CORRECTIONS_PATH, corrections)
    record = append_record("attribution_corrected", entry, case_id=corrected_project_id)
    return {"correction": entry, "corrected_writeoff": corrected, "record_seq": record["seq"]}


def admit_workshop(actor: Actor, *, course_group: str, project_id: str, run_fingerprint: str, reason: str = "") -> dict[str, Any]:
    """Early redemption of workshop eligibility (早兑工坊资格).

    Eligibility follows a verifiable original test covering the group, or a
    held share of it. A citation alone never grants eligibility.
    """
    actor.require("redeem.workshop")
    original = _find_original(run_fingerprint)
    allotments = load_allotments()
    held = [
        item
        for item in allotments
        if item["run_fingerprint"] == run_fingerprint and item["course_group"] == course_group and item["status"] in {"held", "merged"}
    ]
    own_writeoff = any(
        w["run_fingerprint"] == run_fingerprint and w["course_group"] == course_group and not w.get("superseded_by")
        for w in load_writeoffs()
    )
    if not held and not own_writeoff and original["course_group"] != course_group:
        raise FundDeskError(
            f"course group {course_group} has neither an original test, a write-off, nor a held share; "
            "a citation cannot redeem workshop eligibility"
        )
    workshops = load_workshops()
    for existing in workshops:
        if existing["course_group"] == course_group and existing["run_fingerprint"] == run_fingerprint:
            return {"admission": existing, "duplicate": True, "record_seq": None}
    admission = {
        "admission_id": f"WS-{len(workshops) + 1:04d}",
        "course_group": course_group,
        "project_id": project_id,
        "run_fingerprint": run_fingerprint,
        "original_receipt_id": original["receipt_id"],
        "evidence_basis": "own write-off" if own_writeoff else ("held/merged share" if held else "own original receipt"),
        "admitted_at": utc_now(),
        "admitted_by": actor.actor_id,
        "reason": reason,
    }
    workshops.append(admission)
    _write(WORKSHOPS_PATH, workshops)
    record = append_record(
        "workshop_admission",
        {k: admission[k] for k in ("admission_id", "course_group", "project_id", "run_fingerprint", "original_receipt_id", "evidence_basis")}
        | {"by": actor.actor_id, "reason": reason},
        case_id=project_id,
    )
    return {"admission": admission, "duplicate": False, "record_seq": record["seq"]}


def project_summary(project_id: str) -> dict[str, Any]:
    vouchers = [v for v in load_vouchers().values() if v["project_id"] == project_id]
    writeoffs = [w for w in load_writeoffs() if w["project_id"] == project_id]
    live = [w for w in writeoffs if not w.get("superseded_by")]
    corrected = [w for w in writeoffs if w.get("corrects")]
    return {
        "project_id": project_id,
        "vouchers": vouchers,
        "granted_units": sum(v["granted_units"] for v in vouchers),
        "remaining_units": sum(v["remaining_units"] for v in vouchers if v["status"] == "active"),
        "frozen_units": sum(v["remaining_units"] for v in vouchers if v["status"] == "frozen"),
        "live_consumed_units": sum(w["units"] for w in live),
        "writeoff_count_live": len(live),
        "corrected_writeoff_count": len(corrected),
        "held_share_units": sum(
            a["units"] for a in load_allotments() if a["project_id"] == project_id and a["status"] == "held"
        ),
    }
