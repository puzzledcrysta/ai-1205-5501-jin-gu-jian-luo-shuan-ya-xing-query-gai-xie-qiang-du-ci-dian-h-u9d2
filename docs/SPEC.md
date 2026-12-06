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
  3. `fastener_trace_log`：追加版本生效台账与原子 JSON 快照。

## 3. 核心数据契约

- `BoltTokenSpan`: `raw_text`, `normalized_token`, `kind`, `char_start`, `char_end`, `byte_start`, `byte_end`
- `NormalizedBoltGrade`: `grade_code`, `family`, `tensile_min_mpa`, `proof_load_mpa`, `yield_mpa`, `pitch_series`
- `RewriteBranch`: `source_term`, `target_term`, `target_grade`, `hop_count`, `cumulative_cost`, `path_nodes`
- `ComplianceVerdict`: `allowed`, `reason_codes`, `blocked_candidates`, `window_checked_utc`, `edition_id`
- `TorqueScoreCard`: `candidates`, `probabilities`, `free_energy`, `is_ood`, `temperature`
- `DictionaryEdition`: `edition_id`, `edition_tag`, `config_hash`, `min_allowed_grade`, `rules_payload`, `published_at_utc`
- `InterceptReceipt`: `receipt_id`, `query_text`, `edition_id`, `config_hash`, `verdict`, `rewrite_tree`, `recorded_at_utc`
