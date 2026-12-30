"""One public RSS observation per explicit --fetch. No scheduler or vendor credentials."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import urllib.error
from contextlib import closing
from datetime import UTC, datetime, timedelta
from xml.etree.ElementTree import ParseError

from poc.binance_public_poc import NEWS, canonical_news_url, fetch, news_records
from research.history import DATA

DB = DATA / 'observations.sqlite3'


def stamp(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError('timezone required')
    return dt.astimezone(UTC).isoformat(timespec='microseconds')


def connect(path):
    path.parent.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(path)
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript("""
        CREATE TABLE IF NOT EXISTS scans (
            observed TEXT PRIMARY KEY, status TEXT NOT NULL, digest TEXT, raw BLOB);
        CREATE TABLE IF NOT EXISTS stories (
            id INTEGER PRIMARY KEY, first_seen TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS identities (
            alias TEXT PRIMARY KEY, story INTEGER NOT NULL REFERENCES stories);
        CREATE TABLE IF NOT EXISTS versions (
            story INTEGER NOT NULL REFERENCES stories, observed TEXT NOT NULL REFERENCES scans,
            digest TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(story,observed));
    """)
    return db


def ingest(db, raw, observed):
    when = stamp(observed)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 2_000_000:
        raise ValueError('invalid feed payload')
    records = news_records(raw, when)
    if not records:
        raise ValueError('empty feed')
    with db:
        # Serialize the watermark check with the subsequent inserts.
        db.execute('BEGIN IMMEDIATE')
        last = db.execute('SELECT max(observed) FROM scans').fetchone()[0]
        if last and when <= last:
            raise ValueError('non-monotonic scan time')
        db.execute('INSERT INTO scans VALUES (?, ?, ?, ?)',
                   (when, 'ok', hashlib.sha256(raw).hexdigest(), raw))
        count = 0
        for rec in records:
            if not rec['guid']:
                raise ValueError('missing news identity')
            aliases = ['guid:' + rec['guid']]
            if rec['url']:
                aliases.append('url:' + canonical_news_url(rec['url']))
            known = {row[0] for key in aliases for row in db.execute(
                'SELECT story FROM identities WHERE alias=?', (key,))}
            if len(known) > 1:
                raise ValueError('identity conflict')
            story = known.pop() if known else db.execute(
                'INSERT INTO stories(first_seen) VALUES (?)', (when,)).lastrowid
            db.executemany('INSERT OR IGNORE INTO identities VALUES (?, ?)',
                           [(key, story) for key in aliases])
            signature = json.dumps([rec['title'], rec['published_at'],
                                    canonical_news_url(rec['url'])], ensure_ascii=False)
            digest = hashlib.sha256(signature.encode()).hexdigest()
            prev = db.execute('SELECT digest FROM versions WHERE story=? ORDER BY observed DESC LIMIT 1',
                              (story,)).fetchone()
            if prev != (digest,):
                if db.execute('SELECT 1 FROM versions WHERE story=? AND observed=?',
                              (story, when)).fetchone():
                    raise ValueError('multiple revisions in one scan')
                db.execute('INSERT INTO versions VALUES (?, ?, ?, ?)',
                           (story, when, digest, json.dumps(rec, ensure_ascii=False)))
                count += 1
    return {'seen': len(records), 'new_versions': count, 'retrieved_at': when}


def scan_status(db, asof):
    cutoff = stamp(asof)
    recent = db.execute('SELECT observed,status FROM scans WHERE observed<=? '
                        'ORDER BY observed DESC LIMIT 1', (cutoff,)).fetchone()
    if not recent:
        return 'no_scan'
    if recent[1] != 'ok':
        return 'feed_error'
    if datetime.fromisoformat(cutoff) - datetime.fromisoformat(recent[0]) > timedelta(minutes=15):
        return 'stale_scan'
    return 'ok'


def eligible(db, asof):
    """Only versions actually observed by decision time. Never use a later revision."""
    cutoff = stamp(asof)
    now = datetime.fromisoformat(cutoff)
    if scan_status(db, cutoff) != 'ok':
        return []
    rows = db.execute("""
        SELECT story, first_seen, observed, digest, payload FROM versions JOIN stories ON id=story
        WHERE observed=(SELECT max(v.observed) FROM versions v
                        WHERE v.story=versions.story AND v.observed<=?)
        ORDER BY observed,story""", (cutoff,))
    result = []
    for story, first, seen, digest, payload in rows:
        rec = json.loads(payload)
        if not rec['published_at']:
            continue
        published = datetime.fromisoformat(stamp(rec['published_at']))
        if published <= datetime.fromisoformat(seen) and now - published <= timedelta(hours=1):
            result.append(dict(rec, first_seen_at=first, available_at=seen,
                               evidence_id=f'rss:{story}:{digest[:16]}:{seen}'))
    return result


def collect(db, getter=fetch):
    try:
        raw = getter(NEWS)
        return ingest(db, raw, datetime.now(UTC).isoformat())
    except (OSError, ValueError, LookupError, ParseError) as exc:
        status = str(exc.code) if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
        with db:
            db.execute('INSERT INTO scans(observed,status) VALUES (?,?)',
                       (stamp(datetime.now(UTC).isoformat()), status))
        raise RuntimeError('feed unavailable ' + status) from None


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch', action='store_true')
    args = parser.parse_args()
    if not args.fetch and not DB.is_file():
        parser.error('no local archive, use --fetch for a single public observation')
    with closing(connect(DB)) as conn:
        if args.fetch:
            print(json.dumps(collect(conn)))
        print('scans, stories, revisions, usable now:',
              *(conn.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                for table in ('scans', 'stories', 'versions')),
              len(eligible(conn, datetime.now(UTC).isoformat())))
