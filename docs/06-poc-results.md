# Mavoryx 项目调研｜06　PoC 验证结果

观测时间为 2026-12-29 至 2026-12-30 UTC。主机为 macOS Apple Silicon，项目复核环境为 Python 3.12.14、uv 0.12.5 和 pytest 9.2.0。没有连接真实 Binance 账户、创建密钥、发起签名调用、下单、撤单或划转。生产公开市场接口只用于无认证的行情和规则对照。

## 状态一览

| 项目 | 已实际验证 | 文档或源码确认 | Mock 或仍未验证 |
|---|---|---|---|
| 1　Agent OS | 禁用的 Codex 配置可解析，匿名初始化 401，公开资源描述 200 | MCP 接入、授权范围、USDⓈ-M 与 Agentic 子账户 | 无安全授权会话。实际工具清单、行情、余额、持仓、审批、限频和 Demo 路由均未测 |
| 2　Binance Demo | 三币价格、15m K 线、规则、标记价、指数价、资金费历史。BTC OI、深度与行情流 | 私有账户、订单、Algo 和用户流接口存在 | 无专用 Demo 凭据，账户、查单、撤单、交易、保护单与恢复未测 |
| 3　市场和新闻 | 三批早期 JSONL、一次 RSS 429、七个来源的复查、两批真实新闻去重和公开历史压缩包校验 | 公告流签名和统计接口窗口 | 时间异常等用夹具测试。未做长期采集、事件归因、新闻回测或收益评估 |
| 4　模型 | 本地以真实历史标题和市场记录构造输入，执行响应校验 | 模型身份、API、计费和输出形式 | **仅 Mock**。无可用的授权模型凭据，没有向 OpenAI 或 Jev 发送请求 |

[复跑说明](../poc/README.md)列出离线命令和网络访问范围。[固定源码核查摘录](../poc/evidence/2026-12-30-source-audit.json)含 23 个检查项的来源、文件摘要、行号及关键字段。源码存在不能替代安装或运行验证。

## 1　Binance Agent OS

