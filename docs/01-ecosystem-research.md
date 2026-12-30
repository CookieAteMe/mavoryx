# Mavoryx 项目调研｜01　AI 合约 Agent 技术生态调研

核查日期为 2026-12-30 UTC。接口观测覆盖 12 月 29 至 30 日。结论仅适用于 Binance USDⓈ-M、BTCUSDT / ETHUSDT / SOLUSDT、15 分钟收盘决策与低于 100 USDT 的模拟组合。

## 技术负责人结论

**先做无密钥的策略研究。** 用 Python 3.12、uv 和一个本地项目归档公开行情与新闻，复用 Freqtrade 回测及本地 Dry-run。先跑不含新闻的基线，再评估一款只提供建议的模型。值得自行开发的是新闻可用时间、事件去重、模型输出校验、资金约束和风险否决。先不写撮合引擎，不启用交易工具。

**交易所联调单独进行。** Freqtrade 2026.11 明确禁用了 Binance Demo。研究达标后才用官方 USDⓈ-M Python SDK 进行独立的 Demo 验收，禁用默认生产地址。Agent OS 暂留作人工查询的候选，Hummingbot 暂不引入。

**优先验证数据和最小单。** 两批 CoinDesk 标题共 30 条，按 GUID 只有 19 条。第二批最新一条在抓取时已经发布约 180 分钟。BTC 在本次公开生产行情下按数量步长取整，最低限价单名义额约 96.62 USDT。即使策略判断正确，80 USDT 的示例模拟账户也可能无法执行。详见[风险核算](04-risk-and-security-review.md)和[实测记录](06-poc-results.md)。

阅读顺序建议先看[架构](05-recommended-architecture.md)、[选型取舍](02-technology-comparison.md)，再看 [Agent OS 专题](03-binance-agent-os-analysis.md)和[阶段验收](07-next-steps.md)。

## 生态与维护状态

下表的版本是本次实际核查的固定版本。项目是否维护以正式发布、源码和变更记录判断，持续服务、兼容性和账户资格不在该判断内。

