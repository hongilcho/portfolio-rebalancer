"""Group decisions use real symbols/accounts, while financial records stay immutable."""
from copy import deepcopy

import pytest

from logic.asset_allocation import GROUPS, summary, validate
from logic.group_rebalance import calculate
from logic.investment_execution import build_steps


def sample():
    accounts = [
        dict(id='us', account_alias='해외 ETF 계좌', account_type='종합매매', priority=2,
             deposit_krw=300, deposit_usd=0),
        dict(id='isa', account_alias='ISA', account_type='ISA', priority=1,
             deposit_krw=0, deposit_usd=0),
    ]
    specs = [
        ('vt', 'VT', 'VT', 'US', True, ['us']),
        ('old', 'LEGACY', 'LEGACY', 'KR', True, ['isa']),
        ('pdbc', 'PDBC', 'PDBC', 'US', True, ['us']),
        ('ten', 'ACE 미국10년국채액티브', '476760', 'KR', False, ['isa']),
        ('thirty', 'ACE 미국30년국채액티브', '453850', 'KR', False, ['isa']),
        ('gold', 'KRX 금현물', 'M04020000', 'KR', False, ['us']),
    ]
    assets = [
        dict(id=aid, name=name, ticker=ticker, market=market, is_risk_asset=risk,
             allowed_accounts=allowed, is_active=True, include_in_rebalance=True, portfolio_id='p')
        for aid, name, ticker, market, risk, allowed in specs
    ]
    group_map = {
        'vt': 'equity', 'old': 'equity', 'pdbc': 'gold',
        'ten': 'us_bond', 'thirty': 'us_bond', 'gold': 'gold',
    }
    buy_map = {'equity': 'vt', 'us_bond': 'ten', 'gold': 'gold'}
    policy = dict(
        version=3,
        revision=1,
        include_cma_cash=False,
        groups=[dict(id=key, name=name, target_weight=weight, buy_asset_id=buy_map.get(key))
                for key, name, weight in GROUPS],
        assignments={
            aid: dict(group_id=group, allow_buy=aid in buy_map.values(),
                      allow_sell=aid not in ('old', 'pdbc', 'thirty'))
            for aid, group in group_map.items()
        },
    )
    holdings = [
        dict(account_id='isa', asset_id='old', quantity=6, avg_price=100),
        dict(account_id='us', asset_id='pdbc', quantity=1, avg_price=100),
    ]
    prices = dict(vt=100, old=100, pdbc=100, ten=10, thirty=10, gold=10)
    return policy, assets, accounts, holdings, prices


def compute(state, scenario='NEW_CASH', cash=0):
    policy, assets, accounts, holdings, prices = state
    return calculate(policy, assets, accounts, holdings, prices, 1, scenario, cash, 0)


def test_legacy_equities_count_towards_group_and_pdbc_stays_in_denominator():
    state = sample()
    original = deepcopy(state)
    result = compute(state)
    initial = {r['group_id']: r for r in result['allocation_before']['groups']}
    assert result['allocation_before']['total_value'] == 1000
    assert initial['equity']['weight_pct'] == 60
    assert initial['gold']['weight_pct'] == 10
    assert not any(t['asset_id'] in ('vt', 'old', 'pdbc', 'thirty') for t in result['trade_plan'])
    assert sum(g['weight_pct'] for g in result['allocation']['groups']) == pytest.approx(100)
    assert state == original


@pytest.mark.parametrize('scenario', ['NEW_CASH', 'DRIFT', 'PERIODIC'])
def test_old_equities_pdbc_and_legacy_bonds_never_appear_in_recommended_trades(scenario):
    state = sample()
    state[3].append(dict(account_id='isa', asset_id='thirty', quantity=50, avg_price=10))
    result = compute(state, scenario, 500)
    assert all(t['asset_id'] not in ('old', 'pdbc', 'thirty') for t in result['trade_plan'])
    assert all(t['qty'] > 0 and int(t['qty']) == t['qty'] for t in result['trade_plan'])
    assert any('PDBC' in message for message in result['warnings'])
    assert any('미국 10년 환노출' in message for message in result['warnings'])


def test_us_bonds_share_single_group_and_only_10y_open_is_bought():
    state = sample()
    # Hold 100 KRW of 30Y bond + 50 KRW of 10Y bond = 150 KRW (15% of 1000 vs 30% target)
    state[3].extend([
        dict(account_id='isa', asset_id='thirty', quantity=10, avg_price=10),
        dict(account_id='isa', asset_id='ten', quantity=5, avg_price=10),
    ])
    state[2][0]['deposit_krw'] = 150
    result = compute(state)
    before = {g['group_id']: g for g in result['allocation_before']['groups']}
    assert before['us_bond']['name'] == '미국채권'
    assert before['us_bond']['eval_amount'] == 150
    assert before['us_bond']['target_weight_pct'] == 30
    assert {m['asset_id'] for m in before['us_bond']['members']} == {'ten', 'thirty'}
    buys = [t for t in result['trade_plan'] if t['type'] == 'BUY']
    assert buys and all(t['asset_id'] == 'ten' for t in buys)


