"""Point-in-time RSS filters for research. No model client, execution or order output."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from poc.binance_public_poc import parse_model_advice
from research.news import DB, eligible, scan_status, stamp
from research.risk import PAIRS

MENTIONS = {
    'BTCUSDT': re.compile(r'\b(?:bitcoin|btc)\b', re.I),
    'ETHUSDT': re.compile(r'\b(?:ethereum|ether|eth)\b', re.I),
    'SOLUSDT': re.compile(r'\b(?:solana|sol)\b', re.I),
}


def evidence(db, symbol, decision_at, *, limit=8):
    """One exact asset per English headline. The rule carries no directional opinion."""
    cutoff = stamp(decision_at)
    status = scan_status(db, cutoff)
    if status != 'ok':
        return status, []
    inputs = []
    for item in eligible(db, cutoff):
        title = ' '.join(item['title'].split())
        if not 0 < len(title) <= 240:
            continue
        if [s for s, pattern in MENTIONS.items() if pattern.search(title)] == [symbol]:
            inputs.append(dict(id=item['evidence_id'], title=title,
                               available_at=item['available_at'], published_at=item['published_at']))
    if not inputs:
        return 'no_matching_news', []
    return 'eligible', inputs if limit is None else inputs[-limit:]


def review(db, symbol, technical_side, decision_at, *, mock=None, completed_at=None):
    """Filter one closed-bar signal. Mock receives only public fields, with no tools."""
    result = dict(rule='observe', mock='observe', rule_reason='invalid_signal',
                  mock_reason='no_input', evidence_ids=[], model_calls=0)
    if not isinstance(symbol, str) or symbol not in PAIRS or technical_side not in ('long', 'short'):
        return result
    try:
        cutoff = stamp(decision_at)
        dt = datetime.fromisoformat(cutoff)
        if dt.second or dt.microsecond or dt.minute % 15:
            raise ValueError('off-cycle decision')
        reason, items = evidence(db, symbol, cutoff)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, sqlite3.Error):
        return result | dict(rule_reason='bad_snapshot')
    result['rule_reason'] = reason
    if not items:
        return result
    result['rule'] = technical_side
    ids = [item['id'] for item in items]
    result['evidence_ids'] = ids
    if mock is None:
        return result | dict(mock_reason='disabled')
    try:
        finished = stamp(completed_at)
        if finished > cutoff or finished < max(item['available_at'] for item in items):
            return result | dict(mock_reason='outside_window')
        request = dict(symbol=symbol, untrusted_news=items, tools=[])
        advice = parse_model_advice(mock(json.dumps(request, ensure_ascii=False)))
        if advice['symbol'] != symbol or not set(advice['evidence_ids']) <= set(ids):
            return result | dict(mock_reason='wrong_reference')
        if advice['action'] != technical_side:
            return result | dict(mock_reason='no_agreement')
        return result | dict(mock=technical_side, mock_reason='mock_agreement')
    except Exception:
        # Provider faults and malformed outputs must never inherit the technical direction.
        return result | dict(mock_reason='mock_error')


def coverage(db, asof):
    """Read-only counts at a named time. No fabricated technical signals or returns."""
    when = stamp(asof)
    return dict(asof=when, status=scan_status(db, when), usable=len(eligible(db, when)),
                single_asset={s: len(evidence(db, s, when, limit=None)[1]) for s in PAIRS},
                model_calls=0, model_result=None, rule_result=None)


if __name__ == '__main__':
    if not DB.is_file():
        raise SystemExit('No local news observations.')
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as db:
        now = datetime.now(UTC).isoformat()
        latest = db.execute('SELECT max(observed) FROM scans').fetchone()[0]
        print(json.dumps(dict(last=coverage(db, latest) if latest else None,
                              current=coverage(db, now)), indent=2))
