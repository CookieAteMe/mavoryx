# Phase 2 单一只读研究 Agent

本阶段提供一个可离线复跑的研究建议入口。它复用现有 15 分钟技术策略、RSS 首见时间、修订版本、时效过滤和 Mock 响应校验。研究 Agent 只返回结构化建议，不连接交易执行，也不改变 `mavoryx` 的风控或 Paper Trading 状态。

## 离线入口

从仓库根目录运行以下命令。示例只使用合成行情、临时 SQLite 新闻库和固定 Mock，不访问网络、不调用付费服务，也不读取 `research-data` 中的历史归档或冻结留出集。

```sh
uv run --locked --offline python -B -m research.demo_agent
```

输出同时包含成功正例和超时反例。`valid.baseline` 是同一闭合 K 线快照上原有技术策略的结果，`valid.action` 是模型过滤后的研究建议。两者分开保留，便于在相同输入条件下复现技术基线。`timeout.action` 必须为 `NO_TRADE`。

## Python 契约

入口为 `research.agent.recommend(db, snapshot, decision_at, model=..., completed_at=..., paper_state=...)`。`snapshot.boundary` 必须与 UTC 15 分钟的 `decision_at` 完全一致。新闻只允许使用该时点前真实观察到的最新版本，并沿用现有 15 分钟扫描新鲜度和 60 分钟发布时间限制。

模型输入限定为同一时点的闭合市场快照、最多八条匹配新闻、可选的 Paper 状态白名单和固定约束。Paper 状态若提供，必须包含不晚于决策时点的 `as_of_ms`。模型没有浏览、文件、命令、交易或配置工具。当前离线版只接受调用方提供的 Mock/模型函数，代码自身不包含供应商客户端。

输出包含 `baseline_action`、完整 `baseline`、最终 `action`、`reason`、`evidence_ids`、模型和工具调用计数。模型方向只有与已有技术方向一致且至少引用一条本轮新闻证据时才能保留，否则研究分支返回 `NO_TRADE`。模型文本 `risk_note` 只作审计信息，不参与数量、杠杆、止损或风控参数。

## 安全回退

以下情况都安全观望并保留技术基线供对照。缺少或过期新闻、新闻扫描失败、市场快照与决策时点不一致、Paper 状态来自未来、模型完成晚于截止时间或早于证据可用时间、超时或异常、非法 JSON/schema、错误币种、未知证据引用，以及模型方向与技术方向冲突。

该接口不创建订单、Reservation、Plan 或账本事件，不调用 `mavoryx.execution`，也不向 `mavoryx.paper.State` 写入状态。现有风险规则和 Paper Trading 行为因此不由研究 Agent 改写。

## 验证

定向正反例和完整基础回归分别运行如下。

```sh
uv run --locked --offline pytest -p no:cacheprovider -q research/test_agent.py research/test_filters.py research/test_news.py
uv run --locked --offline pytest -p no:cacheprovider -q
```

当前版本仍只验证离线 Mock 的接口、证据和失败回退，不声称真实模型质量、延迟、收益增量或真实项目公告语义分析已经得到验证。

## 独立验收基线

独立验收脚本只运行固定 Mock、合成行情和临时 SQLite。它额外校验研究建议前后新闻库内容不变、不会调用 Paper 账本写入口或本地执行撮合入口、模块不暴露下单函数，以及 `baseline` 与同一快照直接运行 `mavoryx.strategy.analyze` 的结果完全一致。

```sh
uv run --locked --offline python -B -m research.accept_phase2
uv run --locked --offline pytest -p no:cacheprovider -q research/test_agent_acceptance.py
```

该独立验收仍属于契约夹具与真实 `recommend` 适配覆盖。它不验证真实模型供应商、真实模型延迟或质量、收益增益、真实公告语义、账户数据或交易所下单链路。

## 公告来源与冲突夹具

下一阶段的离线夹具位于 `research/test_public_notice_acceptance.py`，入口为 `uv run --locked --offline python -B -m research.accept_public_notice_fixtures`。它用明确标为合成的 RSS 样例检查来源/事件标识、发布时间、首次观测和版本观测时点、重复事件去重、币种关联、证据过期、同一事件的冲突版本以及低置信度或模型故障时观望，并保留同条件技术动作作为独立对照。

产品尚未定义公告版本冲突策略、跨币种关系模型和置信度阈值，也没有对应的 `recommend` 接口。`test_pending_product_adapter_contract` 因此保持严格预期失败，提醒集成尚未完成。夹具通过只代表这些离线契约样例通过，不表示产品实现已满足这些契约。