按[官方开发指南](https://developers.binance.com/en/docs/agent-native/mcp-server/agentic)使用托管端点。隔离的临时 `CODEX_HOME` 读取[禁用配置](../poc/binance-mcp.disabled.toml)，`codex mcp get binance-mcp-server --json` 显示 Streamable HTTP、`enabled=false` 和 `enabled_tools=[]`。未改动用户的常用 Codex 配置。该列表是本地白名单。

12 月 30 日约 02:04 UTC，无凭据的 MCP `initialize` 返回 [HTTP 401 及 Bearer 质询](../poc/evidence/2026-12-30-agent-os-anonymous-init.json)。读取质询指向的[公开 OAuth 资源描述](../poc/evidence/2026-12-30-agent-os-oauth-resource-metadata.json)返回 200。只核实了资源地址和授权服务器。未发起登录、请求令牌、列出工具或调用工具。

文档将市场数据列为公开项，但本次网关握手仍需授权。原生 REST 的 BTC 行情验证不能替代 MCP 行情验证。官方确认流程与产品说明的证据边界在 [Agent OS 专题](03-binance-agent-os-analysis.md)。

## 2　USDⓈ-M Demo

### 公开 REST

| 端点或场景 | 实测记录 | 解释 |
|---|---|---|
| `/fapi/v1/time`、`/fapi/v1/exchangeInfo` | [早期矩阵](../poc/evidence/market-endpoint-matrix.json)和[复测规则](../poc/evidence/2026-12-30-public-rules.json) | 两者均可读，三币有交易规则。`exchangeInfo.serverTime` 与独立时钟有差异。官方 SDK 的字段说明要求忽略它，用 `/time` 校时，无法据该差值判断规则已过期 |
| `/fapi/v1/klines`、早期 `/fapi/v1/ticker/price`、`/fapi/v1/premiumIndex` | [22:11 UTC 快照](../poc/evidence/2026-12-29T2211Z.jsonl) | 三币有 15 分钟闭合 K 线与价格字段。当前脚本已切换到 v2 最新价 |
| `/fapi/v2/ticker/price`、`/fapi/v1/premiumIndex`、`/fapi/v1/fundingRate?limit=1` | [Demo 与生产公开规则和价格](../poc/evidence/2026-12-30-public-rules.json) | 三币按环境各取价格、标记信息与历史结算记录。BTC 步长有差异，见[小资金压力算例](04-risk-and-security-review.md) |
| `/fapi/v1/openInterest`、`/fapi/v1/depth` | 早期矩阵中 BTC 返回 200 和结构化字段 | 只验证当前 OI 和浅盘口，未验证连续订单簿 |
| `/futures/data/openInterestHist`、`/futures/data/takerlongshortRatio` | Demo 返回 HTTP 200 和两字节文本 `ok`，生产公开对照得到 JSON | 解析时应判为数据不可用。旧候选名 `takerBuySellVol` 在生产公开请求返回 404。不能把无数据填成 0 |
| Hummingbot 测试网主机 | [旧测试网公开对照](../poc/evidence/2026-12-30-legacy-testnet-public-matrix.json)中 `testnet.binancefuture.com` 可读时间、规则、BTC K 线、标记信息及深度 | 确认主机可达，未运行 Hummingbot，也未检验私有权限 |

### WebSocket

[分路首帧记录](../poc/evidence/2026-12-30-routed-streams.json)由[只读脚本](../poc/public_stream_check.py)产生，使用独立环境的 websockets 16.1.1。四条路径均取得匹配交易对及事件类型的首帧。

| 地址与路径 | 首帧 |
|---|---|
| `demo-fstream.binance.com/market/ws/btcusdt@markPrice@1s` | `markPriceUpdate`，含标记价、指数价、费率 |
| `demo-fstream.binance.com/public/ws/btcusdt@depth5@100ms` | `depthUpdate`，有买卖价量及序号 |
| `stream.binancefuture.com/market/stream?streams=btcusdt@markPrice@1s` | Hummingbot 测试网主机的组合流标记事件 |
| `fstream.binancefuture.com/market/ws/btcusdt@markPrice@1s` | binance-common 测试流主机的标记事件 |

较早的 [Demo 非分路样本](../poc/evidence/2026-12-30-ws-mark-sample.json)和[旧测试网对照](../poc/evidence/2026-12-30-hummingbot-public-ws-sample.json)也收到了单帧。按[官方连接规则](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/Connect)，新接入应使用 `/market`、`/public`、`/private` 对应路径。首帧没有验证吞吐、长连、丢包恢复、私有订阅或 SDK 可用性。

### 私有操作的停止点

没有 Binance Demo 专用授权或可供查询和取消的自有测试订单。未请求账户、余额、持仓、普通单、Algo 单或用户流，未调用测试订单接口。开发阶段建议按[阶段二清单](07-next-steps.md)验证，禁止用生产账户补测。

## 3　真实新闻、行情与历史资料

[采集程序](../poc/binance_public_poc.py)使用 JSONL。共同信封为 `schema_version`、`source`、`kind` 和 `retrieved_at`。行情记录增加标的、交易所时间与数据。新闻记录保存标题、URL、GUID、声明发布时间与错误标识，未知的事件时间为 `null`。

| 原始批次 | 行情记录 | 新闻 | 注意事项 |
|---|---:|---:|---|
| [12 月 29 日 11:03 UTC](../poc/evidence/2026-12-29T1103Z.jsonl) | 9 | 15 | 早期版本未过滤形成中的 K 线，仅用作格式和新闻对照 |
| [12 月 29 日 22:11 UTC](../poc/evidence/2026-12-29T2211Z.jsonl) | 10 | 15 | 1 条时钟加三币各 3 条。每币 1 条 K 线记录内含 2 根闭合 K 线 |
| [12 月 29 日 22:13 UTC](../poc/evidence/2026-12-29T2213Z.jsonl) | 10 | 0 | [错误摘要](../poc/evidence/2026-12-29T2213Z-summary.json)保留 RSS 429。摘要的输出路径已校正到归档名，成功行情留存 |

早期三个批次的行情采集时间以整批起点为准，不能据此计算逐请求延迟。更新后的脚本在每个响应后记录时间，并对新文件使用排他创建。新闻出错时保留已获取行情并标记失败。PoC 没有运行常驻任务。

**去重与时间。** [离线回放](../poc/evidence/2026-12-30-offline-review.json)按来源和 GUID 对两批各 15 条的实取新闻去重，第二批有 11 条已出现，新增 4 条，共 19 个 GUID 和 19 个对应规范 URL。最新条目的抓取时文章年龄分别为 237.72 和 180.20 分钟。这只反映两次抓取的文章年龄，无法推定 RSS 分发延时或事件发生时间。跨媒体语义去重仍待研究。

[七源复查](../poc/evidence/2026-12-30-public-feeds.json)的 RSS 条目数分别为 Bitcoin Core 125、Ethereum Foundation 655、Solana Status 25、CoinDesk 15、Cointelegraph 30、The Block 20、美联储 20。均为无认证访问。Cointelegraph 和 The Block 早先遇到 403，复查成功，不能据此承诺持续可用。时间字段存在也不证明精确到分钟。

**公开历史档案。** [Binance Vision 样本](../poc/evidence/2026-12-30-archive-check.json)验证了 2026-12-20 BTCUSDT 的 USDⓈ-M 日档。15m K 线包和 metrics 包均与官方 CHECKSUM 一致，分别有 96 行和 288 行。[时间网格复核](../poc/evidence/2026-12-30-metrics-grid.json)发现 metrics 最后一行是 23:40，最大时点为 23:55。288 个时点唯一且覆盖全天 5 分钟网格，文件未按时间完全排序。导入后先排序、查重、检验间隔，再做向后匹配。只验证这一天这个标的，不能推断全部历史完整或当时即可获得最终文件。

## 4　模型输入、输出与异常

[离线脚本](../poc/offline_review.py)从 22:11 批次提取 BTC 闭合价 48062.80 和一条 CoinDesk 标题，隔离成不可信新闻数据并附本地证据编号。固定的 Mock 函数返回结构化观望建议。示例文章已经过期，输出原因 `stale_or_future_news`。错误 JSON、空响应和模拟超时均回到 `observe`。测试还覆盖旧新闻配合方向建议、未知证据、重复 JSON 键、布尔或非有限置信度、错误标的、额外杠杆字段及拒绝响应。

本地恶意标题夹具只验证输入分区、工具列表为空、越权字段会被拒绝。没有测真实模型对提示注入的抵抗力。缺少授权模型凭据，因此没有真实推理、供应商请求、计费、延迟、配额或线上 schema 成功率数据。

## 采集入口复核

本轮使用 Demo v2 最新价接口。[新快照](../poc/evidence/2026-12-30T024055507647Z-public-snapshot.jsonl)含 10 条行情记录和 15 条新闻，生成的[配套摘要](../poc/evidence/2026-12-30T024055507647Z-summary.json)与文件计数一致。三币所留 K 线均为闭合的 15 分钟区间。

另用 22:11 批次的 10 条真实行情记录作为固定输入，在临时目录模拟 RSS 返回 429、空频道、损坏的 XML 和请求超时。四个场景均保留原有 10 条行情，新闻计数为 0，状态为 `partial`。[初次入口检查](../poc/evidence/2026-12-30-collector-smoke.json)保留了当时的输出。旧记录中损坏 XML 的数字 3 来自 XML 解析器，误记在 `http_status` 下。更新后只有 HTTP 异常填写该字段，XML 解析错误单列 `xml_error_code`。四个故障场景已纳入一项离线回归测试，修正未再次请求新闻源。

## 复核范围

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --locked --offline pytest -p no:cacheprovider -q
.venv/bin/python -B poc/offline_review.py
```

本次项目环境通过 **22 项测试**。复核用例在[基础测试](../poc/test_poc.py)和[离线回放测试](../poc/test_review.py)。没有安装或运行 Freqtrade、Hummingbot、CCXT 和交易 SDK。它们的能力依据固定源码及官方文档。没有完成完整策略回测，也没有任何盈利或可上实盘的验证结论。

## 后续开发补记

上述段落记录生态调研时的 PoC 状态。之后已建立独立的 macOS Apple Silicon Freqtrade 2026.11 环境，并用本地校验过的 Binance Vision 档案执行四组离线策略基线和逐笔账本审计。最新测试统计见阶段报告。该开发样本内策略亏损，研究参数和完整限制见[第一阶段结果](08-first-phase-development.md)。本次补记没有执行真实模型 API、Binance 私有 Demo 或真实订单。
