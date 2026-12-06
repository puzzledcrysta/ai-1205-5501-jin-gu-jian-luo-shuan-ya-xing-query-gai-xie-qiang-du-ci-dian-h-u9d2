from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Iterator


class BoltQueryError(Exception):
    """Base error raised by fastener bolt query subsystem."""


class StaleDictionaryRevisionError(BoltQueryError):
    """Raised when optimistic CAS check fails on dictionary deployment."""

    def __init__(self, expected_version: int, actual_version: int) -> None:
        super().__init__(
            f"Stale dictionary revision: expected={expected_version}, actual={actual_version}"
        )
        self.expected_version = expected_version
        self.actual_version = actual_version


class EditionNotFoundError(BoltQueryError):
    """Raised when rollback or lookup targets an unknown edition id."""


class RecallWindowValidationError(BoltQueryError, ValueError):
    """Raised when a recall window is malformed or inverted (from > retired)."""


class UnknownStrengthGradeError(BoltQueryError, ValueError):
    """Raised when a deployment references a strength grade the engine cannot normalize."""


def canonical_sha256(payload: Any) -> str:
    """Compute deterministic SHA-256 hex digest over JSON-serializable payload."""
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def atomic_write_json(target: str | Path, payload: Any) -> Path:
    """Atomically persist JSON payload via temp file in target directory + os.replace."""
    dest = Path(target)
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, dest)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return dest


def load_bolt_defaults(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load default fastener query configuration JSON."""
    if config_path is not None:
        path = Path(config_path)
    else:
        env_path = os.environ.get("BOLT_CONFIG_PATH")
        if env_path:
            path = Path(env_path)
        else:
            path = Path(__file__).resolve().parents[3] / "configs" / "bolt_query_defaults.json"
    if not path.is_file():
        return {
            "default_edition_tag": "ed-2026.12-r1",
            "beam_width": 4,
            "max_rewrite_hops": 3,
            "softmax_temperature": 1.25,
            "ood_free_energy_cutoff": -0.35,
            "allow_metric_imperial_cross": False,
            "block_zinc_12_9_hydrogen_risk": True,
            "initial_synonym_edges": [],
        }
    return json.loads(path.read_text(encoding="utf-8"))


class CatalogVault:
    """SQLite WAL backing store for fastener dictionary editions and trace receipts."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def open_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), isolation_level=None, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with self.open_conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bolt_dict_editions (
                    edition_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    edition_tag TEXT NOT NULL,
                    config_hash TEXT NOT NULL,
                    min_allowed_grade TEXT NOT NULL,
                    rules_json TEXT NOT NULL,
                    published_at_utc TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS bolt_vault_meta (
                    meta_key TEXT PRIMARY KEY,
                    active_edition_id INTEGER NOT NULL,
                    active_config_hash TEXT NOT NULL,
                    revision_seq INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fastener_trace_entries (
                    receipt_id TEXT PRIMARY KEY,
                    query_text TEXT NOT NULL,
                    edition_id INTEGER NOT NULL,
                    config_hash TEXT NOT NULL,
                    allowed INTEGER NOT NULL,
                    reason_codes_json TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    recorded_at_utc TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fastener_recall_dispositions (
                    disposition_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    receipt_id TEXT NOT NULL,
                    batch_id TEXT NOT NULL,
                    recall_reason TEXT NOT NULL,
                    recall_fingerprint TEXT NOT NULL,
                    edition_id INTEGER NOT NULL,
                    config_hash TEXT NOT NULL,
                    recall_effective_from_utc TEXT NOT NULL,
                    recall_retired_at_utc TEXT NOT NULL,
                    revoked_sku_ids_json TEXT NOT NULL,
                    retained_sku_ids_json TEXT NOT NULL,
                    release_conclusion TEXT NOT NULL,
                    carryover_allowed INTEGER NOT NULL,
                    invalidated_at_utc TEXT NOT NULL,
                    UNIQUE (receipt_id, batch_id)
                );
                CREATE INDEX IF NOT EXISTS idx_trace_entries_query
                    ON fastener_trace_entries (query_text);
                CREATE INDEX IF NOT EXISTS idx_recall_dispositions_receipt
                    ON fastener_recall_dispositions (receipt_id);
                """
            )

    @contextlib.contextmanager
    def write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = self.open_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            with contextlib.suppress(sqlite3.Error):
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @contextlib.contextmanager
    def read_conn(self) -> Iterator[sqlite3.Connection]:
        conn = self.open_conn()
        try:
            yield conn
        finally:
            conn.close()
