from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ..bolt_grade_norm import BoltGradeNormService
from ..core import (
    CatalogVault,
    EditionNotFoundError,
    RecallWindowValidationError,
    StaleDictionaryRevisionError,
    UnknownStrengthGradeError,
    atomic_write_json,
    canonical_sha256,
    load_bolt_defaults,
)
from .contracts import DictionaryEdition, RecallWindowRule, SynonymEdgeSpec


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_utc_window(ts: str) -> datetime:
    normalized = str(ts).strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise RecallWindowValidationError(f"Invalid recall window timestamp: {ts!r}") from exc
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_recall_windows(recall_windows: list[dict[str, Any]]) -> None:
    """Reject inverted/empty recall windows before any state transition occurs."""
    for item in recall_windows:
        batch_id = str(item.get("batch_id", "")).strip()
        if not batch_id:
            raise RecallWindowValidationError("Recall window requires a non-empty batch_id")
        start = _parse_utc_window(str(item.get("effective_from_utc", "")))
        end = _parse_utc_window(str(item.get("retired_at_utc", "")))
        if start > end:
            raise RecallWindowValidationError(
                f"Recall window inverted for batch {batch_id!r}: "
                f"effective_from_utc {start.isoformat()} is after retired_at_utc {end.isoformat()}"
            )


def _validate_grade(code: str, role: str, grade_canon: Any) -> None:
    normalized = grade_canon.normalize_grade(str(code))
    if not normalized.is_known:
        raise UnknownStrengthGradeError(
            f"Unknown strength grade {str(code)!r} referenced as {role}"
        )


def _validate_strength_grades(
    min_allowed_grade: str,
    synonym_edges: list[dict[str, Any]],
) -> None:
    grade_canon = BoltGradeNormService()
    _validate_grade(min_allowed_grade, "min_allowed_grade", grade_canon)
    for item in synonym_edges:
        _validate_grade(str(item.get("grade", "")), "synonym edge grade", grade_canon)


def _build_rules_payload(
    min_allowed_grade: str,
    synonym_edges: list[dict[str, Any]],
    recall_windows: list[dict[str, Any]],
    allow_metric_imperial_cross: bool,
    block_zinc_12_9_hydrogen_risk: bool,
) -> dict[str, Any]:
    normalized_edges = sorted(
        [
            {
                "src": str(item["src"]).strip(),
                "dst": str(item["dst"]).strip(),
                "grade": str(item["grade"]).strip(),
                "cost": round(float(item.get("cost", 0.1)), 6),
            }
            for item in synonym_edges
        ],
        key=lambda e: (e["src"], e["dst"], e["grade"]),
    )
    normalized_recalls = sorted(
        [
            {
                "batch_id": str(item["batch_id"]).strip(),
                "reason": str(item["reason"]).strip(),
                "effective_from_utc": str(item["effective_from_utc"]).strip(),
                "retired_at_utc": str(item["retired_at_utc"]).strip(),
            }
            for item in recall_windows
        ],
        key=lambda r: (r["batch_id"], r["effective_from_utc"]),
    )
    return {
        "min_allowed_grade": min_allowed_grade.strip(),
        "synonym_edges": normalized_edges,
        "recall_windows": normalized_recalls,
        "allow_metric_imperial_cross": bool(allow_metric_imperial_cross),
        "block_zinc_12_9_hydrogen_risk": bool(block_zinc_12_9_hydrogen_risk),
    }


def _row_to_edition(row: Any) -> DictionaryEdition:
    payload = json.loads(row["rules_json"])
    edges = tuple(SynonymEdgeSpec(**item) for item in payload.get("synonym_edges", []))
    recalls = tuple(RecallWindowRule(**item) for item in payload.get("recall_windows", []))
    return DictionaryEdition(
        edition_id=int(row["edition_id"]),
        edition_tag=str(row["edition_tag"]),
        config_hash=str(row["config_hash"]),
        min_allowed_grade=str(row["min_allowed_grade"]),
        synonym_edges=edges,
        recall_windows=recalls,
        allow_metric_imperial_cross=bool(payload.get("allow_metric_imperial_cross", False)),
        block_zinc_12_9_hydrogen_risk=bool(payload.get("block_zinc_12_9_hydrogen_risk", True)),
        published_at_utc=str(row["published_at_utc"]),
        is_active=bool(row["is_active"]),
    )


