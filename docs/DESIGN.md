# 系统设计文档 · 紧固件螺栓牙型查询改写与强度词典换版（`fastener_bolt_query`）

## 1. 系统定位与架构概览

- **领域**：AI/ML - 搜索与推荐
- **核心机制**：解析公英制混合紧固件查询（含全角与零宽字符）并保留 UTF-8 字节跨度，归一化抗拉/保证载荷等级与粗细牙系列；在同义改写图中执行 Tarjan 强连通分量拆环与受限束搜索并阻断强度降级错代；通过半开 UTC 召回窗及氢脆门禁过滤后，利用局部最大值平移 Softmax 与自由能 OOD 拒识打分，并依托 SQLite WAL 乐观锁发版与 `config_hash` 联动下游三模块缓存失效及审计落账。
- **使用场景**：装备制造采购紧固件选型检索、同义标准改写与低强度错代拦截审单。
- **业务对象与输出**：对象：装备制造采购公英制螺栓牙型简写查询与强度替代词典；结果：规范化紧固件选型改写树与低强度错代拦截单
- **运行与存储基线**：零第三方运行时依赖；持久化采用本地 SQLite WAL 事务与原子 JSON 快照写入，支持只读目录挂载下自动回退临时运行目录。

## 2. 子系统职责与模块边界

各功能子系统采用物理子包隔离，仅通过公开契约（`contracts.py` / `service.py` / `__init__.py`）交互，模块依赖保持严格有向无环图（DAG）。

| 子系统 | 核心职责 | 调用入口 | 关键源码 | 对应测试 |
| --- | --- | --- | --- | --- |
| `thread_pitch_lexer` | 公英制牙型分词、全角/零宽清洗与 UTF-8 字节偏置对齐 | 模块门面 `service.py` | `src/fastener_bolt_query/thread_pitch_lexer/contracts.py` `src/fastener_bolt_query/thread_pitch_lexer/pitch_scanner.py` `src/fastener_bolt_query/thread_pitch_lexer/service.py` | `tests/test_thread_pitch_lexer.py` |
| `bolt_grade_norm` | ISO/ASTM/SAE 抗拉/保证载荷等级映射与粗细牙系列判定 | 模块门面 `service.py` | `src/fastener_bolt_query/bolt_grade_norm/contracts.py` `src/fastener_bolt_query/bolt_grade_norm/grade_mapper.py` `src/fastener_bolt_query/bolt_grade_norm/service.py` | `tests/test_bolt_grade_norm.py` |
| `fastener_syngraph` | Tarjan 拆环、受限束搜索改写树与高强向低强错代阻断 | 模块门面 `service.py` | `src/fastener_bolt_query/fastener_syngraph/contracts.py` `src/fastener_bolt_query/fastener_syngraph/rewrite_graph.py` `src/fastener_bolt_query/fastener_syngraph/service.py` | `tests/test_fastener_syngraph.py` |
| `tensile_block_gate` | 半开 UTC 召回窗口过滤、抗拉底线门禁与 12.9 电镀锌氢脆拦截 | 模块门面 `service.py` | `src/fastener_bolt_query/tensile_block_gate/contracts.py` `src/fastener_bolt_query/tensile_block_gate/compliance_guard.py` `src/fastener_bolt_query/tensile_block_gate/service.py` | `tests/test_tensile_block_gate.py` |
| `torque_match_scorer` | 温度校准扭矩匹配、稳定 `logsumexp`/`softmax` 与自由能 OOD 拒识 | 模块门面 `service.py` | `src/fastener_bolt_query/torque_match_scorer/contracts.py` `src/fastener_bolt_query/torque_match_scorer/torque_calibrator.py` `src/fastener_bolt_query/torque_match_scorer/service.py` | `tests/test_torque_match_scorer.py` |
| `bolt_dict_deploy` | SQLite WAL `BEGIN IMMEDIATE` 乐观锁发版、回滚与 `config_hash` 广播 | 模块门面 `service.py` | `src/fastener_bolt_query/bolt_dict_deploy/contracts.py` `src/fastener_bolt_query/bolt_dict_deploy/edition_store.py` `src/fastener_bolt_query/bolt_dict_deploy/service.py` | `tests/test_bolt_dict_deploy.py` |
| `fastener_trace_log` | 改写树与拦截凭证落盘、哈希绑定汇总缓存、原子 JSON 快照与晚到召回处置联动 | 模块门面 `service.py` | `src/fastener_bolt_query/fastener_trace_log/contracts.py` `src/fastener_bolt_query/fastener_trace_log/audit_journal.py` `src/fastener_bolt_query/fastener_trace_log/reconciliation.py` `src/fastener_bolt_query/fastener_trace_log/service.py` | `tests/test_fastener_trace_log.py` `tests/test_late_recall_disposition.py` |

