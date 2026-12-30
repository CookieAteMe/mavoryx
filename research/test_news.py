from pathlib import Path

import pytest

from research.news import connect, eligible, ingest


def rss(title, *, url='https://example.test/story?utm_source=feed', published='Wed, 30 Dec 2026 03:00:00 GMT'):
    return f'''<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><item>
      <title>{title}</title><link>{url}</link><guid>event-1</guid><pubDate>{published}</pubDate>
    </item></channel></rss>'''.encode()


def test_news_deduplicates_tracking_urls_and_keeps_first_observation(tmp_path: Path):
    with connect(tmp_path / 'news.sqlite3') as db:
        first = ingest(db, rss('First headline'), '2026-12-30T03:10:00Z')
        duplicate = ingest(
            db, rss('First headline', url='https://example.test/story?utm_medium=email'),
            '2026-12-30T03:12:00Z',
        )
        items = eligible(db, '2026-12-30T03:13:00Z')

    assert first['seen'] == 1 and first['new_versions'] == 1
    assert duplicate['seen'] == 1 and duplicate['new_versions'] == 0
    assert len(items) == 1
    assert items[0]['first_seen_at'] == first['retrieved_at']
    assert items[0]['available_at'] == first['retrieved_at']


def test_news_revision_is_ineligible_before_its_observation_and_stales(tmp_path: Path):
    with connect(tmp_path / 'news.sqlite3') as db:
        ingest(db, rss('Original'), '2026-12-30T03:10:00Z')
        ingest(db, rss('Corrected headline'), '2026-12-30T03:20:00Z')
        before_revision = eligible(db, '2026-12-30T03:15:00Z')
        after_revision = eligible(db, '2026-12-30T03:21:00Z')
        stale = eligible(db, '2026-12-30T03:40:00Z')

    assert [item['title'] for item in before_revision] == ['Original']
    assert [item['title'] for item in after_revision] == ['Corrected headline']
    assert stale == []


def test_news_rejects_future_publication_and_non_monotonic_scan_time(tmp_path: Path):
    with connect(tmp_path / 'news.sqlite3') as db:
        ingest(db, rss('Future item', published='Wed, 30 Dec 2026 04:00:00 GMT'),
               '2026-12-30T03:10:00Z')
        future_items = eligible(db, '2026-12-30T03:11:00Z')
        with pytest.raises(ValueError, match='non-monotonic scan time'):
            ingest(db, rss('late replay'), '2026-12-30T03:09:00Z')

    assert future_items == []


def test_http_limit_records_failure_without_retry_or_use_of_old_items(tmp_path):
    from datetime import UTC, datetime
    from unittest.mock import Mock, patch
    from urllib.error import HTTPError
    from research.news import collect, scan_status
    getter = Mock(side_effect=HTTPError('https://example.test', 429, 'limited', {}, None))
    with connect(tmp_path / 'test.sqlite3') as db:
        ingest(db, rss('BTC rises'), '2026-12-30T03:10:00Z')
        with patch('research.news.datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 30, 3, 12, tzinfo=UTC)
            with pytest.raises(RuntimeError, match='429'):
                collect(db, getter)
        assert getter.call_count == 1
        assert scan_status(db, '2026-12-30T03:13:00Z') == 'feed_error'
        assert len(eligible(db, '2026-12-30T03:11:00Z')) == 1
        assert not eligible(db, '2026-12-30T03:13:00Z')
        assert db.execute("SELECT count(*) FROM scans WHERE status='429'").fetchone() == (1,)


def test_alias_conflict_rolls_back_scan(tmp_path):
    with connect(tmp_path / 'test.sqlite3') as db:
        ingest(db, rss('one'), '2026-12-30T03:01:00Z')
        other = rss('two', url='https://example.test/two').replace(b'event-1', b'event-2')
        ingest(db, other, '2026-12-30T03:02:00Z')
        with pytest.raises(ValueError, match='identity conflict'):
            ingest(db, rss('conflict', url='https://example.test/two'), '2026-12-30T03:03:00Z')
        assert db.execute('SELECT count(*) FROM scans').fetchone() == (2,)
        assert len(eligible(db, '2026-12-30T03:04:00Z')) == 2


def test_age_limit_timezone_and_first_seen(tmp_path):
    with connect(tmp_path / 'test.sqlite3') as db:
        ingest(db, rss('Solana'), '2026-12-30T11:55:00+08:00')
        assert not eligible(db, '2026-12-30T03:54:59Z')
        assert len(eligible(db, '2026-12-30T04:00:00Z')) == 1
        assert not eligible(db, '2026-12-30T04:00:00.000001Z')
        with pytest.raises(ValueError, match='timezone'):
            eligible(db, '2026-12-30T03:55:00')