class BoltEditionStore:
    """SQLite WAL optimistic-locking store for bolt strength & synonym dictionary editions."""

    def __init__(self, vault: CatalogVault, snapshot_path: str | None = None) -> None:
        self.vault = vault
        self.snapshot_path = snapshot_path

    def ensure_seeded(self) -> DictionaryEdition:
        with self.vault.write_tx() as conn:
            row = conn.execute(
                "SELECT * FROM bolt_dict_editions WHERE is_active = 1 ORDER BY edition_id DESC LIMIT 1"
            ).fetchone()
            if row is not None:
                return _row_to_edition(row)

            defaults = load_bolt_defaults()
            edges = list(defaults.get("initial_synonym_edges", []))
            recalls = [
                {
                    "batch_id": "LOT-2026-RECALL-99",
                    "reason": "BATCH_RECALLED_HYDROGEN_EMBRITTLEMENT",
                    "effective_from_utc": "2026-12-01T00:00:00Z",
                    "retired_at_utc": "2026-12-31T00:00:00Z",
                }
            ]
            rules_payload = _build_rules_payload(
                min_allowed_grade="8.8",
                synonym_edges=edges,
                recall_windows=recalls,
                allow_metric_imperial_cross=bool(defaults.get("allow_metric_imperial_cross", False)),
                block_zinc_12_9_hydrogen_risk=bool(defaults.get("block_zinc_12_9_hydrogen_risk", True)),
            )
            tag = str(defaults.get("default_edition_tag", "ed-2026.12-r1"))
            cfg_hash = canonical_sha256({"edition_tag": tag, "rules": rules_payload})
            now_utc = _utc_now_iso()
            cur = conn.execute(
                """
                INSERT INTO bolt_dict_editions (
                    edition_tag, config_hash, min_allowed_grade, rules_json, published_at_utc, is_active
                ) VALUES (?, ?, ?, ?, ?, 1)
                """,
                (tag, cfg_hash, "8.8", json.dumps(rules_payload, ensure_ascii=False), now_utc),
            )
            ed_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT OR REPLACE INTO bolt_vault_meta (
                    meta_key, active_edition_id, active_config_hash, revision_seq
                ) VALUES ('active', ?, ?, 1)
                """,
                (ed_id, cfg_hash),
            )
            seeded = conn.execute(
                "SELECT * FROM bolt_dict_editions WHERE edition_id = ?", (ed_id,)
            ).fetchone()
            edition = _row_to_edition(seeded)
        if self.snapshot_path:
            atomic_write_json(self.snapshot_path, edition.as_dict())
        return edition

    def get_active_edition(self) -> DictionaryEdition:
        with self.vault.read_conn() as conn:
            row = conn.execute(
                "SELECT * FROM bolt_dict_editions WHERE is_active = 1 ORDER BY edition_id DESC LIMIT 1"
            ).fetchone()
            if row is not None:
                return _row_to_edition(row)
        return self.ensure_seeded()

    def list_editions(self) -> list[DictionaryEdition]:
        self.ensure_seeded()
        with self.vault.read_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM bolt_dict_editions ORDER BY edition_id ASC"
            ).fetchall()
            return [_row_to_edition(row) for row in rows]

    def deploy_edition(
        self,
        expected_version: int,
        edition_tag: str,
        min_allowed_grade: str,
        synonym_edges: list[dict[str, Any]],
        recall_windows: list[dict[str, Any]],
        allow_metric_imperial_cross: bool = False,
        block_zinc_12_9_hydrogen_risk: bool = True,
    ) -> tuple[DictionaryEdition, int, bool]:
        self.ensure_seeded()
        # Reject inverted/empty recall windows and unknown strength grades before
        # touching any state so the active edition is left untouched on failure.
        _validate_recall_windows(recall_windows)
        _validate_strength_grades(min_allowed_grade, synonym_edges)
        rules_payload = _build_rules_payload(
            min_allowed_grade=min_allowed_grade,
            synonym_edges=synonym_edges,
            recall_windows=recall_windows,
            allow_metric_imperial_cross=allow_metric_imperial_cross,
            block_zinc_12_9_hydrogen_risk=block_zinc_12_9_hydrogen_risk,
        )
        cfg_hash = canonical_sha256({"edition_tag": edition_tag.strip(), "rules": rules_payload})
        now_utc = _utc_now_iso()
        recall_table_cleared = False

        with self.vault.write_tx() as conn:
            meta = conn.execute(
                "SELECT active_edition_id, revision_seq FROM bolt_vault_meta WHERE meta_key = 'active'"
            ).fetchone()
            actual_ver = int(meta["active_edition_id"]) if meta else 0
            # Optimistic lock guard: reject stale concurrent writers
            if actual_ver != expected_version:
                raise StaleDictionaryRevisionError(expected_version=expected_version, actual_version=actual_ver)

            # A deployment supplies the full recall table; an empty table replaces
            # (clears) the previous one rather than inheriting stale recall rules.
            previous_row = conn.execute(
                "SELECT rules_json FROM bolt_dict_editions WHERE edition_id = ?", (actual_ver,)
            ).fetchone()
            if previous_row is not None and not rules_payload["recall_windows"]:
                previous_recalls = json.loads(previous_row["rules_json"]).get("recall_windows") or []
                recall_table_cleared = bool(previous_recalls)

            conn.execute("UPDATE bolt_dict_editions SET is_active = 0 WHERE is_active = 1")
            cur = conn.execute(
                """
                INSERT INTO bolt_dict_editions (
                    edition_tag, config_hash, min_allowed_grade, rules_json, published_at_utc, is_active
                ) VALUES (?, ?, ?, ?, ?, 1)
                """,
                (
                    edition_tag.strip(),
                    cfg_hash,
                    min_allowed_grade.strip(),
                    json.dumps(rules_payload, ensure_ascii=False),
                    now_utc,
                ),
            )
            new_id = int(cur.lastrowid)
            next_seq = (int(meta["revision_seq"]) if meta else 0) + 1
            conn.execute(
                """
                INSERT OR REPLACE INTO bolt_vault_meta (
                    meta_key, active_edition_id, active_config_hash, revision_seq
                ) VALUES ('active', ?, ?, ?)
                """,
                (new_id, cfg_hash, next_seq),
            )
            row = conn.execute("SELECT * FROM bolt_dict_editions WHERE edition_id = ?", (new_id,)).fetchone()
            edition = _row_to_edition(row)

        if self.snapshot_path:
            atomic_write_json(self.snapshot_path, edition.as_dict())
        return edition, actual_ver, recall_table_cleared

    def rollback_edition(self, expected_version: int, target_edition_id: int) -> tuple[DictionaryEdition, int]:
        self.ensure_seeded()
        with self.vault.write_tx() as conn:
            meta = conn.execute(
                "SELECT active_edition_id, revision_seq FROM bolt_vault_meta WHERE meta_key = 'active'"
            ).fetchone()
            actual_ver = int(meta["active_edition_id"]) if meta else 0
            if actual_ver != expected_version:
                raise StaleDictionaryRevisionError(expected_version=expected_version, actual_version=actual_ver)

            target = conn.execute(
                "SELECT * FROM bolt_dict_editions WHERE edition_id = ?", (target_edition_id,)
            ).fetchone()
            if target is None:
                raise EditionNotFoundError(f"Edition {target_edition_id} not found")

            conn.execute("UPDATE bolt_dict_editions SET is_active = 0 WHERE is_active = 1")
            conn.execute("UPDATE bolt_dict_editions SET is_active = 1 WHERE edition_id = ?", (target_edition_id,))
            next_seq = (int(meta["revision_seq"]) if meta else 0) + 1
            conn.execute(
                """
                INSERT OR REPLACE INTO bolt_vault_meta (
                    meta_key, active_edition_id, active_config_hash, revision_seq
                ) VALUES ('active', ?, ?, ?)
                """,
                (int(target["edition_id"]), str(target["config_hash"]), next_seq),
            )
            row = conn.execute(
                "SELECT * FROM bolt_dict_editions WHERE edition_id = ?", (target_edition_id,)
            ).fetchone()
            edition = _row_to_edition(row)

        if self.snapshot_path:
            atomic_write_json(self.snapshot_path, edition.as_dict())
        return edition, actual_ver
