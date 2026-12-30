# Mavoryx 项目调研｜03　Binance Agent OS 与 MCP

核查日期为 2026-12-30 UTC。**项目决定为首版禁用，未来优先评估人工只读查询。** Binance 负责身份、授权和交易所资源接入。15 分钟调度、历史研究、账户对账、风控与逐笔审批需要项目自己控制。

## 先区分产品、协议和交易所

[Agent OS 入口](https://www.binance.com/en/agent-os/)是产品入口。[MCP 目录](https://developers.binance.com/en/docs/agent-native/mcp-server)列出 Binance MCP Server。[开发指南](https://developers.binance.com/en/docs/agent-native/mcp-server/agentic)和[可机读版本](https://developers.binance.com/en/docs/agent-native/mcp-server/agentic.md)说明桌面客户端连接托管 HTTP 端点 `https://agent.binance.com/mcp/agentic`，通过浏览器完成 OAuth 与权限选择。指南列举 Codex、Claude、ChatGPT 等受支持客户端，无需自行部署服务器或把交易所 API Secret 粘贴给模型。

交易所原生 API 是另一条接入路径。原生接口支持某个订单字段，不能据此推定 MCP 暴露了相同字段。以下只列官方范围和示例，尚未获得经授权的 `tools/list`。

| 要核查的能力 | 文档明确说明 | 未说明或尚未证实 |
|---|---|---|
| USDⓈ-M | Trade 范围列出 Spot、Margin、Convert、USDⓈ-M 与 COIN-M Futures | 具体个人账户和地区是否可使用该产品 |
| 市场工具 | Market data 列出 ticker、订单簿、K 线和资金费率。示例询问 BTCUSDT 价格及 24h 变化 | 每种工具是否支持三币 15m、历史分页、标记价、指数价、OI、强平和历史成交。没有实际工具名或参数表 |
| 账户与仓位 | Account 可读 Agentic 子账户余额、持仓、账单，可选主账户只读视图 | 可用保证金、风险档位、持仓模式及各字段的精度和刷新时效 |
| 订单查询和撤单 | 指南演示下单后查询成交状态，确认流程包含撤单 | 示例以现货为主。USDⓈ-M 的普通单及 Algo 单按 ID 查询、历史窗口、批撤和部分成交回报未确认 |
| 开仓与平仓 | 官方声明可以授权合约交易 | 无法确认单向或双向开仓、只减仓平仓、`positionSide` 和全平工具是否独立提供。方向相反的一笔订单可能反向开仓 |
| 止损、止盈、条件单 | 本次可读指南未给出可验证的 USDⓈ-M 专用参数表 | 托管止损、触发价源、追踪止损、联动取消、触发后子订单与拒绝事件均未知 |
| Demo / Testnet | 指南描述 Agentic 账户和真实资金风险 | 未确认 Demo 开关、专用端点、模拟余额或测试网隔离。默认不授权 |
| 工具频率 | 账户授权范围与产品资格限制工具可用性 | 没有核实网关每分钟调用数、并发、费用、令牌寿命和无人值守 SLA。不能直接套用 Futures REST 权重 |

## 确认、权限与资金隔离

**审批应由本项目独立控制。** 开发指南的示例要求客户端先复述并等待用户批准，范围包含下单、撤单及子账户钱包间划转。此前查阅的 [Support FAQ](https://www.binance.com/en/support/faq/detail/7a6e676e36fb455d96478932cb12d9f3)对确认覆盖范围使用更保守的表述。[Academy 产品说明](https://www.binance.com/en/academy/articles/how-binance-agent-os-is-changing-crypto-trading)涉及逐笔批准与授权后自主执行选项，[介绍博客](https://www.binance.com/en/blog/ecosystem/5991233187660196794)强调外部 Agent 的作用。复查时这些产品网页的直接 HTTP 请求返回 202 空正文，相关产品描述仅作待复核线索。当前可复读的直接依据是 MCP 开发指南。

产品层可配置选项、特定客户端工作流和服务端拦截是三个问题。没有证据证明所有客户端都强制逐单确认，也没有本次环境能无人值守连续交易的证据。即使以后存在免确认选项，本项目未来真实交易也必须逐笔经过模型之外的人工审批。

- **子账户**。指南将账户类型标作 `Agentic virtual sub`。用户负责从主账户手动注资，Trade 仅在授权产品内工作。Transfer 用于同一个 Agentic 子账户内的钱包之间，代理不能自动从主账户拉取首笔资金。子账户内仍会发生亏损与清算，不能把余额当作每笔风险控制。
- **最小授权**。文档没有提现 scope。原则上仅选必要的市场读取，关闭主账户视图、Trade、Transfer。OAuth 令牌也应视作敏感凭据。修改权限需断开重连。账户持有人可在子账户管理界面核验或断开连接。原生 API Key 需另行限制，OAuth 隔离不会自动应用到其他密钥。
- **紧急停止**。指南描述断开代理并处理该 Agentic 账户的现货、杠杆、合约仓位和订单。FAQ 对不同产品效果有保留，介绍博客主要讲撤权。没有实测一键平仓。撤销访问、撤单、仓位归零三件事分别核验，尤其不能先撤掉唯一保护单再假定持仓已清零。
- **使用资格**。需核实桌面端可见性、所在国家和服务实体、KYC、子账户资格、合约权限与 [Binance 条款](https://www.binance.com/en/terms)。本次未登录，因此不推断个人可用性、资产上限或每日交易上限。

## 实测与停止点

| 层次 | 证据 | 能得出的结论 |
|---|---|---|
| 本地配置实测 | [隔离配置](../poc/binance-mcp.disabled.toml)在临时 `CODEX_HOME` 内由 `codex mcp get binance-mcp-server --json` 读回。`enabled=false`、`enabled_tools=[]` | 仅确认本地能解析禁用配置。空白名单由本地设置，不代表服务器没有工具 |
| 协议实测 | [匿名初始化](../poc/evidence/2026-12-30-agent-os-anonymous-init.json)返回 401 和 Bearer 质询。随后仅获取[公开资源描述](../poc/evidence/2026-12-30-agent-os-oauth-resource-metadata.json)，HTTP 200 | 确认资源 URL 与授权服务器。未登录、未申请令牌、未建立授权会话 |
| 文档与实测的差别 | 指南将 Market data 标为公开且无需认证。本次网关初始化要求授权 | 市场数据本身可公开获取，网关接入另有条件。不能由 401 判定行情需要交易权限，也不能用原生 REST 成功替代 MCP 调用 |
| 因条件不足停止 | 未请求 `tools/list` 或工具调用，没有查询账户或下单 | 可用工具数量、名称、输入输出、具体确认与限频均未测。遇到认证要求即停止 |

## Python 能接到哪一层

[官方 MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)支持 Streamable HTTP，协议层面可构建客户端。这是架构可行性判断。Binance 对自定义 Python 客户端的 OAuth 注册、回调、授权方式和支持范围尚未核实。不能借用其它客户端的身份或凭据，也无需为项目写 OAuth 代理。

若以后有独立、安全的授权测试条件，先由账户持有人确认沙盒标志和产品资格。只申请最小读取范围，分页读取工具清单，记录 schema、权限、版本与只读属性。先验收 BTC 价格与时间，再核对三币 K 线和资金费字段。仅在确认 Demo 且另获授权后核验余额、持仓和订单读取。写操作、确认模式和紧急停止应通过官方说明及另行批准的测试环境核验。无法保证 Demo 隔离时就在此停止。

**职责归属**。人可以选择 MCP 做行情解释和账户检查。Python 负责历史归档、定时、风险预算、失败处理与审计。原生 API 或 SDK 负责明确的 Demo 协议、订单身份、保护单及用户流。研究路径不依赖 MCP 的可用性。
