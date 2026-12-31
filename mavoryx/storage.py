"""Local single-writer journal. Recompute and compare every decision on restart."""

import json
import sqlite3
from copy import deepcopy
from dataclasses import dataclass, is_dataclass
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path

from .market.models import (
    BAR_MS,
    PUBLIC,
    SYNTHETIC,
    Candle,
    Funding,
    Level,
    MarketSnapshot,
    OrderBook,
    Quote,
    SymbolRules,
    integer,
)
from .paper import State
from .strategy import DEFAULT_STRATEGY, Strategy


@dataclass(frozen=True)
class Fault:
    stage: str
    reason: str
    pause_seconds: int = 0


class LedgerError(RuntimeError):
    pass


def json_value(value):
    if is_dataclass(value):
        return vars(value)
    if isinstance(value, D) and value.is_finite():
        return str(value)
    raise TypeError("unsupported ledger value")


def encode(value) -> str:
    return json.dumps(
        value, default=json_value, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def _quote(data):
    book = data["book"]
    for key in ("bids", "asks"):
        book[key] = tuple(Level(D(v["price"]), D(v["quantity"])) for v in book[key])
    data["book"] = OrderBook(**book)
    for key in ("mark_price", "index_price", "funding_rate"):
        data[key] = D(data[key])
    data["funding_schedule_ms"] = tuple(data.get("funding_schedule_ms", ()))
    data["funding_schedule_complete"] = data.get("funding_schedule_complete", False)
    return Quote(**data)


def _snapshot(data):
    rules = data["rules"]
    candles = tuple(
        Candle(**{k: v if k.endswith("_ms") else D(v) for k, v in c.items()})
        for c in data["candles"]
    )
    return MarketSnapshot(
        _quote(data["quote"]),
        SymbolRules(**{k: v if k == "symbol" else D(v) for k, v in rules.items()}),
        candles,
        D(data["last_price"]),
        data["last_at_ms"],
        data["server_ms"],
    )


def decode(kind, raw):
    data = json.loads(raw)
    if kind == "scan":
        return tuple(_snapshot(item) for item in data)
    if kind == "quote":
        return _quote(data)
    if kind == "settle":
        return tuple(
            Funding(
                row["symbol"], row["time_ms"], D(row["rate"]), D(row["mark_price"]), row["source"]
            )
            for row in data
        )
    if kind == "fault":
        return Fault(**data)
    raise LedgerError("unknown journal record")


def key_for(event, at: int, source: str) -> str:
    integer(at)
    if isinstance(event, Fault):
        integer(event.pause_seconds)
        return f"fault/{at}/{event.stage}"
    if isinstance(event, Quote) and event.source == source:
        return f"quote/{event.symbol}/{event.book.update_id}/{event.mark_at_ms}"
    if isinstance(event, tuple) and event:
        if all(isinstance(s, MarketSnapshot) and s.quote.source == source for s in event):
            return f"scan/{event[0].boundary}"
        if all(isinstance(r, Funding) and r.source == source for r in event):
            return f"settle/{event[0].symbol}/{event[0].time_ms}"
    raise ValueError("wrong paper source or event type")


def transition(state: State, at: int, event, kind: str, config: Strategy):
    facts = []
    state.advance(at, facts)
    if kind == "scan":
        state.scan(event, config, facts)
    elif kind == "quote":
        state.on_quote(event, facts)
    elif kind == "settle":
        state.settle(event, facts)
    elif kind == "fault":
        state.cancel("data_failure", facts)
        if event.stage == "quote" and state.position:
            state.position.trigger("monitor_failure", at, facts)
        state.retry_after = max(state.retry_after, at + event.pause_seconds * 1000)
        state.blocked_until = max(
            state.blocked_until, (at // BAR_MS + 1) * BAR_MS, at + event.pause_seconds * 1000
        )
        facts.append(dict(kind="fault", fault=event))
    else:
        raise ValueError("unsupported event")
    state.brakes(facts)
    return encode(
        dict(
            facts=facts,
            cash=state.cash,
            equity=state.equity,
            state_digest=sha256(encode(state).encode()).hexdigest(),
        )
    )


def digest(previous, key, at, payload, result):
    return sha256(encode([previous, key, at, payload, result]).encode()).hexdigest()


class Ledger:
    """SQLite is the source of truth. Separate files for public observations and fixtures."""

    def __init__(
        self, path: Path, source: str, strategy: Strategy = DEFAULT_STRATEGY, *, readonly=False
    ):
        if source not in (PUBLIC, SYNTHETIC):
            raise ValueError("invalid paper data source")
        self.source, self.strategy = source, strategy
        self._state = State()
        self.count = 0
        if not readonly:
            path.parent.mkdir(parents=True, exist_ok=True)
        uri = path.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rwc")
        self.db = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            with self.db:
                self.db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
                self._restore(readonly)
        except BaseException:
            self.db.close()
            raise

    @property
    def state(self) -> State:
        return deepcopy(self._state)

    def _restore(self, readonly):
        config = encode(dict(version=1, source=self.source, strategy=self.strategy))
        self._head = sha256(config.encode()).hexdigest()
        tables = {
            r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not tables and not readonly:
            self.db.execute("CREATE TABLE metadata (config TEXT NOT NULL, head TEXT NOT NULL)")
            self.db.execute("""CREATE TABLE journal (
                seq INTEGER PRIMARY KEY, event_key TEXT UNIQUE NOT NULL, at_ms INTEGER NOT NULL,
                payload TEXT NOT NULL, result TEXT NOT NULL)""")
            self.db.execute("INSERT INTO metadata VALUES (?, ?)", (config, self._head))
            return
        if tables != {"metadata", "journal"} or self.db.execute(
            "PRAGMA quick_check"
        ).fetchall() != [("ok",)]:
            raise LedgerError("unknown or damaged paper database")
        [(saved_config, expected)] = self.db.execute("SELECT config, head FROM metadata")
        if saved_config != config:
            raise LedgerError("different source, strategy or journal version")
        for seq, key, at, raw, result in self.db.execute("SELECT * FROM journal ORDER BY seq"):
            kind = key.split("/", 1)[0]
            event = decode(kind, raw)
            if seq != self.count + 1 or key_for(event, at, self.source) != key:
                raise LedgerError("invalid journal sequence")
            if transition(self._state, at, event, kind, self.strategy) != result:
                raise LedgerError("paper replay mismatch")
            self._head = digest(self._head, key, at, raw, result)
            self.count += 1
        if self._head != expected:
            raise LedgerError("incomplete or modified journal")

    def add(self, at: int, event) -> list[dict]:
        key = key_for(event, at, self.source)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("SELECT head FROM metadata").fetchall() != [(self._head,)]:
                raise LedgerError("another writer advanced this journal, reopen and reconcile")
            if self.db.execute("SELECT 1 FROM journal WHERE event_key=?", (key,)).fetchone():
                return []
            candidate = deepcopy(self._state)
            payload = encode(event)
            result = transition(candidate, at, event, key.split("/", 1)[0], self.strategy)
            head = digest(self._head, key, at, payload, result)
            self.db.execute(
                "INSERT INTO journal VALUES (?,?,?,?,?)", (self.count + 1, key, at, payload, result)
            )
            self.db.execute("UPDATE metadata SET head=?", (head,))
        self._state, self._head = candidate, head
        self.count += 1
        return json.loads(result)["facts"]

    def latest_markets(self) -> tuple[MarketSnapshot, ...]:
        row = self.db.execute(
            "SELECT payload FROM journal WHERE seq <= ? AND event_key LIKE 'scan/%' ORDER BY seq DESC LIMIT 1",
            (self.count,),
        ).fetchone()
        return decode("scan", row[0]) if row else ()

    def results(self):
        for at, result in self.db.execute(
            "SELECT at_ms, result FROM journal WHERE seq <= ? ORDER BY seq", (self.count,)
        ):
            yield at, json.loads(result)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.close()
