# 架构与核心设计 · Fastener Bolt Query (`fastener_bolt_query`)

- **运行栈**：Python 3.11 标准库（CLI + HTTP JSON API + SQLite WAL）
- **核心机制**：解析公英制混合紧固件查询（含全角与零宽字符）并保留 UTF-8 字节跨度，归一化抗拉/保证载荷等级与粗细牙系列；在同义改写图中执行 Tarjan 强连通分量拆环与受限束搜索并阻断强度降级错代；通过半开 UTC 召回窗及氢脆门禁过滤后，利用局部最大值平移 Softmax 与自由能 OOD 拒识打分，并依托 SQLite WAL 乐观锁发版与 `config_hash` 联动下游三模块缓存失效及审计落账。
- **业务场景**：装备制造采购紧固件选型检索、同义标准改写与低强度错代拦截审单。

## 子系统与模块边界

| 子系统 | 核心职责 | 核心源码 | 单元测试 |
| --- | --- | --- | --- |
| `thread_pitch_lexer` | 公英制牙型分词、全角/零宽清洗与 UTF-8 字节偏置对齐 | `src/fastener_bolt_query/thread_pitch_lexer/contracts.py` `src/fastener_bolt_query/thread_pitch_lexer/pitch_scanner.py` `src/fastener_bolt_query/thread_pitch_lexer/service.py` | `tests/test_thread_pitch_lexer.py` |
| `bolt_grade_norm` | ISO/ASTM/SAE 抗拉/保证载荷等级映射与粗细牙系列判定 | `src/fastener_bolt_query/bolt_grade_norm/contracts.py` `src/fastener_bolt_query/bolt_grade_norm/grade_mapper.py` `src/fastener_bolt_query/bolt_grade_norm/service.py` | `tests/test_bolt_grade_norm.py` |
| `fastener_syngraph` | Tarjan 拆环、受限束搜索改写树与高强向低强错代阻断 | `src/fastener_bolt_query/fastener_syngraph/contracts.py` `src/fastener_bolt_query/fastener_syngraph/rewrite_graph.py` `src/fastener_bolt_query/fastener_syngraph/service.py` | `tests/test_fastener_syngraph.py` |
| `tensile_block_gate` | 半开 UTC 召回窗口过滤、抗拉底线门禁与 12.9 电镀锌氢脆拦截 | `src/fastener_bolt_query/tensile_block_gate/contracts.py` `src/fastener_bolt_query/tensile_block_gate/compliance_guard.py` `src/fastener_bolt_query/tensile_block_gate/service.py` | `tests/test_tensile_block_gate.py` |
| `torque_match_scorer` | 温度校准扭矩匹配、稳定 `logsumexp`/`softmax` 与自由能 OOD 拒识 | `src/fastener_bolt_query/torque_match_scorer/contracts.py` `src/fastener_bolt_query/torque_match_scorer/torque_calibrator.py` `src/fastener_bolt_query/torque_match_scorer/service.py` | `tests/test_torque_match_scorer.py` |
| `bolt_dict_deploy` | SQLite WAL `BEGIN IMMEDIATE` 乐观锁发版、回滚与 `config_hash` 广播 | `src/fastener_bolt_query/bolt_dict_deploy/contracts.py` `src/fastener_bolt_query/bolt_dict_deploy/edition_store.py` `src/fastener_bolt_query/bolt_dict_deploy/service.py` | `tests/test_bolt_dict_deploy.py` |
| `fastener_trace_log` | 改写树与拦截凭证落盘、哈希绑定汇总缓存与原子 JSON 快照 | `src/fastener_bolt_query/fastener_trace_log/contracts.py` `src/fastener_bolt_query/fastener_trace_log/audit_journal.py` `src/fastener_bolt_query/fastener_trace_log/reconciliation.py` `src/fastener_bolt_query/fastener_trace_log/service.py` | `tests/test_fastener_trace_log.py` `tests/test_late_recall_disposition.py` |

## 关键工程约束与不变量

