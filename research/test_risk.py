from decimal import Decimal as D

from research.risk import COST, PAIRS, assess, rules, snap_price


def test_risk_rejects_price_off_frozen_exchange_tick():
    market_rules = rules()
    result = assess(
        PAIRS['SOLUSDT'], 'long', '100.001', 80, 0, 0, 0, 1, COST, market_rules
    )
    assert result.reason == 'off_price_tick'


def test_price_snap_rejects_nonpositive_or_invalid_tick():
    for price, tick in ((0, '0.01'), ('10', 0), ('NaN', '0.01')):
        try:
            snap_price(price, tick)
        except ValueError:
            pass
        else:
            raise AssertionError(f'accepted invalid price/tick {price} {tick}')


def test_price_snap_returns_decimal_tick_grid_value():
    assert snap_price(D('123.456'), D('0.01')) == D('123.46')


def decision(**changes):
    inputs = dict(pair=PAIRS['SOLUSDT'], side='short', price='100', free=80, losses=0,
                  streak=0, positions=0, leverage=1, fee=COST, markets=rules())
    return assess(**(inputs | changes))


def test_with_less_cash_than_ceiling_stake_is_reduced():
    small = decision(free='29.71')
    assert small.reason == 'allow' and small.stake == 28
    assert small.quantity == D('.28') and small.stake <= D('29.71') * D('.95')
    assert decision(free='29.71', actual='.29').reason == 'size_increase'
    assert decision(free='29.71', min_stake='28.1').reason == 'framework_minimum'
    assert decision(free='5').reason == 'below_notional'


def test_day_budget_counts_a_full_risk_unit_and_three_losses_brake():
    assert decision(losses='0.80', streak=2).reason == 'allow'
    assert decision(losses='0.8000001').reason == 'daily_brake'
    assert decision(streak=3).reason == 'daily_brake'


def test_market_size_caps_actual_quantity_and_cost_stress():
    normal = decision()
    assert normal.stake == 30 and normal.quantity == D('.30')
    stressed = decision(fee=COST * 2)
    assert stressed.reason == 'allow' and stressed.quantity < normal.quantity
    assert 0 < stressed.estimated_loss <= D('.4')
    assert decision(actual='.301').reason == 'off_grid'
    assert decision(actual='.31').reason == 'size_increase'
    assert decision(actual='.04').reason == 'below_min_or_over_max'
    assert decision(pair=PAIRS['BTCUSDT'], price='75000').reason == 'below_notional'


def test_bad_inputs_never_grant_a_permit():
    for overrides in [dict(pair='DOGE'), dict(side='buy'), dict(price='NaN'), dict(free=-1),
                      dict(streak=True), dict(positions=1), dict(leverage=2), dict(fee=0),
                      dict(actual='Infinity'), dict(losses='unknown'), dict(markets={})]:
        denied = decision(**overrides)
        assert denied.reason != 'allow' and denied.quantity == denied.stake == 0


def test_rules_cannot_silently_use_demo_or_repeated_filters(tmp_path):
    import json
    import pytest
    from research.risk import SNAPSHOT
    data = json.loads(SNAPSHOT.read_bytes())
    copy = tmp_path / 'snapshot.json'
    record = next(r for r in data['results'] if r['environment'] == 'live_public'
                  and r['path'] == '/fapi/v1/exchangeInfo')
    filters = record['sample']['symbols'][0]['filters']
    filters.append(filters[0])
    copy.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='duplicate'):
        rules(copy)
    record['environment'] = 'demo_public'
    copy.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        rules(copy)
