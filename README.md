# Mavoryx — AI-Powered Crypto Trading Agent

Mavoryx 是一个 AI 驱动的加密货币交易 Agent，目前处于早期开发阶段。项目目标是结合公开行情、新闻、项目公告和技术指标识别交易机会，并由独立的风控规则审核建议。现阶段可以用历史快照离线复核行情和新闻数据，模型建议由本地 Mock 生成。

## 安全边界

- 当前仅用于技术研究和模拟交易。没有实盘入口，不支持未经人工批准的真实资金交易。
- 不配置或保存 Binance API 凭据，不连接真实账户，不发出签名请求，不下单、不撤单。
- AI 输出只作为研究建议，确定性本地风控规则保留否决权。
- **不承诺盈利。** 回测和模拟结果不代表未来收益。
- **API Key、Secret、Token、账户信息和签名请求不得提交到代码仓库。** 以下离线复核不需要任何密钥。

## 开发状态

| 方向 | 当前进展 |
| --- | --- |
| 市场行情分析与 Binance USDⓈ-M Futures 接入 | 已有只读公开行情与交易规则采集原型，可离线回放价格和 K 线快照。未接入私有交易接口。 |
| 新闻及项目公告分析 | 已有新闻 RSS 采集、去重和版本记录。项目公告分析与新闻语义分析待开发。 |
| AI 交易机会识别 | 已用模拟回复验证建议格式、证据引用和异常时转为观望的逻辑。尚未接入真实模型。 |
| 技术指标分析与历史回测 | 四组离线 Freqtrade 基线已通过逐笔对账。当前参数在开发样本上净亏损，暂不进入 Paper Trading。 |
| 独立交易风险控制 | 已在离线回测中验证仓位、损失预算、一次性许可及逐笔对账。 |
| Paper Trading | 本地前向模拟（Freqtrade Dry-run）待验证，与 Binance Demo 环境分开。 |
| Telegram 通知 | 规划中，尚未接入。 |

## 离线复核

项目标识、目标 GitHub 仓库名和 Python 包名均为 `mavoryx`。在项目根目录使用 Python 3.12 和 uv。首次同步可能需要联网下载锁定的开发依赖。

```sh
uv sync --locked
uv run --locked --offline python -B -c "import mavoryx"
PYTHONDONTWRITEBYTECODE=1 uv run --locked --offline pytest -p no:cacheprovider -q
uv run --locked --offline python -B poc/offline_review.py
```

`mavoryx` 目前只提供包标识。现有脚本保留在 `poc/` 和 `research/`，从仓库根目录运行。上述命令不访问交易所，也不安装或运行独立的 Freqtrade 回测环境。

## 研究资料

- [调研报告](docs/)介绍技术选型和验证边界。
- [PoC 复跑说明](poc/README.md)列出离线样本及可选的公开网络检查。
- [基线实验协议](research/protocol.md)说明回测假设。研究记录应包含数据来源、UTC 时间、校验和、运行环境及数据质量检查结果。
- [第一阶段结果](docs/08-first-phase-development.md)汇总回测表现、逐笔风控审计和未验证范围。
- [研究复跑指南](research/README.md)包含独立 Freqtrade 环境与数据归档步骤。
