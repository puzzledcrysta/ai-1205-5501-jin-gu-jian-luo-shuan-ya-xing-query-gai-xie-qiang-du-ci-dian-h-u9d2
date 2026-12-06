# 技术契约规范 · `fastener_bolt_query`

## 1. 模块有向无环图（DAG）

```
thread_pitch_lexer (M1) ──┐
bolt_grade_norm (M2) ─────┼──▶ fastener_syngraph (M3) ──┐
                          │                              ├──▶ torque_match_scorer (M5) ──▶ fastener_trace_log (M7)
bolt_dict_deploy (M6) ────┴──▶ tensile_block_gate (M4) ──┘
```

- 跨模块导入仅允许引用兄弟子包的 `__init__.py`、`contracts.py` 或 `service.py`。
- 禁止环形依赖与跨包私有引擎渗透。

## 2. 词典版本与状态传播契约

- 持久化存储采用 SQLite WAL（`PRAGMA journal_mode=WAL`）与 `BEGIN IMMEDIATE` 事务。
- 词典发布请求必须携带 `expected_version`，与数据库当前 `version_id` 不符时立即回滚并抛出 `StaleDictionaryRevisionError`。
- 每次发版或回滚生成确定性 64 位十六进制 `config_hash`（SHA-256），广播至：
  1. `fastener_syngraph`：清空旧 `(edition_id, config_hash)` 改写图缓存并重建 SCC-free 有向图。
  2. `tensile_block_gate`：失效合规窗口规则缓存并重算拦截状态。
  3. `fastener_trace_log`：追加版本生效台账与原子 JSON 快照，并对晚到召回记录联动历史回执处置。
- 召回表发布语义：
  - 发版请求中的 `recall_windows` 是完整召回表；显式传空数组即清空旧表（`recall_table_cleared=true`），不会沿用旧召回规则。
  - 时窗倒置（`effective_from_utc > retired_at_utc`）以 `RecallWindowValidationError` 拒收，校验先于任何状态变更，活动版本保持不变。
  - 未知强度等级（`min_allowed_grade` 或同义边 `grade`）以 `UnknownStrengthGradeError` 拒收。
- 晚到召回与历史回执处置：
  - 命中召回的旧回执不再放行，但原文行（`allowed`、`payload_json`）保持原样；另行追加 `fastener_recall_dispositions` 失效依据。
  - 每个 `(receipt_id, batch_id)` 仅记录一次，同一批次追补重试幂等，不重复作废。
  - 处置记录独立于活动版本，回滚不会复活已失效回执。
  - 回执出具 `effective_release_conclusion` 与 `releasable`；整份不因局部命中而拖住未命中的规格，命中项进入 `revoked_sku_ids`，未命中候选进入 `retained_sku_ids` 并由 `unmatched_candidates_carryover_allowed` 标明能否沿用。

## 3. 核心数据契约

- `BoltTokenSpan`: `raw_text`, `normalized_token`, `kind`, `char_start`, `char_end`, `byte_start`, `byte_end`
- `NormalizedBoltGrade`: `grade_code`, `family`, `tensile_min_mpa`, `proof_load_mpa`, `yield_mpa`, `pitch_series`
- `RewriteBranch`: `source_term`, `target_term`, `target_grade`, `hop_count`, `cumulative_cost`, `path_nodes`
- `ComplianceVerdict`: `allowed`, `reason_codes`, `blocked_candidates`, `window_checked_utc`, `edition_id`
- `TorqueScoreCard`: `candidates`, `probabilities`, `free_energy`, `is_ood`, `temperature`
- `DictionaryEdition`: `edition_id`, `edition_tag`, `config_hash`, `min_allowed_grade`, `rules_payload`, `published_at_utc`
- `InterceptReceipt`: `receipt_id`, `query_text`, `edition_id`, `config_hash`, `allowed`, `rewrite_tree`, `recorded_at_utc`，并派生 `invalidated`, `effective_release_conclusion`, `releasable`, `revoked_sku_ids`, `retained_sku_ids`, `unmatched_candidates_carryover_allowed`
- `RecallDisposition`: `disposition_id`, `receipt_id`, `batch_id`, `recall_reason`, `recall_fingerprint`, `edition_id`, `config_hash`, `recall_effective_from_utc`, `recall_retired_at_utc`, `revoked_sku_ids`, `retained_sku_ids`, `release_conclusion`, `unmatched_candidates_carryover_allowed`, `invalidated_at_utc`
- `RecallReconciliationReport`: `edition_id`, `config_hash`, `receipts_scanned`, `receipts_invalidated`, `dispositions_created`, `duplicates_suppressed`, `recalled_batch_ids`, `revoked_sku_ids`, `retained_sku_ids`, `unmatched_candidates_carryover_allowed`, `dispositions`
