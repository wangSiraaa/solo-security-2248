from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reviewdesk.hashing import canonical_hash

ROOT = Path(__file__).resolve().parents[1]
FUND_DIR = ROOT / "review-desk" / "fund-desk"
LEDGER_PATH = FUND_DIR / "fund-ledger.jsonl"
STATE_DIR = FUND_DIR / "state"
RECEIPT_DIR = FUND_DIR / "receipts"
REPORT_DIR = FUND_DIR / "reports"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_dirs() -> None:
    for path in (FUND_DIR, STATE_DIR, RECEIPT_DIR, REPORT_DIR):
        path.mkdir(parents=True, exist_ok=True)


def load_records(ledger_path: str | Path | None = None) -> list[dict[str, Any]]:
    path = Path(ledger_path) if ledger_path is not None else LEDGER_PATH
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_record(kind: str, payload: dict[str, Any], *, case_id: str | None = None) -> dict[str, Any]:
    """Append one record to the fund-desk hash chain.

    The chain format is intentionally identical to reviewdesk.ledger so the
    frozen baseline verifier (reviewdesk verify-ledger --ledger ...) can check
    this second book without any new trust anchor.
    """
    ensure_dirs()
    previous_hash = "0" * 64
    seq = 1
    if LEDGER_PATH.exists() and LEDGER_PATH.stat().st_size:
        last = json.loads(LEDGER_PATH.read_text(encoding="utf-8").splitlines()[-1])
        previous_hash = last.get("record_hash", previous_hash)
        seq = int(last.get("seq", 0)) + 1
    record = {
        "seq": seq,
        "at": utc_now(),
        "case_id": case_id or payload.get("case_id") or "UNSCOPED",
        "kind": kind,
        "payload": payload,
        "prev_hash": previous_hash,
    }
    record["record_hash"] = canonical_hash({k: v for k, v in record.items() if k != "record_hash"})
    with LEDGER_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return record


def verify_chain(ledger_path: str | Path | None = None) -> dict[str, Any]:
    records = load_records(ledger_path)
    previous = "0" * 64
    for record in records:
        if record.get("prev_hash") != previous:
            return {"ok": False, "reason": f"prev hash mismatch at seq {record.get('seq')}"}
        stored = record.pop("record_hash")
        actual = canonical_hash(record)
        record["record_hash"] = stored
        if stored != actual:
            return {"ok": False, "reason": f"record hash mismatch at seq {record.get('seq')}"}
        previous = stored
    return {"ok": True, "records": len(records), "head": previous}
