# Mavoryx 开发 Phase 0　现状审查和实施计划

2026-12-31 UTC。以主分支 160f12a 为起点，开始工作时 Git 工作区干净。按新任务的编号，[旧阶段一](08-first-phase-development.md)属于研究准备，开发第一阶段是独立可运行的本地 Paper 闭环。

**可以进入 Phase 1。** 目标是验证行情、交易许可、模拟成交与账本的工程行为。策略在开发样本中从 80 降到 40.83 USDT。没有策略上线证据，保持冻结研究协议、留出集和原有八份账本不变。默认离线，联网仅显式请求公开数据，禁止私有账户、签名、Demo、交易所委托与模型写权限。

## 审查与调整

| 已核对项目 | 证据和差异 | 开发决定 |
|---|---|---|
| [生态](01-ecosystem-research.md)、[对比](02-technology-comparison.md)、[架构](05-recommended-architecture.md) | 早期报告写“没有安装运行框架”。[后续复跑](../research/README.md)已在独立环境完成。当前 Python 3.12.14 和 uv 锁可用，75 项测试、24 项子测试、9 项框架测试通过，四组八份账本核验一致 | 保留 Freqtrade 历史研究和 CCXT 间接依赖。主包用 Python 标准库、SQLite 与 pytest，避免把回测全栈变成启动条件 |
| [基线代码](../research/strategies/Baselines.py)、[风控](../research/risk.py) | 已有策略明确要求 BACKTEST。复核本机 Freqtrade 2026.11 的 freqtradebot.py 和 strategy_wrapper.py，入场确认异常可回退到 True。现有回测没有真实深度或部分成交依据 | 不解除回测保护。新需求要求显式拒绝、盘口容量及同事务记账，采用很小的本地市价模拟器。保留一套回测框架，不同时跑 Dry-run，不开发通用撮合所 |
| [Agent OS](03-binance-agent-os-analysis.md)、[PoC](06-poc-results.md) | 匿名 MCP 初始化 401，授权工具、沙盒隔离未测。原生公开行情可独立读。Hummingbot 合约本地模拟未验证 | 禁用 MCP 交易、Hummingbot 与私有 SDK。后续交易所联调单独评审 |
| [风险](04-risk-and-security-review.md)、[验收条件](07-next-steps.md)、[协议](../research/protocol.md) | BTC 公开最低名义额 50 USDT 高于 30 USDT 上限。历史样本中的固定过滤器无法代替运行时规则。回测无止盈，未验证前向管理 | 沿用三币、UTC 15m、12/48 均线、单向单仓、1 倍、80 USDT、单笔 0.40、日限 1.20、止损 1%。另给本地实验加入止盈、组合损失熔断、深度和时效检查，单独记录假设 |
| [新闻和模型](../research/filters.py) | RSS 有去重和首见时间，模型只用过 Mock。旧设计不给工具，新任务要求主动研究 | 新闻独立运行。Phase 2 仅增加可审计的只读工具，建议不影响仓位和风控配置。模型故障对依赖它的策略返回 NO_TRADE |

## 验收顺序

1. 复核 [USDⓈ-M 官方通用说明](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/general-info)和[市场数据目录](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)。12 月 31 日 03:06 UTC 匿名 GET 实取 time、exchangeInfo、SOL 15m klines、premiumIndex、depth、fundingRate，均为 HTTP 200。规则中三币均为 USDT 永续，最低额分别为 50、20、5 USDT。本次市场目录直读未返回可用正文，另对照了官方 SDK 的[行情路径](https://github.com/binance/binance-connector-python/blob/master/clients/derivatives_trading_usds_futures/src/binance_sdk_derivatives_trading_usds_futures/rest_api/api/market_data_api.py)、[深度字段](https://github.com/binance/binance-connector-python/blob/master/clients/derivatives_trading_usds_futures/src/binance_sdk_derivatives_trading_usds_futures/rest_api/models/order_book_response.py)、[结算字段](https://github.com/binance/binance-connector-python/blob/master/clients/derivatives_trading_usds_futures/src/binance_sdk_derivatives_trading_usds_futures/rest_api/models/get_funding_rate_history_response_inner.py)及[先前样本](../poc/evidence/2026-12-30-public-rules.json)。新适配器要求固定白名单，禁用重定向，时钟异常显式失败。
2. 闭合 K 线及盘口校验通过后，逐项验证均线相等、交叉、多空、震荡、缺口、过期、最小额、保证金、价格与数量网格、单笔和组合熔断。仓位只向下取整，最终数量须复核。
3. 本地模拟下一份有效盘口的可成交量，交易计划、拒绝、订单、成交、费用、持仓和保护可追溯。分开决策与监控周期。用固定输入验证重复、部分成交、跳空、结算、重启和写失败。
4. CLI 提供零密钥离线复跑、真实公开观测和独立的本地模拟账本。验证新环境安装、完整回归测试，记录未覆盖场景和命令。无额外常驻服务、远程写操作或策略自动调参。
5. 本轮范围到 Phase 1。随后按顺序处理只读研究 Agent、共用账本的 Web、稳定性验收，最后才评估专用 Binance Demo。真实交易没有入口，未来仍需独立人工审批。
