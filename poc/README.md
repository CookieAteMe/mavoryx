# 公开数据与离线建议 PoC

本目录用于验证技术选型。程序未配置交易所密钥、签名请求、下单、撤单或模型网络调用。报告见 [PoC 结果](../docs/06-poc-results.md)，边界值的推导见[风险审查](../docs/04-risk-and-security-review.md)。下列命令在项目根目录运行。

## 首选离线复核

Python 3.12 的标准库即可运行回放、采集代码和 unittest。已有解释器时无需安装依赖。

```sh
python3.12 -B -m unittest discover -s poc -p 'test_*.py'
python3.12 -B poc/offline_review.py
```

若使用 uv，首次 `uv sync --locked` 会创建项目环境，按锁文件获取开发测试用的 pytest 及其依赖。已准备环境后可完全离线执行。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --locked --offline pytest -p no:cacheprovider -q
uv run --locked --offline python -B poc/offline_review.py
```

回放读取 12 月 29 日两批新闻、22:11 的闭合价格以及 12 月 30 日的公开规则。对照[固定输出](evidence/2026-12-30-offline-review.json)。固定回复是 Mock。`fits_example` 只检验示例钱包和成本假设，不能作为交易许可。

## 可选公开网络检查

| 命令 | 访问范围及输出 |
|---|---|
| `uv run --locked python poc/binance_public_poc.py` | Demo 时间、价格、标记价、15m K 线以及 CoinDesk RSS。新建带时间戳的 JSONL 与摘要。失败保留失败状态 |
| `uv run --locked python poc/market_endpoint_matrix.py` | 默认只对 Demo 发送公开 GET，结果打印到标准输出。`--filters-only` 缩小范围 |
| `uv run --locked python poc/market_endpoint_matrix.py --filters-only --include-live-public` | 显式附加生产公开市场的规则与行情对照。只读，分环境保存，无账户请求 |
| `uv run --locked python poc/market_endpoint_matrix.py --include-legacy-public` | 额外核查 Hummingbot 使用的测试网公开 REST 主机 |

只在所在地区和服务条款允许时运行网络检查。先看历史证据，避免连续请求 RSS。遇到 403、429 等限制时停止，按服务要求处理。不同批次不可拼成连续生产行情或回测样本。

可选的 [WebSocket 首帧脚本](public_stream_check.py)需要 websockets 16.1.1，仅用于接收公开测试网行情。它独立于项目运行依赖。若已有临时环境可直接运行，否则以下命令会在隔离环境获取相应依赖。

```sh
uv run --isolated --no-project --python 3.12 --with websockets==16.1.1 python poc/public_stream_check.py
```

[Binance MCP 配置](binance-mcp.disabled.toml)是禁用状态的语法夹具，不会自动加载。不需要 OAuth。匿名初始化及公开资源描述、七个 RSS、Binance Vision 日档抽查和源码检查为一次性调研证据，不在默认测试或采集命令中重新请求。

`evidence/` 只含公开快照、节选和离线结果。原始快照的版本差异及缺失项见[报告](../docs/06-poc-results.md)。不得将凭据、账户明细或带签名的请求写入本目录。
