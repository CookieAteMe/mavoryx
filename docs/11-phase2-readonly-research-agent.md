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

## 公告语义归一化

离线最小版本在 `research.announcements.semantic_evidence(db, symbol, decision_at, limit=8)` 中把当时可用的新闻/公告观测归一化为语义证据，并由 `research.agent.recommend(...)` 实际读取该结果。它复用 `research.news` 的扫描、首见时间和版本选择，因此只会使用 `decision_at` 时已经观测到的版本。发布时间或源事件时间不能替代 `first_observed_at`/`available_at`，后续修订也不会回灌到历史决策。

每条可用语义证据包含稳定字段 `id`、`source`、`story_id`、`announcement_id`、`version_id`、`event_id`、`announcement_text`、`published_at`、`event_time`、`event_time_text`、`event_time_basis`、`first_observed_at`、`available_at`、`asset_symbol`、`asset_basis`、`asset_link_reason`、`event_type`、`polarity`、`confidence` 和 `duplicate_evidence_ids`。标题中若恰有一个显式、带时区的 ISO 8601 时间，`event_time` 归一化为 UTC，同时保留原始 `event_time_text` 和解析依据 `event_time_basis`。缺失、无时区、非法或多候选时间保持 `event_time=null`，不会用发布时间或观测时间补写。

最小规则仅覆盖 BTC/ETH/SOL 的英文显式文本关联，以及 listing/delisting/suspension/resume 和简单市场涨跌措辞。相同资产、事件类型、方向和规范化文本会作为重复公告归并，同时保留全部原始证据 ID。不同事件类型不会误合并。多币种文本、低置信度事件、正负冲突、过期记录、未来/迟到观测都会保守返回观望，不调用模型。

离线示例完全使用代码内 `example.test` 合成 RSS，并明确标记 `license=synthetic`。它不访问网络、付费模型、冻结留出集或交易执行。

```sh
uv run --locked --offline python -B -m research.demo_announcements
uv run --locked --offline python -B -m research.demo_event_time
uv run --locked --offline pytest -p no:cacheprovider -q research/test_announcements.py research/test_agent.py research/test_filters.py research/test_news.py
uv run --locked --offline pytest -p no:cacheprovider -q
```

示例成功路径会输出 `semantic_reason=eligible`，语义证据中的 `event_type=listing`、`asset_symbol=BTCUSDT`、`first_observed_at=2026-12-30T03:10:00.000000+00:00`，以及最终 `recommendation.action=LONG`。该结果只验证确定性规则、时间隔离和 Mock 接口行为，不代表真实模型质量、公告覆盖率或收益。

当前限制包括只解析标题、不解析正文，事件时间只接受完整秒级 ISO 8601 且必须带 `Z` 或数字 UTC 偏移，不识别自然语言日期、时区缩写、日期区间或正文时间；跨来源语义去重只适用于完全一致的规范化文本，币种词典只覆盖三币，冲突处理按当前可用高置信度证据整体观望。这些限制应在引入可授权正文样本和真实模型评估前保持显式。
