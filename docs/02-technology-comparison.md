# Mavoryx 项目调研｜02　技术方案对比与决策

核查日为 2026-12-30 UTC。按相同约束比较三币、15 分钟、单交易所、无密钥研究、小额模拟与后续 Demo。维护成本是按需自写的模块和运行依赖作出的工程判断，没有虚构吞吐或工时。

## 推荐组合

| 方案 | 可复用 | 缺口及成本 | 本项目决定 |
|---|---|---|---|
| Binance Agent OS / MCP | 托管授权、授权范围内的账户读取和交易工具 | 无法从现有资料保证 Demo 隔离和逐笔审批。需要受支持客户端与登录。回测、账本和恢复仍要解决 | 可选人工查询，首版禁用。[专题](03-binance-agent-os-analysis.md) |
| Hummingbot | Binance 永续连接器、成交跟踪、异步 Controller 与 Executor、测试网配置 | 本地模拟对永续的覆盖未证实。需维护异步生命周期、连接器和运行环境 | 当前不引入。出现连续做市或多场所库存管理需求后再评估 |
| **Freqtrade** | 15m 策略、做空、回测、Dry-run、统计、SQLite、通知 | 新闻须外部归档与时间对齐。Binance 适配器禁用 Demo。回调和最低额调整要复核 | **唯一研究及本地模拟框架**。不直接转实盘 |
| CCXT + 原生 API | 统一行情、持仓、订单、限频、Binance 特定参数 | 同一事件易被两套客户端重复处理，状态恢复和风控仍由应用负责 | 仅复用 Freqtrade 内置的 CCXT 依赖，不再独立接一套 |
| Python 单体直接接官方 API | 行情、时间戳、订单字段和环境完全可控，依赖最少 | 自建回测、撮合、账本、资金费和通知维护成本较高 | 自写采集、时间对齐与风控。第二阶段单独复用官方 SDK 验证 Demo，避免自写签名 |

选择依据是先回答新闻有没有增量价值。只用标准库能以极低成本完成采集和事件研究。涉及历史持仓和手续费时，复用 Freqtrade 比从零实现模拟交易更划算。没有证据支持同时运行两套交易框架。

## Freqtrade 2026.11 的可用边界

