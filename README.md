> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# Fastener Bolt Query (`fastener_bolt_query`)

装备制造采购公英制螺栓牙型简写查询改写与强度词典版本生效引擎（Python 3.11 纯标准库实现，无第三方依赖）。

## 核心能力

- **公英制牙型与多字节分词 (`thread_pitch_lexer`)**：支持公制 (`M12×1.75`、`Ｍ１０＊１．２５`)、美制 (`UNC 1/2"-13`、`UNF 3/8"-24`)、全角数字及零宽字符清洗，精确保留字符起止与 UTF-8 字节偏置。
- **强度等级与牙距归一化 (`bolt_grade_norm`)**：将国标/ISO (`8.8`/`10.9`/`12.9`)、不锈钢 (`A2-70`/`A4-80`) 与 ASTM/SAE (`A325`/`A490`/`Grade 8`) 映射为最小抗拉强度 (MPa)、保证载荷与粗细牙系列。
- **改写图环路消除与束搜索 (`fastener_syngraph`)**：基于 Tarjan SCC 检测并斩断同义替换环路，采用受限束宽搜索生成选型改写树，并严禁高强度向低强度错代降级。
- **半开合规时窗与氢脆/召回拦截 (`tensile_block_gate`)**：基于 `[effective_from_utc, retired_at_utc)` 半开区间拦截召回批次、低强度替代及 12.9 级电镀锌氢脆风险件。
- **扭矩匹配稳定校准与 OOD 拒识 (`torque_match_scorer`)**：对极端 logits 采用局部最大值平移 `logsumexp`/`softmax`（对齐 60 位 `Decimal`），结合自由能阈值拒绝非紧固件域外查询。
- **SQLite WAL 乐观锁词典换版 (`bolt_dict_deploy`)**：通过 `BEGIN IMMEDIATE` 校验 `expected_version` 实现原子发版/回滚，生成 `config_hash` 并联动下游模块缓存失效。
- **选型改写树与拦截凭证台账 (`fastener_trace_log`)**：记录改写分支、低强度拦截原因码与原子 JSON 快照导出；晚到召回记录经发版联动，对历史回执另记失效依据并给出放行结论（命中项作废、未命中候选可否沿用）。

## 快速运行

```bash
# 运行全部单元测试
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v

# 运行标准选型改写与换版演示
PYTHONPATH=src python3 -m fastener_bolt_query.cli demo

# 运行脏查询、强度错代与陈旧词典冲突退化演示
PYTHONPATH=src python3 -m fastener_bolt_query.cli degraded

# 运行晚到召回记录对历史回执的处置演示
PYTHONPATH=src python3 -m fastener_bolt_query.cli late-recall

# 启动标准库 HTTP API 服务（默认端口 8000，Compose 映射 18501）
PYTHONPATH=src python3 -m fastener_bolt_query.server --host 0.0.0.0 --port 8000
```

## HTTP API 端点

- `GET /healthz`：健康检查与当前词典版本指纹
- `GET /routes`：可用 API 路由清单
- `POST /api/v1/fastener/lex`：公英制牙型分词与 UTF-8 字节跨度解析
- `POST /api/v1/fastener/rewrite`：完整选型改写树、合规拦截与扭矩评分
- `GET /api/v1/fastener/dict/active`：读取当前生效强度词典版本与 `config_hash`
- `POST /api/v1/fastener/dict/deploy`：乐观锁发布新强度词典版本（`recall_windows` 显式传空数组即清空旧召回表；时窗倒置或未知强度等级返回 422）
- `POST /api/v1/fastener/dict/rollback`：回滚词典到指定历史版本
- `GET /api/v1/fastener/audit/recent`：查询近期选型改写与拦截回执，并返回最近一次召回处置汇总与放行策略
- `GET /api/v1/fastener/audit/receipt?receipt_id=...`：按回执查询放行结论、失效依据与未命中候选沿用状态
