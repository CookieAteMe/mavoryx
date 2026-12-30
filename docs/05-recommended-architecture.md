# Mavoryx 项目调研｜05　推荐架构与实施边界

决策日期为 2026-12-30 UTC。架构目标是让同一笔历史判断可以重现，可以解释为何被否决，也能在无密钥条件下先检验新闻的增量价值。

## 首版只保留一个研究项目

**Python 3.12 + uv + Freqtrade 回测与本地 Dry-run + JSONL / SQLite + pytest。** 一个代码库，按阶段运行本地命令。采集和模型分析作为小模块生成只读特征，无需网络服务。Freqtrade 运行策略，确定性 Python 规则有最终否决权。模型默认关闭，完成基线研究后再接一个只输出建议的 API。

```mermaid
flowchart TD
    M["同一市场的已闭合 K 线、标记价、资金费与规则"] --> S["按 UTC 冻结输入快照"]
    N["新闻与公告"] --> D["去重、版本与首次观测"]
    D --> S
    S --> T["技术基线与数据质量检查"]
    S --> L["可选单模型分析，无交易工具"]
    L --> V["本地校验结构、证据与时效"]
    V --> R["Python 策略与风控"]
    T --> R
    R -->|拒绝或观望| J["记录原因"]
    R -->|模拟通过| F["Freqtrade 回测或 Dry-run"]
    F --> A["绩效、模拟账本、可选通知"]
```

图表示研究路径。交易所 Demo 使用独立测试入口和固定测试意图，没有模型到交易所的直连。后续第一阶段增加了本地 Binance Vision 归档校验、新闻版本记录、独立仓位风控和四组 Freqtrade 离线基线。开发样本基线亏损，因此未启动前向 Dry-run。真实模型和 Binance 私有 Demo 仍未实测，详见[第一阶段结果](08-first-phase-development.md)。

## 复用和自建清单

