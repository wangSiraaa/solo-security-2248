from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .chain import STATE_DIR, append_record, ensure_dirs, utc_now
from .roles import Actor
from .vouchers import FundDeskError

OBJECTIONS_PATH = STATE_DIR / "objections.json"

OPEN = "open"
RESOLVED = "resolved"


def _read(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    ensure_dirs()
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_objections() -> list[dict[str, Any]]:
    return _read(OBJECTIONS_PATH, [])


def open_objection(actor: Actor, *, case_id: str, course_group: str, run_fingerprint: str | None, claim: str) -> dict[str, Any]:
    """Open an independent review to-do (独立的异议复查待办).

    Opening an objection only records the dispute; it never debits or returns a
    voucher and never stands in for missing test evidence.
    """
    actor.require("open.objection")
    objections = load_objections()
    objection = {
        "objection_id": f"O-{len(objections) + 1:04d}",
        "case_id": case_id,
        "course_group": course_group,
        "run_fingerprint": run_fingerprint,
        "claim": claim,
        "status": OPEN,
        "opened_at": utc_now(),
        "opened_by": actor.actor_id,
        "resolution": None,
        "resolved_at": None,
        "resolved_by": None,
    }
    objections.append(objection)
    _write(OBJECTIONS_PATH, objections)
    record = append_record(
        "objection_opened",
        {
            "objection_id": objection["objection_id"],
            "case_id": case_id,
            "course_group": course_group,
            "run_fingerprint": run_fingerprint,
            "claim": claim,
            "by": actor.actor_id,
        },
        case_id=case_id,
    )
    return {"objection": objection, "record_seq": record["seq"]}


def resolve_objection(actor: Actor, objection_id: str, *, resolution: str, evidence_supports_claim: bool) -> dict[str, Any]:
    """Resolve an objection. The resolution is recorded, not executed: any
    voucher movement still has to pass the normal coverage/freeze checks, so a
    review promise can never be mistaken for a real debit."""
    actor.require("resolve.objection")
    objections = load_objections()
    objection = next((item for item in objections if item["objection_id"] == objection_id), None)
    if objection is None:
        raise FundDeskError(f"unknown objection {objection_id}")
    if objection["status"] == RESOLVED:
        raise FundDeskError(f"objection {objection_id} already resolved")
    objection["status"] = RESOLVED
    objection["resolution"] = resolution
    objection["evidence_supports_claim"] = bool(evidence_supports_claim)
    objection["resolved_at"] = utc_now()
    objection["resolved_by"] = actor.actor_id
    _write(OBJECTIONS_PATH, objections)
    record = append_record(
        "objection_resolved",
        {
            "objection_id": objection_id,
            "case_id": objection["case_id"],
            "resolution": resolution,
            "evidence_supports_claim": bool(evidence_supports_claim),
            "voucher_moved_by_this_record": False,
            "by": actor.actor_id,
        },
        case_id=objection["case_id"],
    )
    return {"objection": objection, "record_seq": record["seq"]}