## 3. 边界条件与可靠性设计

下表汇总系统在数值计算、时间窗口、并发版本、数据隔离及状态同步等关键边界上的工程保护策略：

| 边界场景 | 异常风险与背景 | 工程实现方案 | 代码位置 | 验证测试 |
| --- | --- | --- | --- | --- |
| 同义图与依赖环路检测 (`fastener_syngraph`) | 紧固件标准等价词典存在双向或环形同义边与自环；常见误区：BFS/DFS 无限递归或重复扩展导致超时与死循环 | 先用 Tarjan 算法提取 SCC，按字典序秩裁断回边与自环后再构图 | `src/fastener_bolt_query/fastener_syngraph/rewrite_graph.py:83` | `tests/test_fastener_syngraph.py::TestFastenerSyngraph::test_tarjan_scc_breaks_synonym_cycles` |
| 版本生效时间窗重叠控制 (`tensile_block_gate`) | 召回批次生效起止边界时刻判定偏差；常见误区：使用闭区间 `<= end` 或字符串比较导致过期窗口仍拦截 | 解析为 UTC `datetime` 并采用半开区间 `start <= t < end` | `src/fastener_bolt_query/tensile_block_gate/compliance_guard.py:59` | `tests/test_tensile_block_gate.py::TestTensileBlockGate::test_half_open_utc_recall_window_boundaries` |
| 并发更新乐观锁冲突拦截 (`bolt_dict_deploy`) | 并发部署强度词典时旧会话覆盖新生效版本；常见误区：无版本校验直接更新导致强度底线回退丢失 | SQLite WAL `BEGIN IMMEDIATE` 校验 `expected_version`，不匹配即回滚并抛出 `StaleDictionaryRevisionError` | `src/fastener_bolt_query/bolt_dict_deploy/edition_store.py:183` | `tests/test_bolt_dict_deploy.py::TestBoltDictDeploy::test_optimistic_lock_rejects_stale_edition` |
| 极端得分数值溢出稳定性 (`torque_match_scorer`) | 候选 logits 跨越 `±500` 极端区间；常见误区：直接 `math.exp(x)` 上溢 `OverflowError` 或下溢除零 NaN | 局部最大值平移 `logsumexp` 与 `math.fsum` 求和，与 60 位 `Decimal` 误差 `<1e-6` | `src/fastener_bolt_query/torque_match_scorer/torque_calibrator.py:24` | `tests/test_torque_match_scorer.py::TestTorqueMatchScorer::test_extreme_logits_softmax_decimal_parity` |
| 置信度校准与分布外拒识 (`torque_match_scorer`) | 非紧固件域外查询（如食品冷链）强行输出高概率螺栓推荐；常见误区：仅对少量候选归一化导致任意输入总和为 1 | 基于 `-T * logsumexp(logits / T)` 自由能阈值与域信号门控触发 OOD 拒识 | `src/fastener_bolt_query/torque_match_scorer/torque_calibrator.py:61` | `tests/test_torque_match_scorer.py::TestTorqueMatchScorer::test_ood_free_energy_rejects_non_fastener_query` |
| 多字节混排与偏移映射保真 (`thread_pitch_lexer`) | 含全角数字、零宽字符与中文前缀导致高亮偏移错位；常见误区：先做 `replace`/NFKC 清洗后直接取清洗串下标切片 | 维护清洗字符到原串下标及 UTF-8 字节前缀表，还原精确字符与字节跨度 | `src/fastener_bolt_query/thread_pitch_lexer/pitch_scanner.py:156` | `tests/test_thread_pitch_lexer.py::TestThreadPitchLexer::test_multibyte_cjk_fullwidth_zerowidth_utf8_offsets` |
| 束搜索预算与合法序列约束 (`fastener_syngraph`) | 词典改写树无限制展开或把 `10.9`/`A490` 改写为 `8.8`/`A325`；常见误区：按字符串比较 `"10.9" < "8.8"` 误判且不限束宽 | 按真实抗拉/保证载荷 MPa 阻断降级改写，并施加 `beam_width` 与 `max_hops` 截断 | `src/fastener_bolt_query/fastener_syngraph/rewrite_graph.py:152` | `tests/test_fastener_syngraph.py::TestFastenerSyngraph::test_beam_width_and_downgrade_blocking` |
| 版本与参数变更缓存自动失效 (`fastener_syngraph`) | 词典发版或回滚后下游改写图、门禁与汇总仍命中旧缓存；常见误区：缓存键未绑定 `(edition_id, config_hash)` 或缺少失效广播 | 发版/回滚触发钩子清空三模块缓存，且每次查询核对 `(edition_id, config_hash)` | `src/fastener_bolt_query/fastener_syngraph/service.py:47` | `tests/test_fastener_trace_log.py::TestFastenerTraceLog::test_summary_cache_hit_and_invalidation_on_deploy` |
| 晚到召回与历史回执处置 (`fastener_trace_log`) | 安全部门晚到召回记录到达时旧回执仍在放行，或重写原文破坏审计；常见误区：整份覆盖作废拖住未命中规格、仅标记命中项使旧凭据被继续引用 | 发版钩子联动历史回执，原文只读并另记 `fastener_recall_dispositions`；`(receipt_id, batch_id)` 幂等去重；回执产出 `releasable`/`DO_NOT_RELEASE` 与未命中候选沿用说明 | `src/fastener_bolt_query/fastener_trace_log/reconciliation.py:61` | `tests/test_late_recall_disposition.py::TestLateRecallDisposition` |
| 召回表发布边界 (`bolt_dict_deploy`) | 空召回表未清空旧表、追补重试重复作废、时窗倒置或未知强度等级被接收、回滚复活旧回执 | 空表显式清空；唯一约束幂等；校验先于状态变更拒收；处置独立于版本 | `src/fastener_bolt_query/bolt_dict_deploy/edition_store.py:216` | `tests/test_late_recall_disposition.py::TestRecallTableDeployValidation` |

## 4. 核心不变式与一致性约束

- **版本与缓存一致性**：每次策略、词典、特征契约或权限配置发生发布或回滚，均生成确定性配置指纹并同步失效关联子系统缓存。
- **并发写原子性**：所有状态切换均在 SQLite WAL 事务内执行版本校验与原子落盘，过期提交直接拒绝并保留错误码。
- **数值与边界稳定性**：概率归一化、方差归约与空集指标计算均经过极端值保护，确保无 `NaN` / `Inf` 或除零异常。

## 5. 运行边界与非目标范围

- 本系统定位为单机离线自足的检索/推荐核心引擎（CLI + 标准库 HTTP 服务），不依赖外部消息队列、分布式向量库或第三方 Python 运行时包。
- 持久化状态默认写入本地 SQLite WAL 数据库与原子 JSON 快照文件；容器部署支持纯标准库跨架构（`arm64` / `amd64`）无网运行。