def test_stopped_products_and_legacy_bonds_cannot_be_enabled_by_the_client():
    for aid in ('old', 'pdbc'):
        for field in ('allow_buy', 'allow_sell'):
            policy, assets, accounts, _, _ = sample()
            policy['assignments'][aid][field] = True
            with pytest.raises(ValueError, match='기존 주식형'):
                validate(policy, assets, accounts)
    for field in ('allow_buy', 'allow_sell'):
        policy, assets, accounts, _, _ = sample()
        policy['assignments']['thirty'][field] = True
        if field == 'allow_buy':
            policy['assignments']['ten']['allow_buy'] = False
            next(g for g in policy['groups'] if g['id'] == 'us_bond')['buy_asset_id'] = 'thirty'
        with pytest.raises(ValueError, match='미국 10년 환노출'):
            validate(policy, assets, accounts)


def test_unregistered_bond_buy_asset_shows_target_gap_warning():
    state = sample()
    next(g for g in state[0]['groups'] if g['id'] == 'us_bond')['buy_asset_id'] = None
    state[0]['assignments']['ten']['allow_buy'] = False
    result = compute(state, cash=100)
    assert any('미국채권' in w and '등록' in w for w in result['warnings'])
    assert all(t['asset_id'] in {a['id'] for a in state[1]} for t in result['trade_plan'])


def test_dollars_remain_local_to_their_account_and_are_not_spent_twice():
    state = sample()
    policy, assets, accounts, holdings, prices = state
    accounts[0].update(deposit_krw=0, deposit_usd=1000)
    result = compute(state)
    buys = result['trade_plan']
    assert buys and all(t['account_id'] == 'us' and t['asset_id'] == 'vt' for t in buys)
    assert sum(t['total_krw'] for t in buys) <= 1000
    assert not result['transfer_plan']


def test_cash_locked_in_isa_cannot_be_used_for_vt():
    state = sample()
    state[2][0].update(deposit_krw=0)
    state[2][1].update(deposit_krw=1000)
    result = compute(state)
    assert all(t['asset_id'] != 'vt' for t in result['trade_plan'])
    assert all(t['type'] != 'WITHDRAW' or t['account_id'] != 'isa' for t in result['transfer_plan'])
    assert any(w.startswith('주식') for w in result['warnings'])


def test_optional_cma_cash_is_included_only_once():
    state = sample()
    state[2].append(dict(id='cma', account_alias='CMA', account_type='CMA', priority=99, deposit_krw=200, deposit_usd=50))
    assert compute(state)['allocation_before']['total_value'] == 1000
    state[0]['include_cma_cash'] = True
    assert compute(state)['allocation_before']['total_value'] == 1250


def test_irp_risk_limit_uses_existing_legacy_holdings():
    state = sample()
    state[2][1].update(account_type='IRP', deposit_krw=1000)
    state[1][0]['allowed_accounts'] = ['isa']
    result = compute(state)
    assert all(not (t['asset_id'] == 'vt' and t['account_id'] == 'isa') for t in result['trade_plan'])


def test_group_plans_feed_existing_investment_steps_without_touching_journal():
    policy, assets, accounts, holdings, prices = sample()
    result = calculate(policy, assets, accounts, holdings, prices, 1, 'NEW_CASH', 500, 5)
    result['scenario'] = 'NEW_CASH'
    before = deepcopy((accounts, holdings))
    steps = build_steps(
        result, accounts, assets,
        dict(representative_account_id='us', additional_cash_krw=500, usd_krw=1,
             price_buffer_percent=1, fx_buffer_percent=1, source_limits={}),
    )
    assert steps and any(s['kind'] == 'BUY' for s in steps)
    assert (accounts, holdings) == before


def test_rebalance_api_dispatches_using_saved_policy(monkeypatch):
    from backend.routers import rebalance
    policy, assets, accounts, holdings, prices = sample()
    monkeypatch.setattr(rebalance, 'get_rebalance_batch_data', lambda _: dict(
        allocation_policy=policy, assets=assets, accounts=accounts, holdings=holdings))
    monkeypatch.setattr(rebalance.market_service, 'get_prices', lambda **_: ([], prices))
    monkeypatch.setattr(rebalance.market_service, 'request_snapshot', lambda: dict(usd_krw=1))
    result = rebalance.calculate_plan(rebalance.CalculateRebalanceRequest(portfolio_id='p'))
    assert result['allocation']['mode'] == 'GROUPS'
    assert result['allocation_snapshot'] == policy