- [Binance 适配器](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/exchange/binance.py#L49-L89)列出 Futures 的逐仓和全仓组合，支持交易所止损并识别 Algo 触发后的 `actualOrderId`。在该版本中 `supports_demo_trading=False`，注释说明 Demo 是独立市场。[启动校验](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/exchange/exchange.py#L952-L966)会拒绝不支持的 Demo 请求。CCXT 自己有相应接口也不能改变这一点。
- [交易所说明](https://github.com/freqtrade/freqtrade/blob/2026.11/docs/exchanges.md#binance-futures)要求 Binance 合约采用订单簿定价。逐仓用单向、单资产，不能靠 Dry-run 成功推断私有账户设置正确。使用 `BTC/USDT:USDT`、`ETH/USDT:USDT`、`SOL/USDT:USDT`，和 Binance 原始符号间显式映射。
- [策略接口](https://github.com/freqtrade/freqtrade/blob/2026.11/docs/strategy-customization.md)用 `IStrategy`、`can_short=True`、`populate_indicators`、`populate_entry_trend` 与退出规则。外部 Python 模块在回调外生成有时效的特征，按决策时点向后匹配。适用于收盘后判断和事件过滤。若收益只持续几秒，应否定当前 15m 假设。
- [回测](https://github.com/freqtrade/freqtrade/blob/2026.11/docs/backtesting.md)可以导出交易、评估资金曲线并用更细周期近似柱内路径。[前视检测](https://github.com/freqtrade/freqtrade/blob/2026.11/docs/lookahead-analysis.md)有助检查指标，但看不出新闻供应商事后改稿、模型知道后续结果等外部泄漏。[Dry-run](https://github.com/freqtrade/freqtrade/blob/2026.11/docs/configuration.md)使用公开价格和本地模拟仓位，没有真实成交队列、实时冲击和交易所用户流保证。
- [Telegram](https://github.com/freqtrade/freqtrade/blob/2026.11/docs/telegram-usage.md)支持通知和交互命令。研究阶段先本地日志。若要纯通知可单向使用 [Bot API](https://core.telegram.org/bots/api#sendmessage)，不处理入站命令。不要给模型 RPC 或可强制入场的控制权。

### 必须验证的默认行为

| 固定源码证据 | 对风险边界的影响 |
|---|---|
| [运行循环](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/freqtradebot.py#L1116-L1125)和[回测](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/optimize/backtesting.py#L1194-L1204)对 `confirm_trade_entry` 传入 `default_retval=True`。[包装器](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/strategy/strategy_wrapper.py#L28-L65)捕获异常后返回默认值 | 回调抛错可能放行。入场列初始全为 0，先有有效风控结果再产生信号，回调内部捕获异常并显式返回 `False`。未通过故障注入测试前限于研究 |
| [仓位回调](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/freqtradebot.py#L1364-L1384)异常可使用原建议金额。[钱包](https://github.com/freqtrade/freqtrade/blob/2026.11/freqtrade/wallets.py#L408-L453)在不足交易所最低额时可能上调，超过原金额 30% 的上调才被该分支拒绝 | 自定义仓位失败显式返回 0。按最终数量、价格、手续费和止损距离再次检验损失预算，超额即否决。禁用加仓和强制入场通道 |

这些是源码核查。没有导入框架，也没有运行完整策略。故障回退行为是限制其作为真实资金审批边界的关键理由。

## Hummingbot v2.18.0 的适用条件

[Binance 官方连接器说明](https://hummingbot.org/exchanges/binance/)给出 `binance_perpetual_testnet`。文档所说的合约纸交易需要交易所测试账户。另有[本地 paper_trade 默认列表](https://github.com/hummingbot/hummingbot/blob/v2.18.0/hummingbot/client/config/client_config_map.py#L198-L207)，其中 Binance 为现货连接器，未列出 `binance_perpetual`。不能据此宣称本地模拟支持全部保证金、资金费与强平语义。

- [连接器](https://github.com/hummingbot/hummingbot/blob/v2.18.0/hummingbot/connector/derivative/binance_perpetual/binance_perpetual_derivative.py#L116-L127)公开类型为 LIMIT、MARKET、LIMIT_MAKER。[订单跟踪](https://github.com/hummingbot/hummingbot/blob/v2.18.0/hummingbot/connector/client_order_tracker.py)配合成交及订单更新和状态轮询，能复用在途订单管理。断线、重启和私有分支仍需实测。
- [PositionExecutor](https://github.com/hummingbot/hummingbot/blob/v2.18.0/hummingbot/strategy_v2/executors/position_executor/position_executor.py#L520-L551)在客户端计算止损和部分止盈条件，也可以挂限价止盈。程序离线时，本地阈值不会自行发单。尚无证据证明该连接器完整托管 USDⓈ-M Algo 条件单。
- [测试网常量](https://github.com/hummingbot/hummingbot/blob/v2.18.0/hummingbot/connector/derivative/binance_perpetual/binance_perpetual_constants.py#L9-L19)使用 `testnet.binancefuture.com` 和 `stream.binancefuture.com`。公开 REST 和分路 WS 首帧已取到，未启动 Hummingbot 客户端。
- 可在 [V2 Controller](https://hummingbot.org/strategies/v2-strategies/controllers/) 读取外部 JSON 特征并产生执行器动作。原生源码构建涉及 [Cython 与编译依赖](https://github.com/hummingbot/hummingbot/blob/v2.18.0/setup.py)，或维护容器和常驻异步任务。只有三币每刻钟一次，额外复杂度回报有限。

## CCXT 与官方原生 API

[CCXT 4.6.0 的 Binance 源码](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/binance.py)与 [USDM 子类](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/binanceusdm.py)足以覆盖大部分常规能力。统一方法能否正确传递某个组合参数，需要按固定版本做契约测试。

| 需求 | CCXT 复用范围 | 原生语义与决策 |
|---|---|---|
| 交易规则与行情 | `load_markets`、`fetch_ohlcv`、深度、资金费和 OI | 使用交易所原始 filters 校验步长和最小额。保留环境、请求参数和时点 |
| 一般订单 | `create_order`、`fetch_order`、`cancel_order` | 普通单走 `/fapi/v1/order`，创建用 `newClientOrderId`，查询、撤销可按 `origClientOrderId`。超时不能换 ID 盲重发 |
| 止盈止损 | [创建分支](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/binance.py#L8596-L8608)、[查询分支](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/binance.py#L9234-L9245)、[撤销分支](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/binance.py#L10102-L10115)已区分线性条件单 | 无须为所有条件单手写 REST。要验证条件标记、`algoId`、`clientAlgoId`、触发后实际订单和原始事件。项目第二阶段直接用官方 SDK |
| 杠杆和模式 | [统一设置函数](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/binance.py#L13255-L13412)涵盖 `set_leverage`、`set_margin_mode`、`set_position_mode` | 对应 `/fapi/v1/leverage`、`marginType`、`positionSide/dual`。仓位模式可能影响多交易对。默认只核对，不自动切换 |
| Demo | [REST 地址表](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/binance.py#L234-L246)与 `enable_demo_trading(True)` 存在 | Demo 选项与通用 sandbox 不能混用。REST、行情流和用户流地址分别检查，未知即停 |
| WebSocket | [Python ccxt.pro](https://github.com/ccxt/ccxt/blob/v4.6.0/python/ccxt/pro/binance.py)含行情和订单解析，也处理 `ALGO_UPDATE`。该代码公开，仓库采用 [MIT 许可](https://github.com/ccxt/ccxt/blob/v4.6.0/LICENSE.txt) | 无依据为此另列一笔 Pro 许可费。需审查流路由、断线、乱序和原始事件，当前三币无需独立加这一层 |
| 限频和恢复 | 客户端限流可用 | 仍需跨请求统计权重、持久化意图、成交去重和交易所对账。多个客户端各有本地计数，无法自动协调 |

**第二阶段优先原生 SDK，禁止同一意图在 SDK 与 CCXT 之间故障切换。** 用[交易文档](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/trade)和[更新日志](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/change-log)作为校验标准。官方 SDK 缺字段时，先核对版本，再决定是否在同一个适配器中补最小原生调用。若将来真的支持第二家交易所，再重新评估独立 CCXT 层。
