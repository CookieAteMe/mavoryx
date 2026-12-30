# Binance USDⓈ-M AI Agent 研究基线

本仓库当前阶段用于验证公开数据质量、策略研究假设与本地模拟边界。尚未实现自动交易系统。

## 安全边界

- 不配置或保存 Binance API 凭据。
- 不发出真实账户请求，不下单、不撤单。
- 当前采集器只允许已列出的公开行情路径和新闻 RSS。
- Freqtrade 仅用于离线回测和本地 dry-run 研究，不把 dry-run 等同于 Binance Demo。
- AI 输出只作为研究建议，确定性本地规则保留否决权。

## 当前 PoC

查看 `docs/` 中的七份调研报告及 `poc/README.md`。离线检查命令：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --locked --offline pytest -p no:cacheprovider -q
.venv/bin/python -B poc/offline_review.py
```

后续研究数据与运行记录应保留来源、UTC 时间、校验和、环境及数据质量检查。密钥、账户数据和签名请求不得写入仓库。
