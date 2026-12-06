from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import FastenerBoltPipeline
from .core import (
    EditionNotFoundError,
    RecallWindowValidationError,
    StaleDictionaryRevisionError,
    UnknownStrengthGradeError,
)

RouteHandler = Callable[[dict[str, Any], dict[str, list[str]]], tuple[int, dict[str, Any]]]


class BoltApiApp:
    """Route controller backing the standard-library HTTP server for fastener queries."""

    def __init__(self, pipeline: FastenerBoltPipeline) -> None:
        self.pipeline = pipeline
        self.route_map: dict[tuple[str, str], RouteHandler] = {
            ("GET", "/healthz"): self.handle_healthz,
            ("GET", "/routes"): self.handle_routes,
            ("POST", "/api/v1/fastener/lex"): self.handle_lex,
            ("POST", "/api/v1/fastener/rewrite"): self.handle_rewrite,
            ("GET", "/api/v1/fastener/dict/active"): self.handle_active_dict,
            ("POST", "/api/v1/fastener/dict/deploy"): self.handle_deploy_dict,
            ("POST", "/api/v1/fastener/dict/rollback"): self.handle_rollback_dict,
            ("GET", "/api/v1/fastener/audit/recent"): self.handle_recent_audit,
            ("GET", "/api/v1/fastener/audit/receipt"): self.handle_receipt_disposition,
        }

    def dispatch(
        self, method: str, raw_url: str, body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        parsed = urlparse(raw_url)
        query_params = parse_qs(parsed.query)
        handler = self.route_map.get((method.upper(), parsed.path))
        if handler is None:
            return HTTPStatus.NOT_FOUND, {"error": "ROUTE_NOT_FOUND", "path": parsed.path}
        try:
            return handler(body, query_params)
        except StaleDictionaryRevisionError as exc:
            return HTTPStatus.CONFLICT, {
                "error": "STALE_DICTIONARY_REVISION",
                "expected_version": exc.expected_version,
                "actual_version": exc.actual_version,
            }
        except EditionNotFoundError as exc:
            return HTTPStatus.NOT_FOUND, {"error": "EDITION_NOT_FOUND", "detail": str(exc)}
        except UnknownStrengthGradeError as exc:
            return HTTPStatus.UNPROCESSABLE_ENTITY, {
                "error": "UNKNOWN_STRENGTH_GRADE",
                "detail": str(exc),
            }
        except RecallWindowValidationError as exc:
            return HTTPStatus.UNPROCESSABLE_ENTITY, {
                "error": "RECALL_WINDOW_INVALID",
                "detail": str(exc),
            }
        except (ValueError, KeyError, TypeError) as exc:
            return HTTPStatus.BAD_REQUEST, {"error": "INVALID_REQUEST", "detail": str(exc)}

    def handle_healthz(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        edition = self.pipeline.dict_deploy.active_edition()
        return HTTPStatus.OK, {
            "status": "healthy",
            "service": "fastener_bolt_query",
            "active_edition_id": edition.edition_id,
            "config_hash": edition.config_hash,
        }

    def handle_routes(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        routes = [{"method": m, "path": p} for (m, p) in sorted(self.route_map)]
        return HTTPStatus.OK, {"routes": routes}

    def handle_lex(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        raw_query = str(body["query"])
        return HTTPStatus.OK, self.pipeline.lexer.tokenize(raw_query).as_dict()

    def handle_rewrite(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        raw_query = str(body["query"])
        req_torque = body.get("requested_torque_nm")
        check_utc = str(body.get("check_time_utc", "2026-12-05T12:00:00Z"))
        result = self.pipeline.process_query(
            raw_query=raw_query,
            requested_torque_nm=float(req_torque) if req_torque is not None else None,
            check_time_utc=check_utc,
        )
        return HTTPStatus.OK, result

    def handle_active_dict(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        return HTTPStatus.OK, self.pipeline.dict_deploy.active_edition().as_dict()

    def handle_deploy_dict(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        active = self.pipeline.dict_deploy.active_edition()
        # Distinguish "field omitted" (inherit active) from "explicitly empty"
        # (clear the recall table). ``body.get(...) or default`` would wrongly
        # restore stale recall windows when an empty list is submitted.
        edges = body["synonym_edges"] if "synonym_edges" in body else [e.as_dict() for e in active.synonym_edges]
        recalls = body["recall_windows"] if "recall_windows" in body else [r.as_dict() for r in active.recall_windows]
        res = self.pipeline.dict_deploy.deploy_edition(
            expected_version=int(body["expected_version"]),
            edition_tag=str(body["edition_tag"]),
            min_allowed_grade=str(body.get("min_allowed_grade", active.min_allowed_grade)),
            synonym_edges=edges,
            recall_windows=recalls,
            allow_metric_imperial_cross=bool(body.get("allow_metric_imperial_cross", False)),
            block_zinc_12_9_hydrogen_risk=bool(body.get("block_zinc_12_9_hydrogen_risk", True)),
        )
        return HTTPStatus.OK, res.as_dict()

    def handle_rollback_dict(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        res = self.pipeline.dict_deploy.rollback_edition(
            expected_version=int(body["expected_version"]),
            target_edition_id=int(body["target_edition_id"]),
        )
        return HTTPStatus.OK, res.as_dict()

    def handle_recent_audit(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        limit = int(query_params.get("limit", ["20"])[0])
        receipts = [r.as_dict() for r in self.pipeline.trace_log.recent_receipts(limit=limit)]
        summary = self.pipeline.trace_log.edition_summary().as_dict()
        return HTTPStatus.OK, {
            "receipts": receipts,
            "summary": summary,
            "last_recall_reconciliation": (
                self.pipeline.trace_log.last_reconciliation.as_dict()
                if self.pipeline.trace_log.last_reconciliation is not None
                else None
            ),
            "release_policy": {
                "invalidated_receipts_are_not_releasable": True,
                "unmatched_candidates_carryover": "见每张回执 unmatched_candidates_carryover_allowed",
            },
        }

    def handle_receipt_disposition(
        self, body: dict[str, Any], query_params: dict[str, list[str]]
    ) -> tuple[int, dict[str, Any]]:
        receipt_id = query_params.get("receipt_id", [""])[0]
        if not receipt_id:
            return HTTPStatus.BAD_REQUEST, {"error": "MISSING_RECEIPT_ID"}
        view = self.pipeline.trace_log.receipt_disposition_view(receipt_id)
        if view is None:
            return HTTPStatus.NOT_FOUND, {"error": "RECEIPT_NOT_FOUND", "receipt_id": receipt_id}
        return HTTPStatus.OK, view


def create_bolt_http_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str | Path | None = None,
) -> ThreadingHTTPServer:
    resolved_db = Path(db_path) if db_path else Path(
        os.environ.get("BOLT_DB_PATH") or Path(tempfile.gettempdir()) / "bolt_catalog.db"
    )
    app = BoltApiApp(FastenerBoltPipeline(resolved_db))

    class RequestHandler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            code, payload = app.dispatch("GET", self.path, {})
            self._send_json(code, payload)

        def do_POST(self) -> None:
            try:
                body = self._read_json_body()
            except json.JSONDecodeError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "BAD_JSON", "detail": str(exc)})
                return
            code, payload = app.dispatch("POST", self.path, body)
            self._send_json(code, payload)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), RequestHandler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fastener Bolt Query HTTP API server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BOLT_PORT", "8000")))
    parser.add_argument("--db-path", default=None)
    args = parser.parse_args()
    server = create_bolt_http_server(host=args.host, port=args.port, db_path=args.db_path)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
