"""Group shortfalls produce concrete trades with bounded account funding."""
from copy import deepcopy
from datetime import datetime
from math import floor, isfinite
from zoneinfo import ZoneInfo

from logic.asset_allocation import cash_accounts, summary, validate, values
from logic.investment_execution import can_transfer_out
from logic.rebalance_steps import index_rebalance_inputs, plan_sales, prepare_funding, project_assets
from logic.rebalance_calculator import compute_realized_summary
from logic.trading_fees import estimate, plan_summary


def calculate(policy, assets, accounts, holdings, prices, fx, scenario, new_cash=0, threshold=5):
    saved_policy = deepcopy(policy)
    policy = validate(policy, assets, accounts)
    if scenario not in ('NEW_CASH', 'DRIFT', 'PERIODIC'):
        raise ValueError('리밸런싱 방식을 확인해주세요.')
    if not isfinite(fx) or fx <= 0 or not isfinite(new_cash) or new_cash < 0:
        raise ValueError('환율과 신규 투입액을 확인해주세요.')
    prices = {str(aid): float(price) for aid, price in prices.items()}
    positions = {str(a['id']): {'qty':0, 'eval_amt_krw':0} for a in assets}
    for holding in holdings:
        aid = str(holding['asset_id'])
        if aid in positions:
            positions[aid]['qty'] += float(holding['quantity'])
    for asset in assets:
        aid = str(asset['id'])
        if asset.get('is_deposit'):
            positions[aid]['qty'] = 0
        if positions[aid]['qty'] > 0 and (not isfinite(prices.get(aid, 0)) or prices.get(aid, 0) <= 0):
            raise ValueError(asset['name'] + '의 시세를 확인한 뒤 다시 계산해주세요.')
    all_values = values(assets, holdings, prices)
    initial = summary(policy, assets, all_values, accounts, fx, new_cash)
    excluded = {str(a['id']) for a in assets if a.get('is_deposit')}
    asset_values = {aid: (0 if aid in excluded else amount) for aid, amount in all_values.items()}
    for aid, amount in asset_values.items():
        positions[aid]['eval_amt_krw'] = amount
    total = initial['total_value']
    if total <= 0:
        raise ValueError('배분 대상 총평가액이 0원입니다.')
    inputs = index_rebalance_inputs(assets, accounts, holdings)
    ordered = sorted(accounts, key=lambda a: (int(a.get('priority', 99)), str(a['id'])))
    groups = {g['id']: g for g in policy['groups']}
    group_value = {g['group_id']: g['eval_amount'] for g in initial['groups']}
    assignments = policy['assignments']
    targets = {}
    sales = []
    needs_rebalance = scenario != 'DRIFT' or any(
        abs(row['drift_pct']) >= threshold for row in initial['groups'] if row['group_id'] in groups)
    for group in policy['groups']:
        excess = max(0, group_value.get(group['id'], 0) - total * group['target_weight'] / 100)
        for asset in assets:
            aid = str(asset['id'])
            entry = assignments.get(aid, {})
            if entry.get('group_id') != group['id'] or not entry.get('allow_sell'):
                continue
            if (scenario == 'NEW_CASH' or not needs_rebalance or asset.get('is_deposit')
                    or asset.get('is_active') is False or asset.get('include_in_rebalance') is False):
                continue
            price = prices.get(aid, 0)
            qty = min(positions[aid]['qty'], floor(excess / price)) if price > 0 else 0
            if qty:
                targets[aid] = dict(diff_qty=-qty, current_qty=positions[aid]['qty'], price=price)
                excess -= qty * price
    if targets:
        sales = plan_sales(targets, ordered, inputs)
    eligible_cash = {str(a['id']) for a in cash_accounts(policy, accounts)}
    krw = {str(a['id']): max(0, float(a.get('deposit_krw') or 0)) if str(a['id']) in eligible_cash else 0
           for a in accounts}
    usd = {str(a['id']): max(0, float(a.get('deposit_usd') or 0)) if str(a['id']) in eligible_cash else 0
           for a in accounts}
    today = datetime.now(ZoneInfo('Asia/Seoul')).date()
    paid_fees = 0
    for trade in sales:
        asset = inputs.assets[trade['asset_id']]
        account = inputs.accounts[trade['account_id']]
        currency = 'USD' if asset['market'] == 'US' else 'KRW'
        fee = estimate(account.get('fee_schedule') or {}, asset, today, trade['qty'],
                       trade['price'] / fx if currency == 'USD' else trade['price'])
        fee_krw = float((fee or {}).get('krw', 0))
        fee_usd = float((fee or {}).get('usd', 0))
        krw[account['id']] += (trade['total_krw'] if currency == 'KRW' else 0) - fee_krw
        usd[account['id']] += (trade['total_krw'] / fx if currency == 'USD' else 0) - fee_usd
        paid_fees += fee_krw + fee_usd * fx
        asset_values[trade['asset_id']] -= trade['total_krw']
    _, _, limits, planned = prepare_funding(accounts, ordered, holdings, sales, new_cash,
                                             'NEW_CASH', fx, inputs)
    pool = new_cash
    plan = list(sales)
    deposits, withdrawals = {}, {}
    for trade in sales:
        entry = assignments[trade['asset_id']]
        group_value[entry['group_id']] -= trade['total_krw']

    def required(account, asset, quantity):
        price = prices[str(asset['id'])]
        foreign = asset['market'] == 'US'
        fee = estimate(account.get('fee_schedule') or {}, asset, today, quantity,
                       price / fx if foreign else price) or {}
        fee_krw, fee_usd = float(fee.get('krw', 0)), float(fee.get('usd', 0))
        gross = quantity * price
        # Match the execution screen's default price/FX buffers, keeping reserve cash.
        desired_usd = (gross / fx * 1.01 + fee_usd) if foreign else 0
        use_usd = min(usd[account['id']], desired_usd)
        cash_needed = max(0, desired_usd - use_usd) * fx * 1.01 + fee_krw if foreign else gross * 1.01 + fee_krw
        injected = max(0, cash_needed - krw[account['id']])
        return cash_needed, use_usd, injected, fee_krw + fee_usd * fx

    def can_purchase(account, asset, quantity):
        cash_needed, _, injected, fee = required(account, asset, quantity)
        available = pool + sum(krw[a['id']] for a in ordered
                               if a['id'] != account['id'] and can_transfer_out(a))
        if injected > min(available, limits[account['id']]) + 1e-7:
            return False
        if account['account_type'] == 'IRP' and asset['is_risk_asset']:
            nav = krw[account['id']] + usd[account['id']] * fx + sum(
                qty * prices.get(aid, 0) for aid, qty in planned[account['id']].items())
            risk = sum(qty * prices.get(aid, 0) for aid, qty in planned[account['id']].items()
                       if inputs.assets.get(aid, {}).get('is_risk_asset'))
            if risk + quantity * prices[str(asset['id'])] > (nav + injected - fee) * 0.7 + 1e-7:
                return False
        return cash_needed >= 0

    if needs_rebalance:
        while True:
            bought = False
            pending = sorted(policy['groups'], key=lambda g: total * g['target_weight'] / 100 - group_value.get(g['id'], 0), reverse=True)
            for group in pending:
                aid = group.get('buy_asset_id')
                asset = inputs.assets.get(aid)
                if not asset or not assignments.get(aid, {}).get('allow_buy') or asset.get('is_deposit'):
                    continue
                price = prices.get(aid, 0)
                if price <= 0:
                    continue
                gap = total * group['target_weight'] / 100 - group_value.get(group['id'], 0)
                remaining = max(0, floor(gap / price + 1e-9))
                if not remaining:
                    continue
                for account in ordered:
                    acc_id = str(account['id'])
                    allowed = {str(a) for a in (asset.get('allowed_accounts') or [])}
                    if acc_id not in allowed or account['account_type'] == 'CMA':
                        continue
                    if asset['market'] == 'US' and not can_transfer_out(account):
                        continue
                    if acc_id not in planned:
                        continue
                    low, high = 0, remaining
                    while low < high:
                        mid = (low + high + 1) // 2
                        if can_purchase(account, asset, mid):
                            low = mid
                        else:
                            high = mid - 1
                    qty = low
                    if not qty:
                        continue
                    needed, use_usd, injected, fees = required(account, asset, qty)
                    own = min(needed, krw[acc_id])
                    krw[acc_id] -= own
                    usd[acc_id] -= use_usd
                    take = min(pool, injected)
                    pool -= take
                    outstanding = injected - take
                    deposits[acc_id] = deposits.get(acc_id, 0) + injected
                    for source in ordered:
                        sid = source['id']
                        if sid == acc_id or not can_transfer_out(source):
                            continue
                        move = min(krw[sid], outstanding)
                        krw[sid] -= move
                        outstanding -= move
                        withdrawals[sid] = withdrawals.get(sid, 0) + move
                    assert outstanding < 1e-6
                    limits[acc_id] -= injected
                    planned[acc_id][aid] = planned[acc_id].get(aid, 0) + qty
                    amount = qty * price
                    asset_values[aid] += amount
                    group_value[group['id']] = group_value.get(group['id'], 0) + amount
                    paid_fees += fees
                    existing = next((t for t in plan if t['type'] == 'BUY' and t['account_id'] == acc_id and t['asset_id'] == aid), None)
                    if existing:
                        existing['qty'] += qty
                        existing['total_krw'] += amount
                    else:
                        plan.append(dict(account_id=acc_id, account_alias=account['account_alias'],
                                         asset_id=aid, asset_name=asset['name'], type='BUY', qty=qty,
                                         price=price, total_krw=amount))
                    remaining -= qty
                    bought = True
                    if not remaining:
                        break
            if not bought:
                break
    # Valuation retains cash reserves; forecasted fees lower NAV once.
    projected_cash = total - paid_fees - sum(asset_values.values())
    projected = summary(policy, assets, asset_values,
                        [dict(id='forecast', account_type='종합매매', deposit_krw=projected_cash)],
                        fx)
    projected['excluded_deposit_value'] = initial['excluded_deposit_value']
    warnings = []
    for row in projected['groups']:
        key = row['group_id']
        if key in groups and row['drift_pct'] < -0.05:
            group = groups[key]
            if not group.get('buy_asset_id'):
                reason = '매수상품 등록 필요'
            elif prices.get(group['buy_asset_id'], 0) <= 0:
                reason = '선택한 매수상품의 시세 확인 필요'
            else:
                reason = '계좌·자금·한도·정수 수량과 여유율 제약'
            warnings.append(f"{row['name']} 목표 미달 {abs(row['drift_pct']):.2f}%p · {reason}")
    if any(str(a['ticker']).upper() == 'PDBC' and asset_values[str(a['id'])] > 0 for a in assets):
        warnings.insert(0, 'PDBC 보유분은 금(대체투자)에 합산하고 신규 매수·자동 매도 추천은 중단합니다.')
    if any(assignments.get(str(a['id']), {}).get('group_id') == 'us_bond'
           and not assignments.get(str(a['id']), {}).get('allow_buy')
           and not assignments.get(str(a['id']), {}).get('allow_sell')
           and asset_values[str(a['id'])] > 0 for a in assets):
        warnings.insert(0, '기존 미국 채권 보유분은 미국채권에 합산하고 신규 매수는 미국 10년 환노출 국채로 단일화합니다.')
    if not needs_rebalance:
        warnings.append('모든 자산군이 허용 괴리율 이내입니다.')
    transfers = [dict(account_id=aid, account_alias=inputs.accounts[aid]['account_alias'], type=kind,
                      amount=amount, msg=f"{inputs.accounts[aid]['account_alias']} {'입금' if kind == 'DEPOSIT' else '출금'} 준비")
                 for kind, rows in (('DEPOSIT', deposits), ('WITHDRAW', withdrawals))
                 for aid, amount in rows.items() if amount > 0]
    simulated = project_assets([a for a in assets if str(a['id']) not in excluded], positions, plan)
    for row in simulated:
        row['projected_weight'] = row['projected_val'] / projected['total_value'] * 100
        row.update(target_weight=0, drift=0)
    return dict(success=True, message='자산군별 리밸런싱 계산 완료', trade_plan=plan, transfer_plan=transfers,
                simulated_assets=simulated, allocation=projected, allocation_before=initial,
                allocation_snapshot=saved_policy, include_deposits=False, total_sim=projected['total_value'], scale_max=5,
                warnings=warnings, realized_summary=compute_realized_summary(plan),
                fee_summary=plan_summary(plan, accounts, assets, today, fx))
