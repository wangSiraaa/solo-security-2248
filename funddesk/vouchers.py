from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reviewdesk.hashing import canonical_hash

from .chain import STATE_DIR, append_record, ensure_dirs, utc_now
from .roles import Actor

PROJECTS_PATH = STATE_DIR / "projects.json"
VOUCHERS_PATH = STATE_DIR / "vouchers.json"
WRITEOFFS_PATH = STATE_DIR / "writeoffs.json"

ACTIVE = "active"
FROZEN = "frozen"
REDEEMED = "redeemed"


class FundDeskError(RuntimeError):
    """Business-rule violation; nothing is written when this is raised."""


def _read(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    ensure_dirs()
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_projects() -> dict[str, dict[str, Any]]:
    return _read(PROJECTS_PATH, {})


def load_vouchers() -> dict[str, dict[str, Any]]:
    return _read(VOUCHERS_PATH, {})


def load_writeoffs() -> list[dict[str, Any]]:
    return _read(WRITEOFFS_PATH, [])


def save_projects(projects: dict[str, dict[str, Any]]) -> None:
    _write(PROJECTS_PATH, projects)


def save_vouchers(vouchers: dict[str, dict[str, Any]]) -> None:
    _write(VOUCHERS_PATH, vouchers)


def save_writeoffs(writeoffs: list[dict[str, Any]]) -> None:
    _write(WRITEOFFS_PATH, writeoffs)


def ensure_project(project_id: str, *, course_group: str, school: str, description: str = "") -> dict[str, Any]:
    projects = load_projects()
    if project_id in projects:
        return projects[project_id]
    project = {
        "project_id": project_id,
        "course_group": course_group,
        "school": school,
        "description": description,
        "created_at": utc_now(),
        "frozen": False,
    }
    projects[project_id] = project
    save_projects(projects)
    return project


def grant_voucher(actor: Actor, *, project_id: str, course_group: str, school: str, units: int, note: str = "") -> dict[str, Any]:
    actor.require("grant.voucher")
    if units <= 0:
        raise FundDeskError("voucher units must be a positive integer")
    ensure_project(project_id, course_group=course_group, school=school)
    vouchers = load_vouchers()
    project_voucher_count = sum(1 for v in vouchers.values() if v["project_id"] == project_id)
    voucher_id = f"V-{project_id}-{project_voucher_count + 1:03d}"
    if voucher_id in vouchers:  # pragma: no cover - id is derived from the per-project count
        raise FundDeskError(f"voucher {voucher_id} already exists")
    voucher = {
        "voucher_id": voucher_id,
        "project_id": project_id,
        "course_group": course_group,
        "school": school,
        "granted_units": units,
        "remaining_units": units,
        "status": ACTIVE,
        "frozen_reason": None,
        "created_at": utc_now(),
        "created_by": actor.actor_id,
        "note": note,
    }
    vouchers[voucher_id] = voucher
    save_vouchers(vouchers)
    record = append_record(
        "voucher_grant",
        {
            "voucher_id": voucher_id,
            "project_id": project_id,
            "course_group": course_group,
            "school": school,
            "units": units,
            "note": note,
            "granted_by": actor.actor_id,
        },
        case_id=project_id,
    )
    return {"voucher": voucher, "record_seq": record["seq"]}


def set_freeze(actor: Actor, *, voucher_id: str, freeze: bool, reason: str) -> dict[str, Any]:
    capability = "freeze.voucher" if freeze else "unfreeze.voucher"
    actor.require(capability)
    vouchers = load_vouchers()
    if voucher_id not in vouchers:
        raise FundDeskError(f"unknown voucher {voucher_id}")
    voucher = vouchers[voucher_id]
    if voucher["status"] == REDEEMED:
        raise FundDeskError(f"voucher {voucher_id} is already redeemed and cannot change freeze state")
    voucher["status"] = FROZEN if freeze else ACTIVE
    voucher["frozen_reason"] = reason if freeze else None
    save_vouchers(vouchers)
    record = append_record(
        "voucher_freeze" if freeze else "voucher_unfreeze",
        {"voucher_id": voucher_id, "project_id": voucher["project_id"], "reason": reason, "by": actor.actor_id},
        case_id=voucher["project_id"],
    )
    return {"voucher": voucher, "record_seq": record["seq"]}


def remaining_voucher_units(project_id: str) -> int:
    return sum(v["remaining_units"] for v in load_vouchers().values() if v["project_id"] == project_id and v["status"] == ACTIVE)


@dataclass
class Coverage:
    """The exact identity a write-off is allowed to consume: a run fingerprint
    plus the word-number/contract scope the test actually covered."""

    run_fingerprint: str
    receipt_id: str
    entrypoint: str
    wordlist_id: str
    wordlist_version: str
    wordlist_sha256: str
    contract_id: str
    contract_sha256: str
    covered_word_ids: list[str]
    cost_units: int

    def covers(self, requested_word_ids: list[str], contract_id: str) -> bool:
        return contract_id == self.contract_id and all(w in self.covered_word_ids for w in requested_word_ids)

    def fingerprint(self) -> str:
        return canonical_hash(
            {
                "run_fingerprint": self.run_fingerprint,
                "receipt_id": self.receipt_id,
                "entrypoint": self.entrypoint,
                "wordlist_sha256": self.wordlist_sha256,
                "contract_id": self.contract_id,
                "contract_sha256": self.contract_sha256,
                "covered_word_ids": sorted(self.covered_word_ids),
            }
        )


def redeem_voucher(
    actor: Actor,
    *,
    voucher_id: str,
    units: int,
    coverage: Coverage,
    requested_word_ids: list[str],
    receipt_id: str,
    case_id: str,
) -> dict[str, Any]:
    """The only place a voucher unit is actually consumed.

    A real debit needs all of: an active (non-frozen) voucher, enough remaining
    units, and an exact coverage match between the receipt evidence and the
    word numbers/contract the write-off claims. Anything else is refused and
    leaves both the voucher and the chain untouched beyond the refusal record.
    """
    actor.require("redeem.voucher")
    if units <= 0:
        raise FundDeskError("redeem units must be positive")
    vouchers = load_vouchers()
    if voucher_id not in vouchers:
        raise FundDeskError(f"unknown voucher {voucher_id}")
    voucher = vouchers[voucher_id]

    refusal_reason = None
    if voucher["status"] == FROZEN:
        refusal_reason = f"voucher {voucher_id} is FROZEN ({voucher.get('frozen_reason')}); no debit can be established"
    elif voucher["status"] == REDEEMED:
        refusal_reason = f"voucher {voucher_id} is already fully redeemed"
    elif voucher["remaining_units"] < units:
        refusal_reason = f"insufficient remaining units: have {voucher['remaining_units']}, need {units}"
    elif not coverage.covers(requested_word_ids, coverage.contract_id):
        refusal_reason = "receipt coverage does not include every requested word number under the stated contract"

    if refusal_reason is not None:
        record = append_record(
            "redeem_refused",
            {
                "voucher_id": voucher_id,
                "project_id": voucher["project_id"],
                "requested_units": units,
                "receipt_id": receipt_id,
                "run_fingerprint": coverage.run_fingerprint,
                "reason": refusal_reason,
                "by": actor.actor_id,
            },
            case_id=case_id,
        )
        raise FundDeskError(f"{refusal_reason} (refusal logged at seq {record['seq']})")

    before = voucher["remaining_units"]
    voucher["remaining_units"] = before - units
    if voucher["remaining_units"] == 0:
        voucher["status"] = REDEEMED
    save_vouchers(vouchers)

    writeoffs = load_writeoffs()
    writeoff = {
        "writeoff_id": f"W-{len(writeoffs) + 1:04d}",
        "at": utc_now(),
        "voucher_id": voucher_id,
        "project_id": voucher["project_id"],
        "course_group": voucher["course_group"],
        "units": units,
        "receipt_id": receipt_id,
        "run_fingerprint": coverage.run_fingerprint,
        "evidence_fingerprint": coverage.fingerprint(),
        "entrypoint": coverage.entrypoint,
        "wordlist": {"id": coverage.wordlist_id, "version": coverage.wordlist_version, "sha256": coverage.wordlist_sha256},
        "contract": {"id": coverage.contract_id, "sha256": coverage.contract_sha256},
        "covered_word_ids": sorted(coverage.covered_word_ids),
        "requested_word_ids": sorted(requested_word_ids),
        "by": actor.actor_id,
        "superseded_by": None,
    }
    writeoffs.append(writeoff)
    save_writeoffs(writeoffs)
    record = append_record(
        "voucher_redeem",
        {
            "writeoff_id": writeoff["writeoff_id"],
            "voucher_id": voucher_id,
            "project_id": voucher["project_id"],
            "units": units,
            "remaining_units": voucher["remaining_units"],
            "receipt_id": receipt_id,
            "run_fingerprint": coverage.run_fingerprint,
            "evidence_fingerprint": writeoff["evidence_fingerprint"],
            "requested_word_ids": sorted(requested_word_ids),
            "by": actor.actor_id,
        },
        case_id=case_id,
    )
    return {"writeoff": writeoff, "voucher": voucher, "record_seq": record["seq"]}