@pytest.mark.parametrize('field,value', [
    ('groups', None), ('groups', [None] * 6), ('assignments', []),
    ('assignments', {'old': None}), ('version', True),
])
def test_malformed_settings_fail_as_validation_errors(field, value):
    policy, assets, accounts, _, _ = sample()
    policy[field] = value
    with pytest.raises(ValueError):
        validate(policy, assets, accounts)


def test_known_legacy_product_stays_protected_after_reclassification():
    policy, assets, accounts, _, _ = sample()
    assets[1]['name'] = 'KODEX 미국나스닥100'
    policy['assignments']['old'].update(group_id='us_bond', allow_sell=True)
    with pytest.raises(ValueError, match='기존 주식형'):
        validate(policy, assets, accounts)


def test_inactive_protected_and_unmapped_holdings_still_count():
    state = sample()
    state[1][1].update(is_active=False, include_in_rebalance=False)
    state[1][2].update(is_active=False, include_in_rebalance=False)
    del state[0]['assignments']['old']
    result = compute(state)
    rows = {g['group_id']: g for g in result['allocation_before']['groups']}
    assert result['allocation_before']['unassigned_value'] == 600
    assert rows['gold']['eval_amount'] == 100
    assert 'unmapped' not in rows
    assert result['allocation_before']['total_value'] == 1000
    assert all(t['asset_id'] not in ('old', 'pdbc') for t in result['trade_plan'])


def test_sales_of_enabled_new_products_do_not_sell_protected_equities():
    state = sample()
    state[3].append(dict(account_id='us', asset_id='vt', quantity=50, avg_price=90))
    result = compute(state, 'PERIODIC')
    sales = [t for t in result['trade_plan'] if t['type'] == 'SELL']
    assert sales and all(t['asset_id'] == 'vt' for t in sales)
    assert result['allocation']['total_value'] == pytest.approx(result['allocation_before']['total_value'])


def test_unknown_or_duplicate_group_and_nonfinite_weight_rejected():
    for mutation in ('duplicate', 'unknown_buy', 'nonfinite'):
        policy, assets, accounts, _, _ = sample()
        if mutation == 'duplicate':
            policy['groups'][1]['id'] = 'equity'
        elif mutation == 'unknown_buy':
            policy['groups'][0]['buy_asset_id'] = ['vt']
        else:
            policy['groups'][0]['target_weight'] = float('nan')
        with pytest.raises(ValueError):
            validate(policy, assets, accounts)


def deposit_state():
    state = sample()
    state[1].append(dict(
        id='deposit', name='군인공제회 예금', ticker='QA-DEP', market='KR',
        is_deposit=True, deposit_principal=5000, is_risk_asset=False, is_active=True,
        include_in_rebalance=False, allowed_accounts=['isa'], portfolio_id='p',
    ))
    state[4]['deposit'] = 5000
    return state


def test_gold_and_pdbc_share_one_target_without_changing_product_permissions():
    state = sample()
    state[3].append(dict(account_id='us', asset_id='gold', quantity=5, avg_price=10))
    result = compute(state)
    rows = {g['group_id']: g for g in result['allocation_before']['groups']}
    assert rows['gold']['name'] == '금(대체투자)'
    assert rows['gold']['eval_amount'] == 150
    assert rows['gold']['target_weight_pct'] == 10
    assert {m['asset_id'] for m in rows['gold']['members']} == {'gold', 'pdbc'}
    assert 'commodities' not in rows
    assert not any(t['asset_id'] == 'pdbc' for t in result['trade_plan'])


def test_deposits_are_always_excluded_from_allocation_and_recommendations():
    state = deposit_state()
    original = deepcopy(state)
    policy, assets, accounts, holdings, prices = state
    without_deposit = calculate(policy, assets[:-1], accounts, holdings, {k: v for k, v in prices.items() if k != 'deposit'}, 1, 'NEW_CASH')
    excluded = calculate(policy, assets, accounts, holdings, prices, 1, 'NEW_CASH')
    assert without_deposit['allocation_before']['total_value'] == 1000
    assert excluded['allocation_before']['total_value'] == 1000
    assert excluded['allocation_before']['excluded_deposit_value'] == 5000
    assert excluded['allocation']['total_value'] == 1000
    assert excluded['include_deposits'] is False
    assert excluded['allocation']['include_deposits'] is False
    assert all(g['group_id'] != 'unmapped' for g in excluded['allocation']['groups'])
    assert all(a['asset_id'] != 'deposit' for a in excluded['simulated_assets'])
    assert excluded['trade_plan'] == without_deposit['trade_plan']
    assert not any(t['asset_id'] == 'vt' for t in excluded['trade_plan'])
    assert state == original


