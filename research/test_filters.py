from contextlib import closing
import json
from unittest.mock import Mock

import pytest

from research.filters import review, coverage
from research.news import connect, ingest
from research.test_news import rss

AT = '2026-12-30T03:15:00Z'
DONE = '2026-12-30T03:14:59Z'


@pytest.fixture
def db(tmp_path):
    with closing(connect(tmp_path / 'filters.sqlite3')) as conn:
        ingest(conn, rss('Bitcoin rallies'), '2026-12-30T03:10:00Z')
        yield conn


def reply(raw):
    request = json.loads(raw)
    assert set(request) == {'symbol', 'untrusted_news', 'tools'}
    assert request['tools'] == []
    return json.dumps(dict(symbol='BTCUSDT', action='long', confidence=.8,
                           evidence_ids=[request['untrusted_news'][0]['id']], risk_note='fixture'))


def test_rule_and_mock_can_only_filter_existing_direction(db):
    result = review(db, 'BTCUSDT', 'long', AT, mock=reply, completed_at=DONE)
    assert result['rule'] == result['mock'] == 'long'
    assert result['model_calls'] == 0
    opposite = review(db, 'BTCUSDT', 'short', AT, mock=reply, completed_at=DONE)
    assert opposite['mock'] == 'observe' and opposite['rule'] == 'short'
    assert review(db, 'BTCUSDT', 'long', AT)['mock_reason'] == 'disabled'
    assert review(db, 'SOLUSDT', 'long', AT)['rule'] == 'observe'
    assert review(db, 'BTCUSDT', 'observe', AT)['rule'] == 'observe'
    assert coverage(db, AT)['model_result'] is None


@pytest.mark.parametrize('done', ['2026-12-30T03:09:59Z', '2026-12-30T03:15:01Z'])
def test_completion_must_be_between_version_and_cutoff(db, done):
    mock = Mock()
    result = review(db, 'BTCUSDT', 'long', AT, mock=mock, completed_at=done)
    assert result['mock_reason'] == 'outside_window'
    mock.assert_not_called()


@pytest.mark.parametrize('mock', [Mock(side_effect=TimeoutError), lambda _: '', lambda _: '{}',
                                  lambda raw: reply(raw).replace('BTCUSDT', 'ETHUSDT'),
                                  lambda raw: reply(raw).replace('rss:', 'unknown:')])
def test_invalid_output_cannot_fall_back_to_rule_or_technical(db, mock):
    result = review(db, 'BTCUSDT', 'long', AT, mock=mock, completed_at=DONE)
    assert result['rule'] == 'long' and result['mock'] == 'observe'


def test_revisions_stale_scans_and_sleep_resume(db):
    first = review(db, 'BTCUSDT', 'long', AT)
    ingest(db, rss('Bitcoin and Ethereum'), '2026-12-30T03:19:00Z')
    assert review(db, 'BTCUSDT', 'long', AT) == first
    assert review(db, 'BTCUSDT', 'long', '2026-12-30T03:30:00Z')['rule'] == 'observe'
    assert review(db, 'BTCUSDT', 'long', '2026-12-30T03:45:00Z')['rule_reason'] == 'stale_scan'
    assert review(db, 'BTCUSDT', 'long', DONE)['rule_reason'] == 'bad_snapshot'
    assert review(db, 'BTCUSDT', 'long', '2026-12-30T03:00:00Z')['rule_reason'] == 'no_scan'


def test_stale_reference_cannot_survive_a_correction(db):
    old = review(db, 'BTCUSDT', 'long', AT)['evidence_ids'][0]
    ingest(db, rss('Bitcoin correction'), '2026-12-30T03:20:00Z')
    mock = lambda _: json.dumps(dict(action='long', symbol='BTCUSDT', confidence=1,
                                     evidence_ids=[old], risk_note='stale'))
    result = review(db, 'BTCUSDT', 'long', '2026-12-30T03:30:00Z',
                    mock=mock, completed_at='2026-12-30T03:28:00Z')
    assert old not in result['evidence_ids']
    assert result['mock_reason'] == 'wrong_reference' and result['mock'] == 'observe'


def test_coverage_counts_all_matches_but_request_is_bounded(db):
    for i in range(2, 11):
        raw = rss(f'Bitcoin story {i}', url=f'https://example.test/{i}')
        ingest(db, raw.replace(b'event-1', f'event-{i}'.encode()), f'2026-12-30T03:11:{i:02d}Z')
    assert coverage(db, AT)['single_asset']['BTCUSDT'] == 10
    result = review(db, 'BTCUSDT', 'long', AT, mock=reply, completed_at=DONE)
    assert result['mock'] == 'long' and len(result['evidence_ids']) == 8
