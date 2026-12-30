import json
from types import SimpleNamespace
from unittest.mock import patch
from datetime import UTC, datetime
from decimal import Decimal as D

import pytest

from research import backtest as bt


def fixture_batch():
    report = {'results': [{'group': label} for label in bt.GROUPS]}
    artifacts = {name: '' for name in bt.LEDGERS}
    return report, artifacts


def test_incomplete_or_interrupted_run_keeps_previous_summary(tmp_path):
    report, artifacts = fixture_batch()
    prior = bt.publish(tmp_path, report, artifacts)
    ledger = tmp_path / 'baselines.json'
    old = ledger.read_bytes()
    with pytest.raises(ValueError, match='incomplete'):
        bt.publish(tmp_path, report, {})
    with patch.object(bt.os, 'replace', side_effect=OSError('disk full')):
        with pytest.raises(OSError):
            bt.publish(tmp_path, report, artifacts)
    assert old == ledger.read_bytes()
    assert prior == bt.read_published(tmp_path)
    assert not list(tmp_path.glob('.staged-*'))


def test_group_failure_does_not_publish_partial_results(tmp_path):
    report, artifacts = fixture_batch()
    prior = bt.publish(tmp_path, report, artifacts)
    with patch.object(bt, 'prepare', return_value=({}, {}, {})), patch.object(
        bt, 'run', side_effect=[dict(_artifacts={}), RuntimeError('audit failed')]
    ):
        with pytest.raises(RuntimeError, match='audit failed'):
            bt.batch(tmp_path)
    assert prior == bt.read_published(tmp_path)
    assert len(list(tmp_path.glob('run-*'))) == 1


def test_integrity_check_detects_stale_ledgers(tmp_path):
    bt.publish(tmp_path, *fixture_batch())
    current = json.loads((tmp_path / 'baselines.json').read_bytes())
    (tmp_path / current['artifact_dir'] / 'Flat-trades.jsonl').write_text('stale')
    with pytest.raises(ValueError, match='checksum mismatch'):
        bt.read_published(tmp_path)


def test_fallback_confirmation_cannot_create_or_reuse_permission():
    time = datetime(2025, 1, 4, tzinfo=UTC)
    pair = bt.PAIRS['SOLUSDT']
    key = int(time.timestamp()), pair, 'long'
    trade = SimpleNamespace(pair=pair, is_short=False, leverage=1, open_date_utc=time)
    order = SimpleNamespace(safe_amount=.25, ft_price=100)
    strategy = SimpleNamespace(confirmed={}, events={key: 'allow'})
    with pytest.raises(RuntimeError, match='permit'):
        bt.consume_entry(strategy, trade, order, time)
    strategy.confirmed[key] = (D('.24'), 100)
    with pytest.raises(RuntimeError, match='permit'):
        bt.consume_entry(strategy, trade, order, time)
    strategy.confirmed[key] = (D('.25'), 100)
    bt.consume_entry(strategy, trade, order, time)
    with pytest.raises(RuntimeError, match='permit'):
        bt.consume_entry(strategy, trade, order, time)


def test_reference_is_bound_to_public_inputs_without_local_downloads():
    from hashlib import sha256

    report = json.loads((bt.HERE / 'baseline-summary.json').read_bytes())
    assert report['archives_sha256'] == sha256((bt.HERE / 'archive-lock.json').read_bytes()).hexdigest()
    assert report['rules_sha256'] == sha256(bt.SNAPSHOT.read_bytes()).hexdigest()
    assert report['mode'] == 'backtest' and report['dry_run'] is True
    assert report['orders_submitted'] == report['model_calls'] == 0
    assert set(report['ledgers_sha256']) == bt.LEDGERS
    assert tuple(result['group'] for result in report['results']) == bt.GROUPS
    for result in report['results']:
        assert result['count'] == result['decisions'].get('allow', 0)
        assert result['count'] == sum(result['by_pair'].values()) == sum(result['exits'].values())
        assert result['max_estimated_loss'] <= report['max_trade_risk_usdt']
        assert result['max_stake_usdt'] <= report['max_notional_usdt']
        assert result['final_usdt'] == pytest.approx(report['wallet_usdt'] + result['net_usdt'], abs=1e-8)
        pnl = result['gross_usdt'] - result['friction_usdt'] + result['funding_usdt']
        assert abs(result['net_usdt'] - pnl) <= result['count'] * 5e-9 + 2e-8