def test_excluded_deposits_do_not_require_quotes_to_calculate():
    state = deposit_state()
    state[4]['deposit'] = 0
    policy, assets, accounts, holdings, prices = state
    result = calculate(policy, assets, accounts, holdings, prices, 1, 'NEW_CASH')
    assert result['allocation_before']['total_value'] == 1000


def test_v1_and_v2_policies_upgrade_seamlessly_to_v3_without_mutating_snapshot():
    _, assets, accounts, holdings, prices = sample()
    v2_policy = dict(
        version=2, revision=2, include_cma_cash=False,
        groups=[
            dict(id='equity', name='주식', target_weight=60, buy_asset_id='vt'),
            dict(id='us10_open', name='미국 10년 국채 · 환노출', target_weight=13, buy_asset_id='ten'),
            dict(id='us10_hedged', name='미국 10년 국채 · 환헤지', target_weight=12, buy_asset_id=None),
            dict(id='us30_open', name='미국 30년 국채 · 환노출', target_weight=5, buy_asset_id='thirty'),
            dict(id='gold', name='금(대체투자)', target_weight=10, buy_asset_id='gold'),
        ],
        assignments={
            'vt': dict(group_id='equity', allow_buy=True, allow_sell=True),
            'old': dict(group_id='equity', allow_buy=False, allow_sell=False),
            'pdbc': dict(group_id='gold', allow_buy=False, allow_sell=False),
            'ten': dict(group_id='us10_open', allow_buy=True, allow_sell=True),
            'thirty': dict(group_id='us30_open', allow_buy=True, allow_sell=True),
            'gold': dict(group_id='gold', allow_buy=True, allow_sell=True),
        },
    )
    original_v2 = deepcopy(v2_policy)
    norm_v2 = validate(v2_policy, assets, accounts)
    assert norm_v2['version'] == 3
    assert [(g['id'], g['target_weight'], g['buy_asset_id']) for g in norm_v2['groups']] == [
        ('equity', 60, 'vt'), ('us_bond', 30, 'ten'), ('gold', 10, 'gold'),
    ]
    assert norm_v2['assignments']['ten'] == dict(group_id='us_bond', allow_buy=True, allow_sell=True)
    assert norm_v2['assignments']['thirty'] == dict(group_id='us_bond', allow_buy=False, allow_sell=False)
    result = calculate(v2_policy, assets, accounts, holdings, prices, 1, 'NEW_CASH')
    assert result['allocation_snapshot'] == original_v2
    assert v2_policy == original_v2
    assert all(t['asset_id'] != 'thirty' for t in result['trade_plan'])

    # v1 (6 groups including commodities) chains cleanly v1 -> v2 -> v3
    v1_policy = deepcopy(original_v2)
    v1_policy['version'] = 1
    v1_policy['groups'].append(dict(id='commodities', name='원자재', target_weight=0, buy_asset_id=None))
    v1_policy['assignments']['pdbc']['group_id'] = 'commodities'
    norm_v1 = validate(v1_policy, assets, accounts)
    assert norm_v1['version'] == 3
    assert norm_v1['assignments']['pdbc']['group_id'] == 'gold'
    assert norm_v1['assignments']['thirty'] == dict(group_id='us_bond', allow_buy=False, allow_sell=False)


@pytest.mark.parametrize('old_display_option', [True, False])
def test_dashboard_and_api_allocation_cannot_include_deposits(monkeypatch, old_display_option):
    from backend.routers import rebalance
    policy, assets, accounts, holdings, prices = deposit_state()
    before = deepcopy((assets, accounts, holdings))
    report = summary(policy, assets, {**prices, 'old': 600, 'pdbc': 100, 'vt': 0, 'ten': 0, 'thirty': 0, 'gold': 0}, accounts, 1)
    assert report['total_value'] == 1000
    assert report['include_deposits'] is False
    assert report['excluded_deposit_value'] == 5000
    monkeypatch.setattr(rebalance, 'get_rebalance_batch_data', lambda _: dict(
        allocation_policy=policy, assets=assets, accounts=accounts, holdings=holdings))
    monkeypatch.setattr(rebalance.market_service, 'get_prices', lambda **_: ([], prices))
    monkeypatch.setattr(rebalance.market_service, 'request_snapshot', lambda: dict(usd_krw=1))
    result = rebalance.calculate_plan(rebalance.CalculateRebalanceRequest(
        portfolio_id='p', include_deposits=old_display_option))
    assert result['allocation_before']['total_value'] == 1000
    assert result['include_deposits'] is False
    assert (assets, accounts, holdings) == before
