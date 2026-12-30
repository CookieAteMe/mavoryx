"""Binance Vision USD-M monthly archives. Network is opt-in and never used in replay."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import tempfile
import urllib.request
import zipfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'research-data'
SYMBOLS = ('BTCUSDT', 'ETHUSDT', 'SOLUSDT')
KINDS = ('klines', 'markPriceKlines', 'fundingRate')
BASE = 'https://data.binance.vision/data/futures/um/monthly/'
BAR = 900_000
HOUR = 3_600_000
HEADER = 'open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore'


def atomic(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def save_json(path, value):
    atomic(path, (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + '\n').encode())


def month(text):
    if not re.fullmatch(r'20[0-9]{2}-(0[1-9]|1[012])', text):
        raise ValueError('use YYYY-MM')
    return datetime.strptime(text, '%Y-%m').replace(tzinfo=UTC)


def following(d):
    return d.replace(year=d.year + (d.month == 12), month=d.month % 12 + 1)


def months(start, stop):
    d, end = month(start), month(stop)
    if not d < end <= datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0):
        raise ValueError('require one or more complete UTC calendar months')
    while d < end:
        yield d.strftime('%Y-%m')
        d = following(d)


def relative(symbol, kind, period):
    if symbol not in SYMBOLS or kind not in KINDS:
        raise ValueError('unsupported market')
    month(period)
    folder, label = ('', 'fundingRate') if kind == 'fundingRate' else ('15m/', '15m')
    return f'{kind}/{symbol}/{folder}{symbol}-{label}-{period}.zip'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def daily(symbol, kind, day):
    if kind not in KINDS[:2] or symbol not in SYMBOLS or not re.fullmatch(r'20[0-9]{2}-[0-9]{2}-[0-9]{2}', day):
        raise ValueError('invalid daily archive')
    datetime.strptime(day, '%Y-%m-%d')
    return f'{kind}/{symbol}/15m/{symbol}-15m-{day}.zip'


def download(symbol, kind, period, checksum=False):
    if len(period) == 10:
        url = BASE.replace('/monthly/', '/daily/') + daily(symbol, kind, period)
    else:
        url = BASE + relative(symbol, kind, period)
    url += '.CHECKSUM' if checksum else ''
    limit = 512 if checksum else 2_000_000
    with urllib.request.build_opener(NoRedirect).open(url, timeout=20) as response:
        body = response.read(limit + 1)
        if response.status != 200 or response.geturl() != url or not 0 < len(body) <= limit:
            raise ValueError('unexpected archive response')
    return body


def verify(body, digest, name):
    parts = digest.decode('ascii').split()
    actual = hashlib.sha256(body).hexdigest()
    if parts not in ([actual, name], [actual, '*' + name]):
        raise ValueError(f'invalid checksum or filename for {name}')
    return actual


def unpack(body, name, kind):
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        if z.namelist() != [name[:-4] + '.csv'] or z.infolist()[0].file_size > 3_000_000:
            raise ValueError('unexpected zip contents')
        lines = z.read(z.infolist()[0]).decode('utf-8-sig').splitlines()
    funding = kind == 'fundingRate'
    header = 'calc_time,funding_interval_hours,last_funding_rate' if funding else HEADER
    if not lines or lines[0] != header:
        raise ValueError(f'unrecognized columns in {name}')
    rows = list(csv.reader(lines[1:]))

    if not rows or any(len(r) != len(header.split(',')) for r in rows):
        raise ValueError(f'bad row shape in {name}')
    unordered = any(int(b[0]) < int(a[0]) for a, b in zip(rows, rows[1:]))
    rows.sort(key=lambda r: int(r[0]))
    return rows, unordered


def validate(rows, name, kind, period):
    if len(period) == 10:
        start = datetime.strptime(period, '%Y-%m-%d').replace(tzinfo=UTC)
        stop = start + timedelta(days=1)
    else:
        start = month(period)
        stop = following(start)
    hi = int(stop.timestamp() * 1000)
    expected = int(start.timestamp() * 1000)
    funding = kind == 'fundingRate'
    for row in rows:
        ts = int(row[0])
        if funding:
            # A settlement can be recorded a few ms after the nominal hour.
            # Keep calc_time intact. The hour key is only for cost accounting.
            step, rate = int(row[1]), Decimal(row[2])
            slot = ts // HOUR * HOUR
            if not (0 < step <= 24 and rate.is_finite() and abs(rate) <= 1
                    and ts - slot < 1000 and slot == expected):
                raise ValueError(f'check funding schedule {name} {ts}, expected {expected}')
            expected += step * HOUR
        else:
            o, h, l, c, v = map(Decimal, row[1:6])
            if not (ts == expected and int(row[6]) == ts + BAR - 1
                    and all(x.is_finite() for x in (o, h, l, c, v))
                    and 0 < l <= min(o, c) <= max(o, c) <= h and v >= 0):
                raise ValueError(f'bad candle or gap {name} {ts}, expected {expected}')
            expected += BAR
    if expected != hi:
        raise ValueError(f'incomplete UTC month {name}')


def checked_rows(body, name, kind, period):
    rows, unordered = unpack(body, name, kind)
    validate(rows, name, kind, period)
    return rows, unordered


def read(symbol, kind, period, fetch=False, data=DATA):
    is_day = len(period) == 10
    rel = ('daily/' + daily(symbol, kind, period)) if is_day else relative(symbol, kind, period)
    file = data / 'raw' / rel
    sidecar = file.with_suffix('.zip.CHECKSUM')
    new = not (file.is_file() and sidecar.is_file())
    if new:
        if not fetch:
            raise FileNotFoundError('missing verified public archive ' + rel)
        digest = download(symbol, kind, period, True)
        body = download(symbol, kind, period)
    else:
        digest, body = sidecar.read_bytes(), file.read_bytes()
    hashed = verify(body, digest, file.name)
    locked = json.loads((ROOT / 'research/archive-lock.json').read_bytes())
    if rel in locked and locked[rel] != hashed:
        raise ValueError(f'public archive revised, review before updating lock: {rel}')
    rows, reordered = unpack(body, file.name, kind)
    supplements = []
    raw_count = len(rows)
    if not is_day and kind != 'fundingRate':
        lo = int(month(period).timestamp() * 1000)
        hi = int(following(month(period)).timestamp() * 1000)
        actual = {int(r[0]) for r in rows}
        missing = set(range(lo, hi, BAR)) - actual
        # Only replace complete, entirely absent days. Never overwrite an observation.
        if len(actual) != len(rows) or len(actual) + len(missing) != (hi-lo)//BAR:
            raise ValueError(f'duplicate or off-grid candle in {rel}')
        for t in range(lo, hi, 24 * HOUR):
            if not set(range(t, t + 24 * HOUR, BAR)).issubset(missing):
                continue
            day = datetime.fromtimestamp(t / 1000, UTC).date().isoformat()
            extra, info = read(symbol, kind, day, fetch, data)
            rows.extend(extra)
            supplements.append(info)
        if supplements:
            rows.sort(key=lambda r: int(r[0]))
    validate(rows, rel, kind, period)
    if new:
        atomic(file, body)
        atomic(sidecar, digest)
    return rows, dict(path=rel, sha256=hashed, rows=len(rows), reordered=reordered,
                      raw_rows=raw_count, supplements=supplements,
                      first_ms=int(rows[0][0]), last_ms=int(rows[-1][0]))


def inventory(start, stop, fetch=False):
    entries = []
    for period in months(start, stop):
        for symbol in SYMBOLS:
            for kind in KINDS:
                _, entry = read(symbol, kind, period, fetch)
                entries.append(entry)
        print(period, len(entries), 'verified', flush=True)
    report = dict(source=BASE, daily_source=BASE.replace('/monthly/', '/daily/'), start=start, stop_exclusive=stop,
                  checked_at=datetime.now(UTC).isoformat(), entries=entries)
    save_json(DATA / f'inventory-{start}-{stop}.json', report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', default='2024-12')
    parser.add_argument('--stop', default='2026-12', help='exclusive end YYYY-MM')
    parser.add_argument('--fetch', action='store_true', help='request missing public archives and checksums')
    args = parser.parse_args()
    inventory(args.start, args.stop, args.fetch)