| 项目与一手资料 | 核查依据与现状 | 核心能力及使用位置 |
|---|---|---|
| [Binance Agent OS](https://www.binance.com/en/agent-os/) · [MCP 官方指南](https://developers.binance.com/en/docs/agent-native/mcp-server/agentic) | 托管服务，有开发指南。匿名初始化返回 401，公开资源描述可读取 | OAuth、子账户权限、查询及交易入口。授权工具清单、Demo 和审批执行位置待核 |
| [Binance USDⓈ-M](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/general-info) · [更新日志](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/change-log) | 官方持续发布接口变更，覆盖条件单迁移、用户流和市场流分路 | 交易规则、行情、账户和订单语义的首选依据 |
| [官方 Python SDK](https://github.com/binance/binance-connector-python/tree/master/clients/derivatives_trading_usds_futures) · [19.1.0](https://pypi.org/project/binance-sdk-derivatives-trading-usds-futures/19.1.0/) | PyPI 2026-12-07，Python ≥3.11 且 <3.16。检查了源码及 [binance-common 4.11.1](https://pypi.org/project/binance-common/4.11.1/) | 签名、REST、WebSocket、Algo 订单模型。第二阶段显式指定 Demo，仍需做状态恢复 |
| [Freqtrade](https://www.freqtrade.io/en/stable/) · [仓库](https://github.com/freqtrade/freqtrade/tree/2026.11) | [2026.11](https://pypi.org/project/freqtrade/2026.11/) 于 2026-11-30 发布，Python ≥3.12，有 Binance 专用适配器 | 复用回测、Dry-run、SQLite 模拟账本和可选 Telegram。没有安装运行框架 |
| [Hummingbot](https://hummingbot.org/exchanges/binance/) · [v2.18.0](https://github.com/hummingbot/hummingbot/releases/tag/v2.18.0) | 2026 年 11 月发布记录和固定标签可查，永续连接器包含分路 WS 代码 | 异步订单跟踪、做市、多执行器。测试网主机公开可达，未验证合约本地模拟或私有交易 |
| [CCXT](https://github.com/ccxt/ccxt/tree/v4.6.0) · [Python 4.6.0](https://pypi.org/project/ccxt/4.6.0/) | PyPI 2026-12-29。检查了同步 REST 和 Python Pro 流代码 | Freqtrade 已依赖 CCXT。单一交易所无需再维护一套独立下单客户端 |
| [OpenAI](https://developers.openai.com/api/docs/quickstart) · [TypeSafe](https://typesafe.ai/) | 两家都有可查的开发文档和计费说明。账户模型权限、配额和服务地区未测 | 前者作为受约束的文本分析候选，后者作为事件分类对照，均不接触交易凭据 |

源码检查以固定标签、PyPI 源发行包为准。GitHub 或 PyPI 中出现某个方法只能证明接口定义存在。引用版本和关键代码位置见[对比报告](02-technology-comparison.md)。当前仅运行了本项目小型 Python PoC。

## 数据源取舍

### 新闻、项目和宏观

[12 月 30 日七源检查](../poc/evidence/2026-12-30-public-feeds.json)记录了无凭据请求、RSS 条数、时间字段个数与首条日期。下列计数均为一次返回的条目数。RSS 的免费访问不等同于历史授权、商用授权、全文转发许可或更新时限保证。轮询前须确认条款，遵守缓存与限流要求。

| 官方来源 | 接入与实际结果 | 频率、历史和时间质量 | 决定 |
|---|---|---|---|
| [Binance 公告](https://www.binance.com/en/support/announcement) · [消息格式](https://developers.binance.com/en/docs/products/announcements/announcement) · [连接要求](https://developers.binance.com/en/docs/products/announcements/general-info) | 网页可人工核验。英文 SAPI WebSocket 主题 `com_announcement_en` 需要 Key 及签名，本次没订阅 | 发布时推送，有 `publishDate`、标题和正文。公告时间、规则生效时间分存。未确认匿名全历史 API | 优先人工核验上下架和规则变更。无需为此给首版交易权限 |
| [CoinDesk](https://www.coindesk.com/arc/outboundfeeds/rss/) | 无 Key 实取 15 条，另一次 429 | 滚动窗口，`pubDate` 带时区。重复、回填与更正需归并，历史首见无法重建 | 首版用于验证流程 |
| [Cointelegraph](https://cointelegraph.com/rss) · [The Block](https://www.theblock.co/rss.xml) | 前次记录 403，本轮分别 HTTP 200，30 和 20 条带时间字段 | 按发布更新，完整历史与频率上限未确认。转载可能引用同一事件，部分正文可能受限 | 先用来交叉核验。来源独立性未证实前不给双倍权重 |
| [Bitcoin Core](https://bitcoincore.org/en/rss.xml) · [Ethereum Foundation](https://blog.ethereum.org/en/feed.xml) | 公开 RSS 返回 125 和 655 条 | 版本、升级和项目博文，更新不定期。抽样首条时间落在午夜，须核原公告精度 | 可做升级事件标签，勿把午夜当作分钟级冲击时点 |
| [Solana Status](https://status.solana.com/history.rss) | 公开 RSS 返回 25 条 | 事故进展、恢复与初始报告可能同属一事，窗口稀疏，首项可能很旧 | 作为链上事故标签，不能代表所有生态项目 |
| [美联储日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm) · [新闻稿](https://www.federalreserve.gov/feeds/press_all.xml) | 日历和 RSS 无 Key，新闻稿 20 条 | 计划时间与实际发布时间不同。声明、会议纪要、记者会单独归档 | 先做重大事件时间窗过滤 |
| [BLS](https://www.bls.gov/schedule/2026/home.htm) · [BEA](https://www.bea.gov/news/schedule/) · [FRED](https://fred.stlouisfed.org/releases/calendar) | 公开日程。另测 BLS 2027 页面返回 403，[FRED 发布日 API](https://fred.stlouisfed.org/docs/api/fred/release_dates.html)文档复取超时，API 需注册 Key | CPI、就业、GDP 和 PCE 等按官方日历，按纽约时区转 UTC。初值与修订值应分开，参考 [ALFRED](https://alfred.stlouisfed.org/) 的历史版本 | 没有当时可见的市场预期和首发值，不构造宏观意外指标 |

统一保留来源 ID、原文版本、发布时间、首次观测、每次抓取、事件发生时间及策略可用时间。RSS 只提供部分字段。相同来源按 GUID 和规范 URL 去重，跨媒体再按实体、事件类型、时间窗、原始公告聚类。更正产生新版本，保留旧版以供回放。缺新闻、抓取失败和无新事件分开处理。

### USDⓈ-M 市场数据

依据[官方市场接口](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)、[行情流](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market)、[数据档案](https://github.com/binance/binance-public-data)和[变更日志](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/change-log)。表中公开行情采样均不需账户或 Key，限流与服务可用性仍适用。

| 数据 | 接口与频率 | 历史、实测及优先级 |
|---|---|---|
| 成交价和 15m K 线 | `/fapi/v2/ticker/price`、`/fapi/v1/klines`。按收盘时间取已闭合 K 线 | 三币实取，首版必需。公开日档可回填，实测单日 BTC 96 根。优先 v2 价格接口 |
| 标记价和指数价 | `/fapi/v1/premiumIndex`，标记价流可请求 1 秒更新。历史参考 `markPriceKlines` / `indexPriceKlines` | 三币快照和 BTC 流实取。首版保留基差及风险参考，历史两个专用接口未跑 |
| 资金费 | `premiumIndex` 的费率和下一次资金时间，`/fapi/v1/fundingRate` 的结算记录 | 三币各取一条历史，实际结算时点入账。不能固定假设每 8 小时。SDK 注明小页与 fundingInfo 共享 500 次/5 分钟/IP，大于 200 条时另限 100 次/5 分钟/IP |
| 持仓量 OI | `/fapi/v1/openInterest` 当前值、`/futures/data/openInterestHist` 周期统计 | BTC 当前值可取。后者官方最近 1 个月，缺交易的时段可能略过。生产公开返回 JSON，Demo 本次仅 `ok`。第二批再加 |
| 深度和价差 | `/fapi/v1/depth` 浅快照，`/public` 深度流 | BTC Demo 实取。首版用于估算滑点，只有快照无法还原历史排队。维护本地簿要按[官方序号规则](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly)重建 |
| 主动买卖量 | USDⓈ-M K 线自带主动买入基础币量，总量减该量可得同单位主动卖出量。聚合接口 `/futures/data/takerlongshortRatio` | 15m 先用 K 线，避免新增依赖。聚合端点最近 30 天，和历史 OI 各标注 1,000 次/5 分钟/IP。Demo 仅 `ok`，生产公开可读 |
| 强平 | `<symbol>@forceOrder` 和 `!forceOrder@arr` 是稀疏快照 | 官方 2026 年 4 月修订为每个交易对每 1,000ms 窗口最多推最大一笔。`/fapi/v1/forceOrders` 为个人私有记录。无全市场逐笔历史保证，未订阅，暂缓 |

生产公开行情适合研究真实市场，Demo 用于测试环境联通与执行语义。数据集按环境分开，不把 Demo 报价当作生产历史的下一根 K 线。Binance Vision 日档通常次日可用，月档通常次月首个周一可用。历史归档与实时接收有不同延迟。

## 模型与框架

**第一候选为 OpenAI Responses API 的 `gpt-6-luna`。** [模型页](https://developers.openai.com/api/docs/models/gpt-6-luna)列出 Responses 与结构化输出，[严格模式指南](https://developers.openai.com/api/docs/guides/structured-outputs)限定了适用的 JSON Schema 子集。正常完成且未拒绝时可约束结构，无法保证事件真实、时间正确或置信度校准。拒绝、截断、超时和非法引用都进入观望。没有进行模型请求。

[OpenAI 核查日价格](https://developers.openai.com/api/docs/pricing)中，标准短上下文每百万输入和输出 token 分别为 0.10、0.50 美元。若三币合并、每 15 分钟一次，单次 3,000 输入和 500 总计费输出，单次预算约 0.00055 美元，30 天约 1.584 美元。三币分开且每次同样长度约 4.752 美元。这里只做预算，不含重试、区域和缓存差异，未测实际账单。优先对新增事件去重后再调用。小额研究要把模型开销单列，避免用毛收益掩盖固定成本。

**Jev 身份可核实到 [TypeSafe](https://typesafe.ai/) 的 [System One 模型](https://docs.typesafe.ai/introduction)。** 若所指为其他同名产品，该对应关系仍待确认。[快速开始](https://docs.typesafe.ai/introduction/quickstart)列 `POST https://api.typesafe.ai/v1/systemone`。[Python SDK](https://docs.typesafe.ai/sdk/python)为 [typesafe-sdk](https://pypi.org/project/typesafe-sdk/)，有[官方源码](https://github.com/typesafe-ai/typesafe-sdk-python)。提供 Choice、Score、Noul 和可选 Box 等类型，适合事件标签和概率分布。生成长解释并非其设计目标。

[版本与定价](https://docs.typesafe.ai/models)在核查日将 `jev-latest` 指向 1.14.0，`jev-preview` 指向 1.16.0。1.16.0 同时标为 LTSafe。其输入优惠价为 0.021 美元/百万 token，官方计划于 2027-01-01 00:00 UTC 起恢复 0.042 美元，输出免费。默认每请求 64k、每问题 32k，限额按组织设置。SDK 可自动重试 429，需受决策截止时间限制。尚未核实账号准入、真实延迟和效果。价格低不能说明预测收益更高。

| 方案 | 适用场景 | 当前决定 |
|---|---|---|
| Python 函数和一个模型 API | 采集、提取证据、校验、记录 | 采用，模型没有工具。基线阶段连模型也省去 |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) | 长流程持久化、分支恢复和人工中断 | 目前由本地状态和显式审核满足。出现多步任务再评估 |
| [CrewAI](https://docs.crewai.com/en/introduction) | 多角色协作、任务编排 | 不采用。增加调用次数、延迟和权限面，辩论不提供独立市场证据 |
| [Pydantic AI](https://ai.pydantic.dev/) | 统一模型接入、依赖注入和输出验证 | 暂缓。将来只需数据校验时可单用 Pydantic |

任何未来影响真实资金的工作都要遵守供应商最新[使用政策](https://openai.com/policies/usage-policies/)、交易所条款和当地要求。保留有实质判断能力的独立人工审核。
