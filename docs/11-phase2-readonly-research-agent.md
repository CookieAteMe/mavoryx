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

## 候选提交合并前验收

从独立测试工作区传入完整 40 位候选提交 SHA，脚本通过 `git archive` 解包到系统临时目录，不切换或覆盖任何工作树。默认将 JSON 汇总和每个测试组的完整输出保存到 `/tmp/mavoryx-candidate-acceptance/<candidate-sha>-<run-id>/`，也可传入 `--evidence-dir` 指定证据目录。

```sh
uv run --locked --offline python -B scripts/accept_candidate.py <full-candidate-sha>
```

机器摘要记录候选 SHA、测试基线 `c3ce7780173e56ace4139269c698ef95daa2936a`、每组命令和计数、失败/待验项目、退出状态及证据路径。缺失测试或产品入口以及严格预期失败会标为待验并返回非零。P0 资金费回归失败也返回非零，不能由 Phase 2 通过抵消。

资金费验收脚本使用本地合成账本和固定费率。纯十进制夹具复算完整两笔资金费 `-0.0443750`、余额 `79.50318125`，以及仅首笔时 `-0.0148750`、余额 `79.53268125`、漏记 `0.0295000`。产品集成回归先写入首笔结算，再模拟第二笔费率延迟后重放完整批次并要求补齐，同时重复重放必须幂等。固定 Phase 1 基线应在该集成断言失败并阻止通过，候选修复通过后才可解除该阻塞。

P0 边界还要求三笔及以上结算时缺中间行必须拒绝，以及合法完整结算批次不能因为后续行情观察时点与末笔结算不在同一秒而被拒绝。结算时点与行情观察时点是两个不同时间语义。已平仓固定夹具单独核对结算前余额 `79.21258775`、完整资金费 `-0.05355`、结算后余额 `79.15903775`，并验证不完整批次不改余额、完整批次重复执行为空且余额不变。

候选提交不包含 Phase 2 时，单候选的 Phase 2 契约状态必须保持待验。兼容性检查在隔离目录中以固定 Phase 2 提交为底，叠加候选的 `mavoryx/paper.py` 和 `tests/test_paper.py`，再加入本分支验收测试。摘要记录组合来源及叠加文件 SHA-256，组合结果不能替代单候选结果。

资金费调度不能把 8 小时当作交易所恒定规则。仓库现有公开历史导入器按每条 `funding_interval_hours` 推进预期结算时点，并允许 1 到 24 小时的正整数间隔，早期架构记录也明确要求按实际结算时点入账而不能固定假设每 8 小时。因此验收额外包含 4 小时间隔的合成用例。若实现无法根据实际调度表示和结算该时点，应保留为 P0 阻塞或明确缩小产品支持范围，不能用 8 小时夹具通过替代动态日程验收。

固定公告事件时间提交为 `c921baea9456728025c6ec160d9e66e3f4e8f36d`，其父提交是 `f6dc47c20bb883c5e9eeff9d0c4ba5699329b11e`，并以 `f7696da3e862c947e626db3fa3df0b896fa45149` 为祖先。`research/test_announcements.py` 直接调用 `semantic_evidence` 与 `research.agent.recommend`，覆盖带时区标题时间 UTC 归一化、时间缺失/歧义/无效/无时区原因、未来计划事件的观测门、晚到与修订版本的历史隔离。独立附加的 `research/test_announcement_candidate_acceptance.py` 扩展跨来源同事件去重、BTC/ETH/SOL 关联、过期/低置信度/冲突观望、可用时点字段和只读账本/技术基线检查。测试输入使用合成 RSS 和固定 Mock，不能证明真实公告内容、事件语义或模型质量。

事件时间解析只接受标题中唯一完整 ISO 8601 日期时间及显式时区。自然语言日期、时区缩写、缺秒时间、时间区间与正文时间未纳入支持范围，解析不确定时保留空值和原因。

对固定公告提交的隔离复跑从 `git archive c921baea9456728025c6ec160d9e66e3f4e8f36d` 建立临时副本，再叠加本分支的公告验收测试。开发给定的定向命令得到 `40 passed`，公告解析与适配测试得到 `20 passed`，组合全量得到 `178 passed, 1 xfailed, 24 subtests passed`。唯一预期失败是旧契约中的 `recommend_public_notices` 尚不存在；本轮实际推荐集成直接覆盖当前 `research.agent.recommend`。`demo_agent`、`demo_announcements`、`demo_event_time` 均离线退出码 0。以上结果只适用于本地合成 RSS、固定 Mock 和上述完整提交。
