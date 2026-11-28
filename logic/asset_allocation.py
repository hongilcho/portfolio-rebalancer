"""Explicit portfolio allocation. Never modifies accounting records."""
from copy import deepcopy
import math

GROUPS = (
    ('equity', '주식', 60),
    ('us10_open', '미국 10년 국채 · 환노출', 13),
    ('us10_hedged', '미국 10년 국채 · 환헤지', 12),
    ('us30_open', '미국 30년 국채 · 환노출', 5),
    ('gold', '금(대체투자)', 10),
)
GROUP_IDS = {key for key, _, _ in GROUPS}


def normalize(policy):
    """Read the earlier local six-group draft without rewriting stored records."""
    if not isinstance(policy, dict) or type(policy.get('version')) is not int:
        raise ValueError('자산군 설정 형식을 확인해주세요.')
    result = deepcopy(policy)
    if result['version'] == 1:
        groups = result.get('groups')
        if (not isinstance(groups, list) or len(groups) != 6
                or any(not isinstance(g, dict) or not isinstance(g.get('id'), str) for g in groups)
                or {g['id'] for g in groups} != GROUP_IDS | {'commodities'}):
            raise ValueError('기존 자산군 설정을 확인해주세요.')
        commodity = next(g for g in groups if g['id'] == 'commodities')
        if commodity.get('target_weight') != 0:
            raise ValueError('기존 원자재 목표비중을 확인해주세요.')
        result['groups'] = [g for g in groups if g['id'] != 'commodities']
        entries = result.get('assignments')
        if not isinstance(entries, dict) or any(not isinstance(e, dict) for e in entries.values()):
            raise ValueError('종목의 자산군 연결을 확인해주세요.')
        for entry in entries.values():
            if entry.get('group_id') == 'commodities':
                entry['group_id'] = 'gold'
        result['version'] = 2
    if result['version'] != 2:
        raise ValueError('자산군 설정 형식을 확인해주세요.')
    if isinstance(result.get('groups'), list):
        for group in result['groups']:
            if isinstance(group, dict) and group.get('id') == 'gold':
                group['name'] = '금(대체투자)'
    return result


def validate(policy, assets, accounts):
    policy = normalize(policy)
    groups = policy.get('groups', [])
    if (not isinstance(groups, list) or len(groups) != len(GROUPS)
            or any(not isinstance(g, dict) or not isinstance(g.get('id'), str) for g in groups)
            or {g['id'] for g in groups} != GROUP_IDS):
        raise ValueError('다섯 자산군을 중복 없이 설정해주세요.')
    total = 0
    for group in groups:
        weight = group.get('target_weight')
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or not 0 <= weight <= 100:
            raise ValueError('목표비중은 0~100 사이의 숫자여야 합니다.')
        total += weight
    if abs(total - 100) > 1e-6:
        raise ValueError('자산군 목표비중의 합계는 100%여야 합니다.')
    asset_map = {str(a['id']): a for a in assets}
    assignments = policy.get('assignments', {})
    if not isinstance(assignments, dict):
        raise ValueError('종목의 자산군 연결을 확인해주세요.')
    for aid, entry in assignments.items():
        if (not isinstance(entry, dict) or aid not in asset_map
                or not isinstance(entry.get('group_id'), str) or entry['group_id'] not in GROUP_IDS):
            raise ValueError('현재 포트폴리오의 종목과 자산군을 선택해주세요.')
        if any(type(entry.get(key)) is not bool for key in ('allow_buy', 'allow_sell')):
            raise ValueError('매수·매도 추천 허용 여부를 확인해주세요.')
        asset = asset_map[aid]
        name = ''.join(asset.get('name', '').upper().split())
        legacy = str(asset['ticker']).upper() == 'PDBC'
        legacy = legacy or any(word in name for word in ('나스닥100', '배당다우존스', 'CSI300', '차이나H'))
        legacy = legacy or (entry['group_id'] == 'equity' and str(asset['ticker']).upper() != 'VT')
        if legacy and (entry['allow_buy'] or entry['allow_sell']):
            raise ValueError('기존 주식형 ETF와 원자재는 신규 매수·자동 매도 추천에서 제외합니다.')
        if str(asset['ticker']).upper() == 'PDBC' and entry['group_id'] != 'gold':
            raise ValueError('PDBC는 금(대체투자) 자산군에 연결해주세요.')
    for group in groups:
        buy = group.get('buy_asset_id')
        if buy is not None and (not isinstance(buy, str) or buy not in asset_map):
            raise ValueError('현재 포트폴리오에 등록된 매수상품을 선택해주세요.')
        members = [aid for aid, entry in assignments.items()
                   if entry['group_id'] == group['id'] and entry['allow_buy']]
        if members != ([buy] if buy else []):
            raise ValueError('각 자산군의 신규 매수상품은 하나만 선택해주세요.')
        if buy and (not asset_map[buy].get('is_active', True) or asset_map[buy].get('is_deposit')
                    or asset_map[buy].get('include_in_rebalance') is False):
            raise ValueError('신규 매수상품은 리밸런싱에 포함된 활성 투자 종목이어야 합니다.')
    if type(policy.get('include_cma_cash')) is not bool:
        raise ValueError('CMA 예수금 포함 여부를 확인해주세요.')
    return policy


