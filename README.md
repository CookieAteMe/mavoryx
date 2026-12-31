# Mavoryx — AI-Powered Crypto Trading Agent

Mavoryx 正在开发一个由 Agent 研究市场、Python 独立验证交易计划的合约交易系统。**开发 Phase 1 已能在本机运行 Paper Trading。** 三币公开行情、确定性策略、独立风控和模拟账本已经接通。当前决策只来自技术规则，真实模型和 Web 界面尚未接入。

## 快速开始

在项目目录使用 Python 3.12 和 uv。首次执行 `uv sync --locked` 可能需要联网下载锁定的开发依赖。已有环境可以直接运行后两条。

```sh
uv sync --locked
.venv/bin/python -B -m mavoryx replay --brief
.venv/bin/python -B -m mavoryx status --history
```

离线演练使用明确标记为 `synthetic` 的合成数据。从 80 USDT 开始，预期 2 笔完整交易、5 次成交，余额 79.91362710 USDT。重复执行复用同一账本，不重复交易。该示例只验证程序行为。

运行前两条命令前请先打开代理，它们通过网络只读 Binance USDⓈ-M 公共行情。代理提示写入标准错误流，默认标准输出仍为 JSON。最后一条仅访问本地数据库，无需代理。

```sh
.venv/bin/python -B -m mavoryx market
.venv/bin/python -B -m mavoryx paper --seconds 960 --brief
.venv/bin/python -B -m mavoryx status --source paper --history
```

第二条在前台运行约 16 分钟，覆盖一次收盘边界。没有有效交叉或风险预算不足时可以全程零成交。**进程退出或电脑休眠期间，本地保护暂停。** 重新运行相同的 `paper` 命令会核验并恢复原账本。详见[使用与风险说明](docs/10-paper-core.md)。

## 安全边界

- 当前仅用于技术研究和模拟交易。没有实盘入口，不支持未经人工批准的真实资金交易。
- 不配置或保存 Binance API 凭据，不连接交易账户，不发出签名请求，不向交易所下单或撤单。Paper 委托、成交和资金只存在本机。
- AI 输出只作为研究建议，确定性本地风控规则保留否决权。
- **不承诺盈利。** 回测和模拟结果不代表未来收益。
- **API Key、Secret、Token、账户信息和签名请求不得提交到代码仓库。** 以下离线复核不需要任何密钥。

## 开发状态

| 方向 | 当前进展 |
| --- | --- |
| 市场行情分析与 Binance USDⓈ-M Futures 接入 | 只读三币闭合 K 线、成交量、最新价、标记价、指数价、资金费、盘口和规则。 |
| 新闻及项目公告分析 | 已有新闻 RSS 采集、去重和版本记录。项目公告分析与新闻语义分析待开发。 |
| AI 交易机会识别 | 已用模拟回复验证建议格式、证据引用和异常时转为观望的逻辑。尚未接入真实模型。 |
| 技术指标分析与历史回测 | 四组 Freqtrade 离线基线已通过逐笔对账。原策略在开发样本上亏损，尚无盈利证据。 |
| 独立交易风险控制 | 在提出计划和模拟成交时分别验证预算、规则、持仓与损失限制。平仓只能减少已有敞口。 |
| Paper Trading | 本地 1 倍单仓，按新盘口分档模拟成交、费用与止盈止损，SQLite 保存并复算。与 Freqtrade 回测和 Binance Demo 隔离。 |
| Telegram 通知 | 规划中，尚未接入。 |

## 离线复核

完成环境同步后，在项目根目录运行基础测试和已有 Mock 研究样例。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --locked --offline pytest -p no:cacheprovider -q
uv run --locked --offline python -B poc/offline_review.py
```

核心包 `mavoryx` 只依赖 Python 标准库。基础测试、离线演练和 Mock 均不访问交易所，也不需要独立的 Freqtrade 环境。

## 研究资料

- [Phase 0 审查](docs/09-phase-0-review.md)记录技术取舍和旧报告的适用范围。
- [Phase 1 使用指南](docs/10-paper-core.md)说明成交模型、风控、恢复方式与验收结果。
- [调研报告](docs/)介绍技术选型和验证边界。
- [PoC 复跑说明](poc/README.md)列出离线样本及可选的公开网络检查。
- [基线实验协议](research/protocol.md)说明回测假设。研究记录应包含数据来源、UTC 时间、校验和、运行环境及数据质量检查结果。
- [早期研究结果](docs/08-first-phase-development.md)汇总回测表现、逐笔风控审计和未验证范围。
- [研究复跑指南](research/README.md)包含独立 Freqtrade 环境与数据归档步骤。
- [Phase 2 只读研究 Agent](docs/11-phase2-readonly-research-agent.md)说明离线入口、契约和安全回退。
