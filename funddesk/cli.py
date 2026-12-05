from __future__ import annotations

import argparse
import json
from pathlib import Path

from .chain import LEDGER_PATH, verify_chain
from .query import audit_trail, query_books
from .receipts import register_citation, register_receipt
from .roles import ROLES, parse_actor
from .vouchers import FundDeskError, grant_voucher, set_freeze
from .writeoffs import (
    admit_workshop,
    correct_attribution,
    merge_shares,
    pre_record_share,
    project_summary,
    writeoff_from_receipt,
)


def _emit(value: dict | list) -> int:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _words(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="funddesk", description="资助席：合规实测补助的券、收据、核销与更正办理入口")
    sub = parser.add_subparsers(dest="command", required=True)

    drill = sub.add_parser("drill", help="Run the full shared-test/voucher drill and print its report")
    drill.set_defaults(func=cmd_drill)

    verify = sub.add_parser("verify-ledger", help="Verify the fund-desk append-only hash chain")
    verify.set_defaults(func=cmd_verify)

    roles = sub.add_parser("roles", help="List licensed roles and capabilities")
    roles.set_defaults(func=cmd_roles)

    grant = sub.add_parser("grant", help="Grantor: license project-held voucher units")
    grant.add_argument("--as", dest="actor", required=True)
    grant.add_argument("--project", required=True)
    grant.add_argument("--course-group", required=True)
    grant.add_argument("--school", required=True)
    grant.add_argument("--units", type=int, required=True)
    grant.add_argument("--note", default="")
    grant.set_defaults(func=cmd_grant)

    freeze = sub.add_parser("freeze", help="Custodian: freeze a project voucher (coverage evidence is kept)")
    freeze.add_argument("--as", dest="actor", required=True)
    freeze.add_argument("--voucher", required=True)
    freeze.add_argument("--reason", required=True)
    freeze.set_defaults(func=lambda a: cmd_freeze(a, True))

    unfreeze = sub.add_parser("unfreeze", help="Custodian: release a frozen project voucher")
    unfreeze.add_argument("--as", dest="actor", required=True)
    unfreeze.add_argument("--voucher", required=True)
    unfreeze.add_argument("--reason", required=True)
    unfreeze.set_defaults(func=lambda a: cmd_freeze(a, False))

    register = sub.add_parser("register-receipt", help="Write-off post: register a sealed test receipt (duplicates become citations)")
    register.add_argument("--as", dest="actor", required=True)
    register.add_argument("--receipt-file", required=True)
    register.add_argument("--paper-id")
    register.set_defaults(func=cmd_register)

    cite = sub.add_parser("cite", help="File a non-chargeable citation of an earlier real run")
    cite.add_argument("--as", dest="actor", required=True)
    cite.add_argument("--fingerprint", required=True)
    cite.add_argument("--citing-receipt-id", required=True)
    cite.add_argument("--course-group", required=True)
    cite.add_argument("--school", required=True)
    cite.add_argument("--paper-id", required=True)
    cite.add_argument("--shared-scope", help="Comma-separated word numbers actually shared")
    cite.add_argument("--note", default="")
    cite.set_defaults(func=cmd_cite)

    writeoff = sub.add_parser("writeoff", help="Redeem voucher units against exact receipt coverage")
    writeoff.add_argument("--as", dest="actor", required=True)
    writeoff.add_argument("--voucher", required=True)
    writeoff.add_argument("--fingerprint", required=True)
    writeoff.add_argument("--words", required=True, help="Comma-separated covered word numbers being claimed")
    writeoff.add_argument("--units", type=int, required=True)
    writeoff.add_argument("--case-id", required=True)
    writeoff.set_defaults(func=cmd_writeoff)

    allot = sub.add_parser("allot", help="Pre-record a separable share without consuming a voucher")
    allot.add_argument("--as", dest="actor", required=True)
    allot.add_argument("--fingerprint", required=True)
    allot.add_argument("--project", required=True)
    allot.add_argument("--course-group", required=True)
    allot.add_argument("--units", type=int, required=True)
    allot.add_argument("--scope", required=True)
    allot.add_argument("--note", default="")
    allot.set_defaults(func=cmd_allot)

    merge = sub.add_parser("merge", help="Merge held shares once ownership of the single cost is complete")
    merge.add_argument("--as", dest="actor", required=True)
    merge.add_argument("--fingerprint", required=True)
    merge.add_argument("--case-id", required=True)
    merge.set_defaults(func=cmd_merge)

    correct = sub.add_parser("correct", help="Re-state consumption attribution after a fee correction")
    correct.add_argument("--as", dest="actor", required=True)
    correct.add_argument("--writeoff-id", required=True)
    correct.add_argument("--reason", required=True)
    correct.add_argument("--project", required=True)
    correct.add_argument("--course-group", required=True)
    correct.add_argument("--units", type=int)
    correct.set_defaults(func=cmd_correct)

    workshop = sub.add_parser("workshop", help="Redeem workshop eligibility from an original test or held share")
    workshop.add_argument("--as", dest="actor", required=True)
    workshop.add_argument("--course-group", required=True)
    workshop.add_argument("--project", required=True)
    workshop.add_argument("--fingerprint", required=True)
    workshop.add_argument("--reason", default="")
    workshop.set_defaults(func=cmd_workshop)

    objection = sub.add_parser("objection", help="Open or resolve an independent review to-do")
    objection_sub = objection.add_subparsers(dest="objection_command", required=True)
    opened = objection_sub.add_parser("open")
    opened.add_argument("--as", dest="actor", required=True)
    opened.add_argument("--case-id", required=True)
    opened.add_argument("--course-group", required=True)
    opened.add_argument("--fingerprint")
    opened.add_argument("--claim", required=True)
    opened.set_defaults(func=cmd_objection_open)
    resolved = objection_sub.add_parser("resolve")
    resolved.add_argument("--as", dest="actor", required=True)
    resolved.add_argument("--objection-id", required=True)
    resolved.add_argument("--resolution", required=True)
    resolved.add_argument("--supports-claim", action="store_true")
    resolved.set_defaults(func=cmd_objection_resolve)

    query = sub.add_parser("query", help="Query pre/post-correction books by receipt id, course group or project")
    query.add_argument("--receipt-id")
    query.add_argument("--course-group")
    query.add_argument("--project")
    query.set_defaults(func=cmd_query)

    summary = sub.add_parser("summary", help="Project voucher and write-off summary")
    summary.add_argument("--project", required=True)
    summary.set_defaults(func=cmd_summary)

    trail = sub.add_parser("trail", help="Dump the full materialized audit view")
    trail.set_defaults(func=lambda _a: _emit(audit_trail()))
    return parser


