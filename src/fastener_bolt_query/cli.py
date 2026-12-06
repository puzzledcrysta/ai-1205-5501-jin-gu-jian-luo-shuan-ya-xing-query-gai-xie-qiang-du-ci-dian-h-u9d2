from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import FastenerBoltPipeline, load_sample_catalog
from .core import StaleDictionaryRevisionError


def _run_demo(db_path: str | None) -> dict[str, Any]:
    root_dir = Path(__file__).resolve().parents[2]
    queries = json.loads((root_dir / "sample_data" / "procurement_queries.json").read_text(encoding="utf-8"))
    catalog = load_sample_catalog(root_dir / "sample_data" / "fastener_catalog_skus.json")

    with tempfile.TemporaryDirectory() as tmp:
        target_db = Path(db_path) if db_path else Path(tmp) / "bolt_demo.db"
        pipe = FastenerBoltPipeline(target_db, snapshot_dir=target_db.parent)
        first_edition = pipe.dict_deploy.active_edition()

        results = [
            pipe.process_query(
                raw_query=q["raw_query"],
                candidates=catalog,
                requested_torque_nm=q.get("requested_torque_nm"),
                check_time_utc=q.get("query_time_utc", "2026-12-05T10:00:00Z"),
            )
            for q in queries
        ]

        # Deploy an updated dictionary edition and verify downstream cache invalidation
        updated_edges = [edge.as_dict() for edge in first_edition.synonym_edges] + [
            {"src": "M12x1.75-10.9", "dst": "GB/T5783 M12x1.75 10.9", "grade": "10.9", "cost": 0.06}
        ]
        deploy_res = pipe.dict_deploy.deploy_edition(
            expected_version=first_edition.edition_id,
            edition_tag="ed-2026.12-r2",
            min_allowed_grade="8.8",
            synonym_edges=updated_edges,
            recall_windows=[r.as_dict() for r in first_edition.recall_windows],
        )
        post_deploy = pipe.process_query(
            raw_query=queries[0]["raw_query"],
            candidates=catalog,
            requested_torque_nm=queries[0]["requested_torque_nm"],
            check_time_utc=queries[0]["query_time_utc"],
        )
        return {
            "mode": "demo",
            "initial_edition_id": first_edition.edition_id,
            "initial_config_hash": first_edition.config_hash,
            "deployed_edition_id": deploy_res.edition.edition_id,
            "deployed_config_hash": deploy_res.edition.config_hash,
            "notified_consumers": list(deploy_res.notified_consumers),
            "query_results": results,
            "post_deploy_result": post_deploy,
            "summary": pipe.trace_log.edition_summary().as_dict(),
        }


def _run_late_recall(db_path: str | None) -> dict[str, Any]:
    """Demonstrate late recall linkage: clear the recall table, release a query,
    then re-submit a recall batch and show the historical receipt disposition."""
    root_dir = Path(__file__).resolve().parents[2]
    catalog = load_sample_catalog(root_dir / "sample_data" / "fastener_catalog_skus.json")

    with tempfile.TemporaryDirectory() as tmp:
        target_db = Path(db_path) if db_path else Path(tmp) / "bolt_late_recall.db"
        pipe = FastenerBoltPipeline(target_db, snapshot_dir=target_db.parent)
        first = pipe.dict_deploy.active_edition()

        cleared = pipe.dict_deploy.deploy_edition(
            expected_version=first.edition_id,
            edition_tag="ed-no-recall",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in first.synonym_edges],
            recall_windows=[],
        )
        released = pipe.process_query(
            raw_query="M12x1.75 10.9 达克罗",
            candidates=catalog,
            check_time_utc="2026-12-05T10:00:00Z",
        )

        late_ed = pipe.dict_deploy.active_edition()
        late = pipe.dict_deploy.deploy_edition(
            expected_version=late_ed.edition_id,
            edition_tag="ed-late-recall",
            min_allowed_grade="8.8",
            synonym_edges=[e.as_dict() for e in late_ed.synonym_edges],
            recall_windows=[
                {
                    "batch_id": "LOT-2026-881A",
                    "reason": "BATCH_RECALLED_LATE",
                    "effective_from_utc": "2026-12-01T00:00:00Z",
                    "retired_at_utc": "2026-12-31T00:00:00Z",
                }
            ],
        )
        view = pipe.trace_log.receipt_disposition_view(released["receipt_id"])
        return {
            "mode": "late-recall",
            "recall_table_cleared": cleared.recall_table_cleared,
            "released_receipt_before_recall": {
                "receipt_id": released["receipt_id"],
                "allowed": released["allowed"],
            },
            "recall_reconciliation": late.recall_reconciliation,
            "receipt_after_recall": view,
        }


