from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Callable, Mapping

from mavoryx.market.models import BAR_MS, MarketSnapshot
from mavoryx.strategy import FLAT, analyze
from poc.binance_public_poc import parse_model_advice
from research.announcements import semantic_evidence
from research.news import stamp

SCHEMA_VERSION = 1
MAX_TOOL_CALLS = 3


@dataclass(frozen=True)
class Recommendation:
    schema_version: int
    symbol: str
    decision_at: str
    baseline_action: str
    baseline_reason: str
    action: str
    reason: str
    evidence_ids: tuple[str, ...]
    model_calls: int
    tool_calls: int
    read_only: bool = True


class ReadOnlyTools:
    """Bounded views for one decision point. No execution or configuration mutation."""

    def __init__(
        self,
        db: sqlite3.Connection,
        snapshot: MarketSnapshot,
        decision_at: str,
        paper_state: Mapping[str, object] | None = None,
    ):
        self._db = db
        self._snapshot = snapshot
        self._decision_at = stamp(decision_at)
        self._paper_state = dict(paper_state or {})
        self.calls = 0

    def _use(self) -> None:
        self.calls += 1
        if self.calls > MAX_TOOL_CALLS:
            raise RuntimeError("tool_call_limit")

    def market(self) -> dict:
        self._use()
        snapshot = self._snapshot
        candle = snapshot.candles[-1]
        return {
            "evidence_id": f"market:{snapshot.quote.symbol}:{snapshot.boundary}",
            "symbol": snapshot.quote.symbol,
            "closed_boundary_ms": snapshot.boundary,
            "close_time_ms": candle.close_time_ms,
            "close": str(candle.close),
            "volume": str(candle.volume),
        }

    def news(self) -> list[dict]:
        self._use()
        _, items = semantic_evidence(self._db, self._snapshot.quote.symbol, self._decision_at)
        return items

    def paper(self) -> dict:
        self._use()
        if not self._paper_state:
            return {}
        as_of_ms = self._paper_state.get("as_of_ms")
        decision_ms = int(datetime.fromisoformat(self._decision_at).timestamp() * 1000)
        if type(as_of_ms) is not int or as_of_ms > decision_ms:
            raise ValueError("paper state is not point-in-time")
        allowed = (
            "as_of_ms",
            "cash_usdt",
            "equity_usdt",
            "position_symbol",
            "pending_symbol",
            "halted",
        )
        return {key: self._paper_state[key] for key in allowed if key in self._paper_state}


def recommend(
    db: sqlite3.Connection,
    snapshot: MarketSnapshot,
    decision_at: str,
    *,
    model: Callable[[str], bytes | str] | None = None,
    completed_at: str | None = None,
    paper_state: Mapping[str, object] | None = None,
) -> dict:
    """Return a research recommendation only. It is never an execution instruction."""
    symbol = snapshot.quote.symbol
    cutoff = stamp(decision_at)
    decision_ms = int(datetime.fromisoformat(cutoff).timestamp() * 1000)
    signal = analyze(snapshot)
    baseline = {
        "action": signal.side,
        "reason": signal.reason,
        "regime": signal.regime,
        "fast_sma": str(signal.fast_sma),
        "slow_sma": str(signal.slow_sma),
        "change": str(signal.change),
        "volume": str(signal.volume),
    }
    base = asdict(
        Recommendation(
            SCHEMA_VERSION,
            symbol,
            cutoff,
            signal.side,
            signal.reason,
            FLAT,
            "technical_no_trade" if signal.side == FLAT else "model_disabled",
            (),
            0,
            0,
        )
    ) | {"baseline": baseline}

    if decision_ms % BAR_MS or snapshot.boundary != decision_ms:
        return base | {"reason": "bad_snapshot"}
    if signal.side == FLAT or model is None:
        return base

    tools = ReadOnlyTools(db, snapshot, cutoff, paper_state)
    model_calls = 0
    try:
        market = tools.market()
        news = tools.news()
        paper = tools.paper()
        if not news:
            reason, _ = semantic_evidence(db, symbol, cutoff)
            return base | {"reason": reason, "tool_calls": tools.calls}

        finished = stamp(completed_at)
        if finished > cutoff or finished < max(item["available_at"] for item in news):
            return base | {"reason": "outside_window", "tool_calls": tools.calls}

        news_ids = {item["id"] for item in news}
        allowed_ids = news_ids | {market["evidence_id"]}
        request = {
            "schema_version": SCHEMA_VERSION,
            "symbol": symbol,
            "technical_baseline": baseline,
            "market": market,
            "untrusted_news": news,
            "paper_state": paper,
            "constraints": {
                "read_only": True,
                "may_trade": False,
                "may_change_risk": False,
                "allowed_action": signal.side,
                "deadline_at": cutoff,
                "max_tool_calls": MAX_TOOL_CALLS,
            },
        }
        model_calls = 1
        advice = parse_model_advice(model(json.dumps(request, sort_keys=True, ensure_ascii=False)))
        ids = tuple(advice["evidence_ids"])
        if advice["symbol"] != symbol:
            reason = "wrong_symbol"
        elif not set(ids) <= allowed_ids:
            reason = "wrong_reference"
        elif not set(ids) & news_ids:
            reason = "missing_news_reference"
        elif advice["action"].upper() != signal.side:
            reason = "no_agreement"
        else:
            return base | {
                "action": signal.side,
                "reason": "model_agreement",
                "evidence_ids": ids,
                "model_calls": model_calls,
                "tool_calls": tools.calls,
                "model": advice,
            }
        return base | {
            "reason": reason,
            "evidence_ids": ids,
            "model_calls": model_calls,
            "tool_calls": tools.calls,
            "model": advice,
        }
    except Exception:
        return base | {
            "reason": "agent_error",
            "model_calls": model_calls,
            "tool_calls": tools.calls,
        }