| 约束编号 | 边界场景与工程实现 | 实现位置 | 回归测试 |
| --- | --- | --- | --- |
| INV-01 | `fastener_syngraph`：紧固件标准等价词典存在双向或环形同义边与自环：先用 Tarjan 算法提取 SCC，按字典序秩裁断回边与自环后再构图 | `src/fastener_bolt_query/fastener_syngraph/rewrite_graph.py:83` | `tests/test_fastener_syngraph.py::TestFastenerSyngraph::test_tarjan_scc_breaks_synonym_cycles` |
| INV-02 | `tensile_block_gate`：召回批次生效起止边界时刻判定偏差：解析为 UTC `datetime` 并采用半开区间 `start <= t < end` | `src/fastener_bolt_query/tensile_block_gate/compliance_guard.py:59` | `tests/test_tensile_block_gate.py::TestTensileBlockGate::test_half_open_utc_recall_window_boundaries` |
| INV-03 | `bolt_dict_deploy`：并发部署强度词典时旧会话覆盖新生效版本：SQLite WAL `BEGIN IMMEDIATE` 校验 `expected_version`，不匹配即回滚并抛出 `StaleDictionaryRevisionError` | `src/fastener_bolt_query/bolt_dict_deploy/edition_store.py:183` | `tests/test_bolt_dict_deploy.py::TestBoltDictDeploy::test_optimistic_lock_rejects_stale_edition` |
| INV-04 | `torque_match_scorer`：候选 logits 跨越 `±500` 极端区间：局部最大值平移 `logsumexp` 与 `math.fsum` 求和，与 60 位 `Decimal` 误差 `<1e-6` | `src/fastener_bolt_query/torque_match_scorer/torque_calibrator.py:24` | `tests/test_torque_match_scorer.py::TestTorqueMatchScorer::test_extreme_logits_softmax_decimal_parity` |
| INV-05 | `torque_match_scorer`：非紧固件域外查询（如食品冷链）强行输出高概率螺栓推荐：基于 `-T * logsumexp(logits / T)` 自由能阈值与域信号门控触发 OOD 拒识 | `src/fastener_bolt_query/torque_match_scorer/torque_calibrator.py:61` | `tests/test_torque_match_scorer.py::TestTorqueMatchScorer::test_ood_free_energy_rejects_non_fastener_query` |
| INV-06 | `thread_pitch_lexer`：含全角数字、零宽字符与中文前缀导致高亮偏移错位：维护清洗字符到原串下标及 UTF-8 字节前缀表，还原精确字符与字节跨度 | `src/fastener_bolt_query/thread_pitch_lexer/pitch_scanner.py:156` | `tests/test_thread_pitch_lexer.py::TestThreadPitchLexer::test_multibyte_cjk_fullwidth_zerowidth_utf8_offsets` |
| INV-07 | `fastener_syngraph`：词典改写树无限制展开或把 `10.9`/`A490` 改写为 `8.8`/`A325`：按真实抗拉/保证载荷 MPa 阻断降级改写，并施加 `beam_width` 与 `max_hops` 截断 | `src/fastener_bolt_query/fastener_syngraph/rewrite_graph.py:152` | `tests/test_fastener_syngraph.py::TestFastenerSyngraph::test_beam_width_and_downgrade_blocking` |
| INV-08 | `fastener_syngraph`：词典发版或回滚后下游改写图、门禁与汇总仍命中旧缓存：发版/回滚触发钩子清空三模块缓存，且每次查询核对 `(edition_id, config_hash)` | `src/fastener_bolt_query/fastener_syngraph/service.py:47` | `tests/test_fastener_trace_log.py::TestFastenerTraceLog::test_summary_cache_hit_and_invalidation_on_deploy` |
| INV-09 | `fastener_trace_log`：晚到召回记录命中旧回执时，旧凭据仍被放行或原文被篡改：发版钩子联动历史回执，原文只读并由 `fastener_recall_dispositions` 另记失效依据，回执派生 `releasable=false` 与 `DO_NOT_RELEASE` | `src/fastener_bolt_query/fastener_trace_log/reconciliation.py:61` | `tests/test_late_recall_disposition.py::TestLateRecallDisposition::test_late_recall_revokes_hit_receipt_but_original_row_intact` |
| INV-10 | `bolt_dict_deploy`：追补重试重复作废、空召回表未清空、时窗倒置或未知强度等级被接收：`(receipt_id, batch_id)` 唯一幂等；空表显式清空；校验先于状态变更拒收倒置时窗与未知等级 | `src/fastener_bolt_query/bolt_dict_deploy/edition_store.py:216` | `tests/test_late_recall_disposition.py::TestRecallTableDeployValidation` |
| INV-11 | `fastener_trace_log`：整份作废拖住未命中的规格，或仅标记命中项导致旧凭据继续被引用：回执同时给出放行结论与 `retained_sku_ids`/`unmatched_candidates_carryover_allowed`，未命中候选须复评而非沿用旧凭证 | `src/fastener_bolt_query/fastener_trace_log/audit_journal.py:122` | `tests/test_late_recall_disposition.py::TestLateRecallDisposition::test_unmatched_candidates_carryover_explained` |
