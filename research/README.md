# 离线研究复跑指南

从仓库根目录执行，使用 Python 3.12 和 uv。[阶段报告](../docs/08-first-phase-development.md)列出结果和限制。[实验协议](protocol.md)记录开发区间、保留集与工程勘误。

## 1. 轻量测试

首次同步可能下载依赖。基础测试不需要交易所凭据、新闻库、历史行情或 Freqtrade。

```sh
uv sync --locked
PYTHONDONTWRITEBYTECODE=1 uv run --locked --offline pytest -p no:cacheprovider -q
.venv/bin/python -B poc/offline_review.py
```

## 2. 独立回测环境

以下锁文件在 macOS Apple Silicon 验证过。首次创建专用环境后按哈希同步，已有环境跳过第一条。只对专用环境执行 sync。

```sh
uv venv --python 3.12 .venv-freqtrade
uv pip sync --python .venv-freqtrade/bin/python --require-hashes research/requirements-macos-arm64.txt
uv pip check --python .venv-freqtrade/bin/python
mkdir -p .tmp-for-research
env -i PATH="$PATH" HOME="$PWD/.tmp-for-research" LANG=en_US.UTF-8 \
  .venv-freqtrade/bin/python -B -m research.check_engine
```

## 3. 历史档案

原始 ZIP 与校验文件位于已忽略的 `research-data/raw/`。在新机器上，确认服务条款和地区允许后，可显式联网获取缺失档案。

```sh
.venv/bin/python -B -m research.history --start 2024-12 --stop 2026-12 --fetch
```

已有档案直接离线检查。截止月份不包含在内。

```sh
.venv/bin/python -B -m research.history
```

程序检查官方校验和、本地[文件锁](archive-lock.json)、列名、时间、价格与覆盖。只使用同源完整日档填补月档完全缺失的一天。部分缺失、重复或锁定内容变化都会中止。先核对数据版本，再决定是否建立新基线。

## 4. 回测及验证

```sh
mkdir -p .tmp-for-research
env -i PATH="$PATH" HOME="$PWD/.tmp-for-research" LANG=en_US.UTF-8 \
  .venv-freqtrade/bin/python -B -m research.backtest
env -i PATH="$PATH" HOME="$PWD/.tmp-for-research" LANG=en_US.UTF-8 \
  .venv-freqtrade/bin/python -B -m research.backtest --verify
```

首条 Python 命令只读取开发段、预热月和固定公开规则。四组都通过审计后，程序才在 `research-data/results/` 中原子更新 `baselines.json`。沿该文件的 `artifact_dir` 找到同批清单和八份交易、决策账本，忽略目录外旧文件。第二条命令逐一核验账本及[参考摘要](baseline-summary.json)，不会重新执行回测。复算不一致时保留旧参考，先检查版本和参数。

`stake_amount="unlimited"` 让 Freqtrade 按可用余额提出金额。最终仓位仍由 [risk.py](risk.py) 限制。策略启动只接受回测模式，未提供交易入口。回测配置中的 `dry_run=true` 用于隔离账户，本轮没有运行前向 Paper Trading。

## 5. 可选新闻观测

新闻和回测相互独立。获准访问公开 RSS 后，每次加 `--fetch` 只请求一次。遇到限流停止请求，不自动重试。后两条只检查本地记录。

```sh
.venv/bin/python -B -m research.news --fetch
.venv/bin/python -B -m research.news
.venv/bin/python -B -m research.filters
```

原始响应、首次观测、修订和失败状态保存在 `research-data/observations.sqlite3`。新闻标题视为外部数据。过滤器只允许最近 15 分钟内扫描成功、已观察到且发布时间距决策不超过 60 分钟的版本。简单英文规则要求标题只提到一个关注币种。Mock 只接收匹配的最多八条公开证据和币种，没有工具。无证据、超时、晚到、币种或引用不符时，该分支观望。命令只输出覆盖计数，新闻组和模型组收益保持为空。

## 6. Phase 2 只读研究 Agent

首个离线版本将相同闭合 K 线上的原技术策略结果与新闻证据过滤后的研究建议同时输出。它不读取冻结留出集，不访问网络或付费服务，也没有交易执行入口。

```sh
uv run --locked --offline python -B -m research.demo_agent
uv run --locked --offline pytest -p no:cacheprovider -q research/test_agent.py research/test_filters.py research/test_news.py
```

接口、输入输出契约、证据时效和安全回退见 [Phase 2 使用说明](../docs/11-phase2-readonly-research-agent.md)。

## 7. 公告语义离线样例

公告语义层复用现有 RSS 观测、首见时间和版本记录。离线样例仅使用 `example.test` 合成 RSS，验证点时版本选择、重复归并、币种依据、显式带时区事件时间的 UTC 归一化、冲突/歧义/低置信度回退，以及语义结果进入真实 `recommend` 请求。事件时间缺失、无时区、非法或多候选时保持为空，证据可用性仍由首次观测与版本时间决定。

```sh
uv run --locked --offline python -B -m research.demo_announcements
uv run --locked --offline python -B -m research.demo_event_time
uv run --locked --offline pytest -p no:cacheprovider -q research/test_announcements.py research/test_agent.py research/test_filters.py research/test_news.py
```

契约和限制见 [Phase 2 使用说明](../docs/11-phase2-readonly-research-agent.md)。