def _run_degraded(db_path: str | None) -> dict[str, Any]:
    root_dir = Path(__file__).resolve().parents[2]
    dirty_cases = json.loads((root_dir / "sample_data" / "dirty_bolt_edge_cases.json").read_text(encoding="utf-8"))
    catalog = load_sample_catalog(root_dir / "sample_data" / "fastener_catalog_skus.json")

    with tempfile.TemporaryDirectory() as tmp:
        target_db = Path(db_path) if db_path else Path(tmp) / "bolt_degraded.db"
        pipe = FastenerBoltPipeline(target_db, snapshot_dir=target_db.parent)
        active = pipe.dict_deploy.active_edition()

        case_outputs = []
        for item in dirty_cases["dirty_queries"]:
            case_outputs.append(
                {
                    "case_name": item["case_name"],
                    "outcome": pipe.process_query(
                        raw_query=item["raw_query"],
                        candidates=catalog,
                        check_time_utc="2026-12-05T12:00:00Z",
                    ),
                }
            )

        stale_conflict = False
        try:
            pipe.dict_deploy.deploy_edition(
                expected_version=active.edition_id + 99,
                edition_tag="stale-attempt",
                min_allowed_grade="8.8",
                synonym_edges=[],
                recall_windows=[],
            )
        except StaleDictionaryRevisionError as exc:
            stale_conflict = True
            conflict_msg = str(exc)
        else:
            conflict_msg = ""

        return {
            "mode": "degraded",
            "dirty_case_outputs": case_outputs,
            "stale_version_rejected": stale_conflict,
            "conflict_detail": conflict_msg,
        }


def _run_lex(query_text: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        pipe = FastenerBoltPipeline(Path(tmp) / "bolt_lex.db")
        return pipe.lexer.tokenize(query_text).as_dict()


def _run_deploy_dict(db_path: str, expected_version: int, edition_tag: str, min_grade: str) -> dict[str, Any]:
    pipe = FastenerBoltPipeline(db_path)
    active = pipe.dict_deploy.active_edition()
    res = pipe.dict_deploy.deploy_edition(
        expected_version=expected_version,
        edition_tag=edition_tag,
        min_allowed_grade=min_grade,
        synonym_edges=[e.as_dict() for e in active.synonym_edges],
        recall_windows=[r.as_dict() for r in active.recall_windows],
    )
    return res.as_dict()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fastener_bolt_query", description="Fastener bolt query CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="Run standard fastener rewrite and edition deploy demo")
    p_demo.add_argument("--db-path", default=None)

    p_deg = sub.add_parser("degraded", help="Run dirty query, downgrade block, and stale lock demo")
    p_deg.add_argument("--db-path", default=None)

    p_late = sub.add_parser("late-recall", help="Demonstrate late recall disposition linkage against historical receipts")
    p_late.add_argument("--db-path", default=None)

    p_lex = sub.add_parser("lex", help="Tokenize fastener specification query with byte offsets")
    p_lex.add_argument("--query", required=True)

    p_dep = sub.add_parser("deploy-dict", help="Deploy new fastener strength dictionary edition")
    p_dep.add_argument("--db-path", required=True)
    p_dep.add_argument("--expected-version", type=int, required=True)
    p_dep.add_argument("--edition-tag", required=True)
    p_dep.add_argument("--min-grade", default="8.8")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "demo":
        output = _run_demo(args.db_path)
    elif args.command == "degraded":
        output = _run_degraded(args.db_path)
    elif args.command == "late-recall":
        output = _run_late_recall(args.db_path)
    elif args.command == "lex":
        output = _run_lex(args.query)
    elif args.command == "deploy-dict":
        output = _run_deploy_dict(args.db_path, args.expected_version, args.edition_tag, args.min_grade)
    else:
        parser.error(f"Unknown command: {args.command}")
        return 2
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