def values(assets, holdings, prices):
    result = {str(a['id']): 0.0 for a in assets}
    for holding in holdings:
        aid = str(holding['asset_id'])
        if aid in result:
            result[aid] += float(holding['quantity']) * float(prices.get(aid, 0))
    for asset in assets:
        aid = str(asset['id'])
        if asset.get('is_deposit') and float(asset.get('deposit_principal') or 0) > 0:
            result[aid] = float(prices.get(aid, 0))
    return result


def cash_accounts(policy, accounts):
    return [a for a in accounts if policy['include_cma_cash'] or a['account_type'] != 'CMA']


def summary(policy, assets, asset_values, accounts, fx, new_cash=0):
    policy = normalize(policy)
    groups = {g['id']: g for g in policy['groups']}
    names = {key: name for key, name, _ in GROUPS}
    grouped = {key: [] for key in groups}
    deposit_value = sum(asset_values.get(str(a['id']), 0) for a in assets if a.get('is_deposit'))
    selected_value, unassigned_value = 0, 0
    for asset in assets:
        aid = str(asset['id'])
        if asset.get('is_deposit'):
            continue
        value = asset_values.get(aid, 0)
        selected_value += value
        entry = policy['assignments'].get(aid, {})
        group = entry.get('group_id')
        if group not in grouped:
            unassigned_value += value
            continue
        if value or entry:
            grouped[group].append(dict(asset_id=aid, name=asset['name'], eval_amount=value,
                                       allow_buy=entry.get('allow_buy', False), allow_sell=entry.get('allow_sell', False)))
    cash = sum(float(a.get('deposit_krw') or 0) + float(a.get('deposit_usd') or 0) * fx
               for a in cash_accounts(policy, accounts)) + new_cash
    total = selected_value + cash
    rows = []
    for key in [*groups, 'cash']:
        members = grouped.get(key, [])
        value = cash if key == 'cash' else sum(a['eval_amount'] for a in members)
        if key == 'cash' and not value:
            continue
        weight = value / total * 100 if total > 0 else 0
        target = groups.get(key, {}).get('target_weight', 0)
        rows.append(dict(asset_id='group:' + key, group_id=key,
                         name=names.get(key, '투자 대기 예수금'),
                         eval_amount=value, weight_pct=weight, target_weight_pct=target,
                         drift_pct=weight-target, members=members))
    return dict(mode='GROUPS', revision=policy.get('revision', 0), total_value=total, groups=rows,
                cash_value=cash, include_cma_cash=policy['include_cma_cash'],
                include_deposits=False, deposit_value=0,
                excluded_deposit_value=deposit_value,
                unassigned_value=unassigned_value)


def validate_plan(policy, lines):
    """The current rule gates new plans. Saved policy snapshots preserve their basis."""
    policy = normalize(policy)
    for line in lines:
        entry = policy['assignments'].get(str(line['asset_id']), {})
        key = 'allow_buy' if line['type'] == 'BUY' else 'allow_sell'
        if not entry.get(key):
            raise ValueError('추천이 중단된 종목이 계획에 있습니다. 최신 자산군 설정으로 다시 계산해주세요.')
