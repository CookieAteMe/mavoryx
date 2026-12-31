"""Offline comparison to the frozen development signals. No fills or holdout data."""

import json
from collections import deque
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256

from mavoryx.market.models import Candle
from mavoryx.strategy import FLAT, Strategy, analyze_bars
from research.audit import START, STOP, epoch
from research.history import DATA, ROOT, months, read
from research.risk import PAIRS, rules, snap_price


def reference():
    directory = DATA / "results"
    selection = json.loads((directory / "baselines.json").read_bytes())
    recorded = json.loads((ROOT / "research/baseline-summary.json").read_bytes())
    folder = selection["artifact_dir"]
    if folder != "run-" + selection["run_id"] or "/" in folder:
        raise ValueError("invalid baseline folder")
    name = "Trend-decisions.jsonl"
    rows = (directory / folder / name).read_bytes()
    if sha256(rows).hexdigest() != recorded["ledgers_sha256"][name]:
        raise ValueError("expected the frozen Trend decisions")
    return [
        (int(datetime.fromisoformat(r["time"]).timestamp()), r["pair"], r["side"].upper())
        for r in map(json.loads, rows.splitlines())
    ]


def check():
    expected = reference()
    raw = Strategy(separation=D(0))
    markets = rules()
    start, stop = epoch(START), epoch(STOP)
    seen, selected = [], []
    for symbol, pair in PAIRS.items():
        tick = markets[pair].tick
        window = deque(maxlen=raw.slow + 1)
        for period in months("2024-12", STOP[:7]):
            rows, _ = read(symbol, "klines", period)
            for r in rows:
                bar = Candle(int(r[0]), int(r[6]), *(snap_price(v, tick) for v in r[1:5]), D(r[5]))
                if window and bar.open_time_ms != window[-1].close_time_ms + 1:
                    raise ValueError("missing bar")
                window.append(bar)
                when = (bar.close_time_ms + 1) // 1000
                if not start < when <= stop:
                    continue
                bars = tuple(window)
                baseline = analyze_bars(bars, raw)
                filtered = analyze_bars(bars)
                if baseline.side != FLAT:
                    seen.append((when, pair, baseline.side))
                if filtered.side != FLAT:
                    selected.append((when, pair, filtered.side))
    if sorted(expected) != sorted(seen) or not set(selected).issubset(seen):
        raise RuntimeError("paper signals diverged from research crossings")
    return dict(
        start=START,
        stop_exclusive=STOP,
        raw_crossings=len(seen),
        after_separation=len(selected),
        filtered=len(seen) - len(selected),
    )


if __name__ == "__main__":
    print(json.dumps(check()))