def cmd_drill(_args: argparse.Namespace) -> int:
    from .drill import run_drill

    report = run_drill()
    return _emit(report)


def cmd_verify(_args: argparse.Namespace) -> int:
    result = verify_chain()
    result["ledger"] = str(LEDGER_PATH)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.get("ok") else 3


def cmd_roles(_args: argparse.Namespace) -> int:
    return _emit(ROLES)


def cmd_grant(args: argparse.Namespace) -> int:
    return _emit(
        grant_voucher(
            parse_actor(args.actor),
            project_id=args.project,
            course_group=args.course_group,
            school=args.school,
            units=args.units,
            note=args.note,
        )
    )


def cmd_freeze(args: argparse.Namespace, freeze: bool) -> int:
    return _emit(set_freeze(parse_actor(args.actor), voucher_id=args.voucher, freeze=freeze, reason=args.reason))


def cmd_register(args: argparse.Namespace) -> int:
    doc = json.loads(Path(args.receipt_file).read_text(encoding="utf-8"))
    return _emit(register_receipt(parse_actor(args.actor), receipt_doc=doc, duplicate_paper_id=args.paper_id))


def cmd_cite(args: argparse.Namespace) -> int:
    return _emit(
        register_citation(
            parse_actor(args.actor),
            run_fingerprint=args.fingerprint,
            citing_receipt_id=args.citing_receipt_id,
            citing_course_group=args.course_group,
            citing_school=args.school,
            paper_id=args.paper_id,
            shared_scope=_words(args.shared_scope),
            note=args.note,
        )
    )


def cmd_writeoff(args: argparse.Namespace) -> int:
    return _emit(
        writeoff_from_receipt(
            parse_actor(args.actor),
            voucher_id=args.voucher,
            run_fingerprint=args.fingerprint,
            requested_word_ids=_words(args.words),
            units=args.units,
            case_id=args.case_id,
        )
    )


def cmd_allot(args: argparse.Namespace) -> int:
    return _emit(
        pre_record_share(
            parse_actor(args.actor),
            run_fingerprint=args.fingerprint,
            project_id=args.project,
            course_group=args.course_group,
            units=args.units,
            word_scope=_words(args.scope),
            note=args.note,
        )
    )


def cmd_merge(args: argparse.Namespace) -> int:
    return _emit(merge_shares(parse_actor(args.actor), run_fingerprint=args.fingerprint, case_id=args.case_id))


def cmd_correct(args: argparse.Namespace) -> int:
    return _emit(
        correct_attribution(
            parse_actor(args.actor),
            writeoff_id=args.writeoff_id,
            reason=args.reason,
            corrected_project_id=args.project,
            corrected_course_group=args.course_group,
            corrected_units=args.units,
        )
    )


def cmd_workshop(args: argparse.Namespace) -> int:
    return _emit(
        admit_workshop(
            parse_actor(args.actor),
            course_group=args.course_group,
            project_id=args.project,
            run_fingerprint=args.fingerprint,
            reason=args.reason,
        )
    )


def cmd_objection_open(args: argparse.Namespace) -> int:
    return _emit(
        open_objection(
            parse_actor(args.actor),
            case_id=args.case_id,
            course_group=args.course_group,
            run_fingerprint=args.fingerprint,
            claim=args.claim,
        )
    )


def cmd_objection_resolve(args: argparse.Namespace) -> int:
    return _emit(
        resolve_objection(
            parse_actor(args.actor),
            args.objection_id,
            resolution=args.resolution,
            evidence_supports_claim=args.supports_claim,
        )
    )


def cmd_query(args: argparse.Namespace) -> int:
    if not (args.receipt_id or args.course_group or args.project):
        raise SystemExit("query needs at least one of --receipt-id / --course-group / --project")
    return _emit(query_books(receipt_id=args.receipt_id, course_group=args.course_group, project_id=args.project))


def cmd_summary(args: argparse.Namespace) -> int:
    return _emit(project_summary(args.project))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FundDeskError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    except Exception as exc:  # permission/value errors are also business refusals
        from .roles import PermissionError as RolePermissionError

        if isinstance(exc, (RolePermissionError, ValueError)):
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            return 2
        raise


if __name__ == "__main__":
    raise SystemExit(main())