| 功能 | 直接复用 | 自己开发的最小边界 | 暂缓 |
|---|---|---|---|
| 市场 | [Binance 公共接口](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/general-info)、[历史档案](https://github.com/binance/binance-public-data) | 标记来源环境、校时、缺口和过滤器版本校验 | 全量深度重建、逐笔强平历史 |
| 新闻 | RSS、可核验的项目公告与公开日历 | 事件版本、去重、首次观测、时效与授权记录 | 全网网页抓取、付费聚合、需要签名的公告流 |
| 分析 | [OpenAI 结构化输出](https://developers.openai.com/api/docs/guides/structured-outputs)作为首个候选 | 固定输入、有限输出、校验引用、失败转观望 | Jev 对照、多模型辩论、自主工具调用 |
| 策略和模拟 | [Freqtrade 2026.11](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/exchange/binance.py)及其 CCXT 依赖 | 15m 策略、离线特征对齐、组合风控、回测假设 | Hummingbot、另一套撮合或交易框架 |
| 联调 | [Binance 官方 SDK 19.1.0](https://pypi.org/project/binance-sdk-derivatives-trading-usds-futures/19.1.0/) | 第二阶段的 Demo 地址约束、意图记录、保护单关联和对账 | MCP 交易、实盘接口和主账户访问 |
| 反馈 | Freqtrade SQLite、pytest、可选 Telegram | 拒绝原因、数据质量和模拟差异报告 | 仪表盘和独立监控集群 |

## 第一阶段的输入与时间规则

**研究市场要一致。** 历史回放与本地模拟优先使用合规可访问的生产公开市场数据，无需真实交易账户。只在专门的 Demo 数据集内使用 Demo 市场行情、资金费和 filters。若生产公开数据无法合规取得，使用允许的历史档案，降低结论适用范围。严禁静默切换到另一环境补缺。

- 每个 UTC 15 分钟边界只评估一次。以 `/fapi/v1/time` 校时，确认最后一根 K 线已经闭合。完整性校验包括连续性、时间对齐、交易状态、三币映射与数据时效。订单与风险监控有独立节奏。
- 特征以 `available_at` 排序。新闻使用 `published_at`、`first_seen_at`、`retrieved_at`、`event_occurred_at`，模型补充 `analysis_completed_at`。首次看到某一修订版的时间另记。未知事件时间保持空值，不能用发布时间替代。
- 在特征适用的分支内，`available_at` 取所有实际依赖就绪时间的最大值。只允许 `available_at <= decision_at` 的特征参与，拒绝未来、过期和无法确认时区的输入。信号最早用决策后可成交的价格估值。例若新闻 10 点 14 分发布，10 点 16 分才抓到，10 点 15 分的决定不可使用。下一轮仍需满足时效要求。
- 不在策略历史向量化函数里调用模型、读取未来新闻或查询当前账户。旧模型输出按新闻版本、市场快照、模型、提示和 schema 版本缓存，保留失败记录，防止只回放成功样本。技术基线与新闻策略分开运行，新闻失败不得把后者临时切成技术策略。

## 模型只返回研究建议

符合本地约束的示例，内容为 Mock。

```json
{
  "action": "observe",
  "symbol": "BTCUSDT",
  "confidence": 0.0,
  "evidence_ids": ["rss:5db42e41-e5d0-493b-86e8-16ad86067d4f"],
  "risk_note": "新闻已过期，无法用于本轮决策"
}
```

允许 `long`、`short`、`observe` 和三种精确标的。置信度为 0 到 1 的有限数值，不接受布尔值。证据需来自本轮输入。自由文本仅作审计，禁止作为程序参数。模型不选择数量、杠杆、止损、环境或权限，也无权修改风险配置。

1. 输入先去掉非必要网页内容，限制体积和长度，标题等放入标记为不可信的数据字段。无浏览、交易、文件或命令行工具。提示中的文字约束仅辅助防护。
2. 即使服务商提供严格 schema，仍校验响应完成状态、拒绝、币种、证据存在性、时间和业务冲突。未知字段、非法 JSON、空响应、超时或异常统一为观望。超过决策截止时间不追单。连续失败暂停模型分支并报警。
3. 暂选 [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)做首轮对照。依据是文档功能和成本。尚无真实调用、速度或交易效果证据。若标题分类在留出样本上已有价值，才用 [TypeSafe Jev](https://docs.typesafe.ai/models)做窄分类比较。维持一个模型调用接口，无需 Agent 框架。

## 确定性风控是独立的许可条件

技术规则先筛市场方向与波动条件，例如只使用已闭合数据计算趋势与波动，新闻模型只增加过滤信息。无有效证据、与策略冲突或数据不全时观望。模型置信度未经校准不能作为仓位比例。

风控从可信快照重新计算可用余额、交易所步长、最小名义额、单笔损失上限、组合净敞口、日内累计损失、连续异常和保护要求。默认拒绝，风险预算缺失时拒绝启动入场。研究可用[80 USDT 试算](04-risk-and-security-review.md)，所有阈值在留出测试前冻结。

Freqtrade 入场列默认 0，仅在校验通过时设置。仓位回调失败返回 0，入场复核失败返回 `False`，并在框架可能调高最低金额之后再次校验。禁用加仓、强制入场及不需要的 RPC。由于[回调异常可能返回默认值](02-technology-comparison.md)，不要把策略回调作为未来真实资金的唯一许可机制。

## 存储与部署

- 采集 PoC 用追加式事件或独立 JSONL 快照。小批量新闻、模型输入版本、延迟、拒绝原因保存在本机。发布文件采用临时文件写完后原子替换，读取方校验版本，不能读半份结果。大规模行情可沿用框架历史格式。
- Dry-run 使用框架管理的 SQLite。研究需要跨批唯一约束时，可另建小型 SQLite 索引，保存来源、GUID、版本与首次观测。第二阶段 Demo 的意图和成交单独建库，不修改框架内部表。当前未建交易数据库。
- 各阶段使用不同配置、进程权限和日志路径。首版以 Mac 本机为主，先验证睡眠、重启与断网。工具依赖单独锁定，确认 Apple Silicon 原生依赖可装后再启用框架。可选 Telegram 只发脱敏通知，不接收交易命令。

## 第二阶段的隔离测试入口

[交易所文档](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/general-info)将测试 REST 指向 `https://demo-fapi.binance.com`，流基址为 `wss://demo-fstream.binance.com`。SDK 源码在未提供地址时，REST、WebSocket API、WebSocket Streams 分别回落到生产默认值。[binance-common 4.11.1](https://pypi.org/project/binance-common/4.11.1/)的 REST 测试常量使用 `testnet.binancefuture.com`，订阅流使用 `fstream.binancefuture.com`。主机有公开响应不能证明私有会话等价。

本项目选择显式配置文档中的 Demo REST 和订阅流，禁用未使用的 WebSocket 下单 API。发出请求前核对协议、完整主机、端口、路径和环境，拒绝重定向及自动回退。测试时暂停 Freqtrade 交易循环，保证同一意图只有一个处理方。此处为项目隔离选择。

## 未来实盘审批

首版没有实盘入口。若以后获独立批准，建议复用已通过 Demo 验收的单一原生适配器设计，重新验证生产规则。审批人在独立界面核对环境、账户、币种、方向、价格边界、数量、费用、最大风险、止损与有效期。授权绑定精确意图、一次性使用，超时、参数变化或风险重检失败均拒绝。撤单、改单、保护单和紧急减险的审批与人工接管流程同样要有明确覆盖。若逐笔审批和保护单时效无法同时满足，继续模拟。
