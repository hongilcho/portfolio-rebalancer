"""Pure normalization, transfer pairing, cash-first ordering & deduplication for Namuh transactions.

No database connections or network calls are made in this module.
All inputs come from `broker_activity_sync.read_discovery_snapshot` and raw NH API dicts.
"""
from datetime import date
import hashlib
import math
import re

UNSUPPORTED_ACCOUNT_TYPES = frozenset({'ISA', 'IRP', '연금저축계좌', '연금', 'PENSION'})
SKIPPED_ACCOUNT_TYPES = frozenset({'정기예금'})

STOCK_SETTLEMENT_KEYWORDS = (
    '코스피매수', '코스피매도',
    '코스닥매수', '코스닥매도',
    '거래소매수', '거래소매도',
    '코넥스매수', '코넥스매도',
    '외화증권매수', '외화증권매도',
    '해외주식매수', '해외주식매도',
    '금현물매수', '금현물매도',
    '주식매수', '주식매도',
    'ETF매수', 'ETF매도',
)

CMA_SWEEP_KEYWORDS = ('발행어음', 'MMW', 'CMA어음', 'CMARP', 'RP매수', 'RP매도', 'RP환매', '수시RP')


def clean_account_digits(raw) -> str:
    return ''.join(ch for ch in str(raw or '') if ch.isdigit())


def mask_account_no(raw) -> str:
    digits = clean_account_digits(raw)
    if len(digits) < 6:
        return '***'
    return f'{digits[:3]}-****-{digits[-3:]}'


def _iso_date(raw) -> str | None:
    s = str(raw or '').strip().replace('-', '').replace('.', '').replace('/', '')
    if len(s) != 8 or not s.isdigit():
        return None
    formatted = f'{s[:4]}-{s[4:6]}-{s[6:8]}'
    try:
        date.fromisoformat(formatted)
        return formatted
    except ValueError:
        return None


def _clean_kr_ticker(raw) -> str:
    s = str(raw or '').strip().upper()
    if len(s) == 7 and s.startswith('A') and s[1:].isalnum():
        return s[1:]
    return s


def _clean_us_ticker(raw) -> str:
    s = str(raw or '').strip().upper()
    s = re.sub(r'\s+(US|NAS|NYS|AMS)$', '', s)
    return s.strip()


def _clean_order_no(raw) -> str:
    if raw is None:
        return ''
    s = str(raw).strip()
    if not s:
        return ''
    try:
        val = int(float(s))
        return str(val) if val > 0 else ''
    except (TypeError, ValueError):
        digits = ''.join(ch for ch in s if ch.isdigit())
        return digits.lstrip('0') or ''


def _sha256_hex(*parts) -> str:
    joined = '|'.join(str(p) for p in parts)
    return hashlib.sha256(joined.encode('utf-8')).hexdigest()


def _num_str(val, decimals: int = 4) -> str:
    try:
        f = float(val or 0.0)
    except (TypeError, ValueError):
        f = 0.0
    if decimals <= 0:
        return str(int(round(f)))
    return f'{f:.{decimals}f}'


def _is_cma_sweep(ticker: str, summary: str, item_name: str = '') -> bool:
    t = ticker.upper()
    if t.startswith('NHKRCMA') or t.startswith('RP'):
        return True
    compact = (summary + ' ' + item_name).replace(' ', '').upper()
    return any(kw.upper() in compact for kw in CMA_SWEEP_KEYWORDS)


def _is_stock_settlement_row(summary: str) -> bool:
    compact = summary.replace(' ', '')
    return any(kw in compact for kw in STOCK_SETTLEMENT_KEYWORDS)


def _match_asset(assets_by_portfolio: list, account_id: str, market: str, ticker: str, item_name: str = ''):
    t_upper = ticker.strip().upper()
    candidates = [
        a for a in assets_by_portfolio
        if a.get('market') == market and not a.get('is_deposit')
    ]
    exact = [a for a in candidates if str(a.get('ticker') or '').strip().upper() == t_upper]
    if not exact and market == 'KR' and t_upper.startswith('M0402'):
        exact = [
            a for a in candidates
            if str(a.get('ticker') or '').strip().upper().startswith('M0402')
            or '금' in str(a.get('name') or '')
        ]
    if not exact and item_name:
        clean_nm = item_name.strip().upper()
        exact = [a for a in candidates if str(a.get('name') or '').strip().upper() == clean_nm]
    if not exact:
        return None, 'UNMAPPED_ASSET'
    allowed_match = next((a for a in exact if str(account_id) in (a.get('allowed_accounts') or [])), None)
    if allowed_match:
        return allowed_match, None
    return exact[0], 'DISALLOWED_ACCOUNT'


def _propose_dividend_ex_date(
    dividend_cache: dict,
    existing_notices: list,
    account_id: str,
    asset: dict | None,
    event_date: str,
) -> str | None:
    if not asset:
        return None
    market = asset.get('market', 'KR')
    ticker = str(asset.get('ticker') or '').strip().upper()
    cache_rows = dividend_cache.get(f'div_{market}_{ticker}') or []
    used_dates = {
        str((n.get('payload') or {}).get('dividend_ex_date') or '')
        for n in existing_notices
        if n.get('kind') == 'DIVIDEND'
        and str(n.get('account_id')) == str(account_id)
        and str((n.get('payload') or {}).get('asset_id') or '') == str(asset['id'])
        and not (n.get('payload') or {}).get('tax_receipt_id')
    }
    eligible = [
        str(d.get('date'))
        for d in cache_rows
        if d.get('date') and str(d['date']) <= event_date and str(d['date']) not in used_dates
    ]
    if not eligible:
        return None
    return sorted(eligible)[-1]


def classify_accounts_for_discovery(accounts: list, allowed_api_digits: set | None = None, portfolio_id: str | None = None):
    """Partition app accounts into supported API targets vs unsupported accounts."""
    supported = []
    unsupported = []
    scoped = [
        a for a in accounts
        if not portfolio_id or portfolio_id == 'all' or str(a.get('portfolio_id')) == str(portfolio_id)
    ]
    for acc in scoped:
        acc_type = str(acc.get('account_type') or '').strip()
        digits = clean_account_digits(acc.get('account_no'))
        if acc_type in SKIPPED_ACCOUNT_TYPES or len(digits) < 8:
            continue
        info = {
            'account_id': str(acc['id']),
            'portfolio_id': str(acc['portfolio_id']),
            'portfolio_name': acc.get('portfolio_name') or str(acc['portfolio_id']),
            'account_alias': acc['account_alias'],
            'account_type': acc_type,
            'masked_account_no': mask_account_no(digits),
        }
        if acc_type in UNSUPPORTED_ACCOUNT_TYPES:
            unsupported.append({**info, 'reason': '절세·연금계좌(ISA/연금저축/IRP)는 나무 Open API 정책상 거래 조회가 지원되지 않습니다.'})
            continue
        if allowed_api_digits is not None and digits not in allowed_api_digits:
            unsupported.append({**info, 'reason': '현재 나무 Open API 토큰에 연결되지 않은 계좌입니다.'})
            continue
        supported.append(acc)
    return supported, unsupported


def normalize_broker_activities(
    snapshot: dict,
    account_payloads: dict,
    *,
    start_date: str,
    end_date: str,
    portfolio_id: str | None = None,
) -> dict:
    """
    Convert raw NH API payloads per account_id into sorted, paired, deduplicated candidates.

    `account_payloads[account_id]` shape:
      {
        "kr_executions": { "YYYY-MM-DD": [ ... ], ... },
        "gold_executions": { "YYYY-MM-DD": [ ... ], ... },
        "us_executions": { "YYYY-MM-DD": [ ... ], ... },
        "total_transactions": [ ... ],
        "us_daily_transactions": [ ... ],
      }
    """
    accounts_by_id = {str(a['id']): a for a in snapshot.get('accounts', [])}
    assets_by_pid = {}
    for ast in snapshot.get('assets', []):
        assets_by_pid.setdefault(str(ast['portfolio_id']), []).append(ast)

    fx_fallback = float(snapshot.get('exchange_rate') or 1380.0)
    dividend_cache = snapshot.get('dividend_cache') or {}
    existing_notices = snapshot.get('notices') or []

    raw_candidates = []
    seq_counter = 0

    for aid, payload in account_payloads.items():
        acc = accounts_by_id.get(str(aid))
        if not acc:
            continue
        pid = str(acc['portfolio_id'])
        clean_acct = clean_account_digits(acc.get('account_no'))
        acc_type = str(acc.get('account_type') or '')
        p_assets = assets_by_pid.get(pid, [])

        us_daily_rows = payload.get('us_daily_transactions') or []
        # Index settled US trades & FX conversions & dividends from gbstock/dailyTransaction
        settled_us_trades = []
        settled_us_fx = {'EXCHANGE_IN': [], 'EXCHANGE_OUT': []}
        handled_us_dividends = set()

        for urow in us_daily_rows:
            sps_nm = str(urow.get('sps_cd_nm') or urow.get('act_trd_tp_nm') or '').strip()
            trd_day = _iso_date(urow.get('trd_dt') or urow.get('ral_trd_dt'))
            u_ticker = _clean_us_ticker(urow.get('iem_cd') or urow.get('oss_iem_cd'))
            u_qty = float(urow.get('trd_qty') or 0.0)
            u_pr = float(urow.get('trd_uit_pr') or 0.0)
            fc_amt = float(urow.get('fc_trd_amt') or 0.0)
            krw_amt = float(urow.get('krw_trd_amt') or 0.0)
            aly_fx = float(urow.get('aly_xcg_rt') or 0.0)
            ose_fee = float(urow.get('ose_fee') or 0.0)

            if u_ticker and u_qty > 0 and u_pr > 0 and ('매수' in sps_nm or '매도' in sps_nm):
                settled_us_trades.append({
                    'ticker': u_ticker,
                    'kind': 'SELL' if '매도' in sps_nm else 'BUY',
                    'quantity': u_qty,
                    'price': u_pr,
                    'fee_usd': ose_fee if ose_fee > 0 else None,
                    'fx_rate': aly_fx if aly_fx > 0 else None,
                    'used': False,
                })
                continue

            if trd_day and ('외화매수' in sps_nm or '외화매도' in sps_nm) and fc_amt > 0:
                fx_kind = 'EXCHANGE_OUT' if '외화매도' in sps_nm else 'EXCHANGE_IN'
                settled_us_fx[fx_kind].append({
                    'event_date': trd_day,
                    'usd_amount': round(fc_amt, 2),
                    'krw_amount': round(krw_amt) if krw_amt > 0 else 0,
                    'quoted_rate': aly_fx if aly_fx > 0 else 0.0,
                    'used': False,
                })
                continue

            if trd_day and start_date <= trd_day <= end_date and ('배당' in sps_nm or '분배' in sps_nm) and fc_amt > 0:
                usd_net = round(fc_amt, 4)
                fc_tax = round(float(urow.get('fc_tax_sum') or 0.0), 4)
                fee_amt = round(ose_fee, 4)
                gross_usd = round(usd_net + fc_tax + fee_amt, 4)
                krw_tax = int(round(float(urow.get('tax_sum') or 0.0)))
                rate = aly_fx if aly_fx > 0 else fx_fallback
                asset, asset_issue = _match_asset(p_assets, aid, 'US', u_ticker, str(urow.get('iem_nm') or ''))
                ex_date = _propose_dividend_ex_date(dividend_cache, existing_notices, aid, asset, trd_day)
                fp = _sha256_hex('NAMUH_API', 'DIV', clean_acct, trd_day, 'USD', u_ticker, _num_str(usd_net, 4), _num_str(fc_tax, 4))
                warnings = []
                if asset_issue == 'UNMAPPED_ASSET':
                    warnings.append(f'미등록 해외 배당 종목({u_ticker})입니다. 종목을 선택해주세요.')
                if not ex_date:
                    warnings.append('해외 배당 중복 방지를 위해 배당락일을 확인·입력해주세요.')
                handled_us_dividends.add((trd_day, round(usd_net, 2)))
                seq_counter += 1
                raw_candidates.append({
                    'id': fp[:16] + f'_{seq_counter}',
                    'fingerprint': fp,
                    'portfolio_id': pid,
                    'portfolio_name': acc.get('portfolio_name') or pid,
                    'account_id': str(aid),
                    'account_alias': acc['account_alias'],
                    'account_type': acc_type,
                    'masked_account_no': mask_account_no(clean_acct),
                    'event_date': trd_day,
                    'kind': 'DIVIDEND',
                    'actionable': True,
                    'summary_label': sps_nm or '외화배당금입금',
                    'dividend_currency': 'USD',
                    'trade_currency': 'USD',
                    'ticker': u_ticker,
                    'asset_name': asset['name'] if asset else (str(urow.get('iem_nm') or '').strip() or u_ticker),
                    'asset_id': str(asset['id']) if asset else '',
                    'asset_issue': asset_issue,
                    'usd_amount': usd_net,
                    'krw_amount': 0,
                    'gross_amount': gross_usd,
                    'tax_amount': fc_tax,
                    'fee_amount': fee_amt,
                    'krw_tax': krw_tax,
                    'receipt_rate': round(rate, 4),
                    'reference_date': ex_date or '',
                    'dividend_ex_date': ex_date or '',
                    'apply_cash': True,
                    'external': False,
                    'warnings': warnings,
                    '_seq': seq_counter,
                })

        # 1. Domestic Stock/ETF Order Executions (execution date = orr_dt)
        if acc_type != 'CMA':
            for day_iso, rows in sorted((payload.get('kr_executions') or {}).items()):
                if not (start_date <= day_iso <= end_date):
                    continue
                for erow in rows:
                    qty = float(erow.get('tot_cns_qty') or 0.0)
                    if qty <= 0:
                        continue
                    side_nm = str(erow.get('sby_dit_cd_nm') or '').strip()
                    if '매도' in side_nm:
                        kind = 'SELL'
                    elif '매수' in side_nm:
                        kind = 'BUY'
                    else:
                        continue
                    ticker = _clean_kr_ticker(erow.get('iem_cd'))
                    item_nm = str(erow.get('iem_nm') or '').strip()
                    if not ticker or _is_cma_sweep(ticker, side_nm, item_nm):
                        continue
                    price = float(erow.get('cns_avg_uit_pr') or 0.0)
                    cns_amt = float(erow.get('cns_amt') or 0.0)
                    if price <= 0 and cns_amt > 0:
                        price = cns_amt / qty
                    if price <= 0:
                        continue
                    order_no = _clean_order_no(erow.get('itg_orr_no'))
                    asset, asset_issue = _match_asset(p_assets, aid, 'KR', ticker, item_nm)
                    fp = _sha256_hex(
                        'NAMUH_API', 'TRADE', clean_acct, day_iso, kind, 'KR',
                        ticker, order_no or '0', _num_str(qty, 4), _num_str(price, 4),
                    )
                    warnings = []
                    if asset_issue == 'UNMAPPED_ASSET':
                        warnings.append(f'앱에 등록되지 않은 국내 종목({item_nm or ticker})입니다. 6번 설정 탭에서 등록 후 반영해주세요.')
                    elif asset_issue == 'DISALLOWED_ACCOUNT':
                        warnings.append(f'{acc["account_alias"]} 계좌에 허용되지 않은 종목입니다. 6번 설정 탭에서 허용 계좌를 확인해주세요.')
                    seq_counter += 1
                    raw_candidates.append({
                        'id': fp[:16] + f'_{seq_counter}',
                        'fingerprint': fp,
                        'portfolio_id': pid,
                        'portfolio_name': acc.get('portfolio_name') or pid,
                        'account_id': str(aid),
                        'account_alias': acc['account_alias'],
                        'account_type': acc_type,
                        'masked_account_no': mask_account_no(clean_acct),
                        'event_date': day_iso,
                        'kind': kind,
                        'actionable': True,
                        'summary_label': side_nm or ('국내주식 매수' if kind == 'BUY' else '국내주식 매도'),
                        'trade_currency': 'KRW',
                        'market': 'KR',
                        'ticker': ticker,
                        'asset_name': asset['name'] if asset else (item_nm or ticker),
                        'asset_id': str(asset['id']) if asset else '',
                        'asset_issue': asset_issue,
                        'quantity': int(qty) if qty == int(qty) else qty,
                        'price': price,
                        'krw_amount': round(cns_amt if cns_amt > 0 else qty * price),
                        'usd_amount': 0.0,
                        'broker_order_no': order_no,
                        'import_source': 'NAMUH_API',
                        'warnings': warnings,
                        '_seq': seq_counter,
                    })

        # 2. KRX Gold Spot Order Executions (execution date = orr_dt)
        if acc_type == '금현물':
            settled_gold_trades = []
            for trow in (payload.get('total_transactions') or []):
                sps_g = str(trow.get('sps_cd_krl_anm') or '').replace(' ', '')
                if '금현물매수' not in sps_g and '금현물매도' not in sps_g:
                    continue
                g_day = _iso_date(trow.get('trd_dt') or trow.get('ral_trd_dt'))
                g_qty = float(trow.get('trd_qty') or 0.0)
                g_amt = float(trow.get('trd_amt') or 0.0)
                commission_krw = int(round(max(0.0, float(trow.get('trd_orn_fee') or 0.0))))
                vat_krw = int(round(max(0.0, float(trow.get('tax_sum') or 0.0))))
                total_fee_krw = commission_krw + vat_krw
                if g_day and g_qty > 0 and total_fee_krw > 0:
                    settled_gold_trades.append({
                        'event_date': g_day,
                        'kind': 'SELL' if '매도' in sps_g else 'BUY',
                        'qty': g_qty,
                        'amt': g_amt,
                        'commission_krw': commission_krw,
                        'vat_krw': vat_krw,
                        'total_fee_krw': total_fee_krw,
                        'used': False,
                    })

            for day_iso, rows in sorted((payload.get('gold_executions') or {}).items()):
                if not (start_date <= day_iso <= end_date):
                    continue
                for grow in rows:
                    qty = float(grow.get('tot_cns_qty') or 0.0)
                    if qty <= 0:
                        continue
                    side_nm = str(grow.get('sby_dit_cd_nm') or '').strip()
                    if '매도' in side_nm:
                        kind = 'SELL'
                    elif '매수' in side_nm:
                        kind = 'BUY'
                    else:
                        continue
                    ticker = str(grow.get('iem_cd') or 'M04020000').strip().upper()
                    item_nm = str(grow.get('iem_nm') or 'KRX 금현물').strip()
                    price = float(grow.get('cns_avg_uit_pr') or 0.0)
                    cns_amt = float(grow.get('cns_amt') or 0.0)
                    if price <= 0 and cns_amt > 0:
                        price = cns_amt / qty
                    if price <= 0:
                        continue
                    gross_amt = cns_amt if cns_amt > 0 else qty * price
                    matched_gold_fee = next(
                        (
                            s for s in settled_gold_trades
                            if not s['used']
                            and s['event_date'] == day_iso
                            and s['kind'] == kind
                            and math.isclose(s['qty'], qty, abs_tol=1e-6)
                            and abs(s['amt'] - gross_amt) <= 10.0
                        ),
                        None,
                    )
                    fee_amount = None
                    fee_detail = None
                    if matched_gold_fee:
                        matched_gold_fee['used'] = True
                        fee_amount = matched_gold_fee['total_fee_krw']
                        fee_detail = {
                            'commission': matched_gold_fee['commission_krw'],
                            'vat': matched_gold_fee['vat_krw'],
                        }
                    order_no = _clean_order_no(grow.get('itg_orr_no'))
                    asset, asset_issue = _match_asset(p_assets, aid, 'KR', ticker, item_nm)
                    fp = _sha256_hex(
                        'NAMUH_API', 'TRADE', clean_acct, day_iso, kind, 'GOLD',
                        ticker, order_no or '0', _num_str(qty, 4), _num_str(price, 4),
                    )
                    warnings = []
                    if asset_issue == 'UNMAPPED_ASSET':
                        warnings.append('앱에 금현물 종목(M04020000)이 등록되어 있지 않습니다.')
                    elif asset_issue == 'DISALLOWED_ACCOUNT':
                        warnings.append(f'{acc["account_alias"]} 계좌에 금현물 종목이 허용되어 있지 않습니다.')
                    seq_counter += 1
                    raw_candidates.append({
                        'id': fp[:16] + f'_{seq_counter}',
                        'fingerprint': fp,
                        'portfolio_id': pid,
                        'portfolio_name': acc.get('portfolio_name') or pid,
                        'account_id': str(aid),
                        'account_alias': acc['account_alias'],
                        'account_type': acc_type,
                        'masked_account_no': mask_account_no(clean_acct),
                        'event_date': day_iso,
                        'kind': kind,
                        'actionable': True,
                        'summary_label': f'금현물 {"매수" if kind == "BUY" else "매도"}',
                        'trade_currency': 'KRW',
                        'market': 'KR',
                        'unit_label': 'g',
                        'ticker': asset['ticker'] if asset else ticker,
                        'asset_name': asset['name'] if asset else item_nm,
                        'asset_id': str(asset['id']) if asset else '',
                        'asset_issue': asset_issue,
                        'quantity': int(qty) if qty == int(qty) else qty,
                        'price': price,
                        'krw_amount': round(gross_amt),
                        'usd_amount': 0.0,
                        'fee_amount': fee_amount,
                        'fee_detail': fee_detail,
                        'broker_order_no': order_no,
                        'import_source': 'NAMUH_API',
                        'warnings': warnings,
                        '_seq': seq_counter,
                    })

        # 3. US Stock/ETF Order Executions (orr_dt in US Eastern; may be start_date - 1 day)
        if acc_type not in ('CMA', '금현물'):
            for day_iso, rows in sorted((payload.get('us_executions') or {}).items()):
                for uexec in rows:
                    qty = float(uexec.get('cns_qty') or 0.0)
                    if qty <= 0:
                        continue
                    sby_cd = str(uexec.get('sby_dit_cd') or '').strip()
                    sby_nm = str(uexec.get('sby_dit_nm') or '').strip()
                    if sby_cd == '1' or '매도' in sby_nm:
                        kind = 'SELL'
                    elif sby_cd == '2' or '매수' in sby_nm:
                        kind = 'BUY'
                    else:
                        continue
                    ticker = _clean_us_ticker(uexec.get('iem_cd'))
                    item_nm = str(uexec.get('iem_nm') or '').strip()
                    price = float(uexec.get('cns_pr') or 0.0)
                    if not ticker or price <= 0:
                        continue
                    orr_day = _iso_date(uexec.get('orr_dt')) or day_iso
                    order_no = _clean_order_no(uexec.get('orr_no'))
                    asset, asset_issue = _match_asset(p_assets, aid, 'US', ticker, item_nm)

                    matched_settled = next(
                        (
                            s for s in settled_us_trades
                            if not s['used']
                            and s['ticker'] == ticker
                            and s['kind'] == kind
                            and math.isclose(s['quantity'], qty, abs_tol=1e-6)
                            and math.isclose(s['price'], price, abs_tol=1e-4)
                        ),
                        None,
                    )
                    if matched_settled:
                        matched_settled['used'] = True

                    fee_usd = matched_settled['fee_usd'] if matched_settled else None
                    exec_fx = (matched_settled['fx_rate'] if matched_settled and matched_settled['fx_rate'] else None)
                    if kind == 'SELL' and not exec_fx:
                        exec_fx = fx_fallback

                    fp = _sha256_hex(
                        'NAMUH_API', 'TRADE', clean_acct, orr_day, kind, 'US',
                        ticker, order_no or '0', _num_str(qty, 4), _num_str(price, 4),
                    )
                    warnings = []
                    if asset_issue == 'UNMAPPED_ASSET':
                        warnings.append(f'앱에 등록되지 않은 미국 종목({ticker})입니다. 6번 설정 탭에서 등록 후 반영해주세요.')
                    elif asset_issue == 'DISALLOWED_ACCOUNT':
                        warnings.append(f'{acc["account_alias"]} 계좌에 허용되지 않은 종목입니다. 6번 설정 탭에서 허용 계좌를 확인해주세요.')
                    if orr_day < start_date:
                        warnings.append(f'미국 현지 주문일({orr_day}) 체결 내역입니다. 장부 적용일을 확인해주세요.')

                    seq_counter += 1
                    raw_candidates.append({
                        'id': fp[:16] + f'_{seq_counter}',
                        'fingerprint': fp,
                        'portfolio_id': pid,
                        'portfolio_name': acc.get('portfolio_name') or pid,
                        'account_id': str(aid),
                        'account_alias': acc['account_alias'],
                        'account_type': acc_type,
                        'masked_account_no': mask_account_no(clean_acct),
                        'event_date': orr_day,
                        'kind': kind,
                        'actionable': True,
                        'summary_label': f'해외주식 {"매수" if kind == "BUY" else "매도"}',
                        'trade_currency': 'USD',
                        'market': 'US',
                        'ticker': ticker,
                        'asset_name': asset['name'] if asset else (item_nm or ticker),
                        'asset_id': str(asset['id']) if asset else '',
                        'asset_issue': asset_issue,
                        'quantity': int(qty) if qty == int(qty) else qty,
                        'price': round(price, 4),
                        'krw_amount': 0,
                        'usd_amount': round(qty * price, 4),
                        'fee_amount': fee_usd,
                        'exchange_rate': round(exec_fx, 4) if exec_fx else None,
                        'broker_order_no': order_no,
                        'import_source': 'NAMUH_API',
                        'warnings': warnings,
                        '_seq': seq_counter,
                    })

        # 4. Cash, Transfers, FX Conversions, Domestic Dividends & Interest (totalTransaction)
        cash_occurrence_counts = {}
        for trow in (payload.get('total_transactions') or []):
            trd_day = _iso_date(trow.get('trd_dt') or trow.get('ral_trd_dt'))
            if not trd_day or not (start_date <= trd_day <= end_date):
                continue
            sps = str(trow.get('sps_cd_krl_anm') or '').strip()
            cur = str(trow.get('cur_cd') or '').strip().upper() or 'KRW'
            raw_ticker = str(trow.get('iem_cd') or '').strip().upper()
            item_nm = str(trow.get('iem_nm') or '').strip()
            trd_amt = float(trow.get('trd_amt') or 0.0)
            int_amt = float(trow.get('int_amt') or 0.0)
            tax_sum = float(trow.get('tax_sum') or 0.0)
            af_dca = float(trow.get('trd_af_dca') or 0.0)

            if _is_cma_sweep(raw_ticker, sps, item_nm) or _is_stock_settlement_row(sps):
                continue

            # Interest / CMA / deposit fee rows -> informational only
            if '이용료' in sps or '이자' in sps or (int_amt > 0 and trd_amt <= 0):
                amt_val = trd_amt if trd_amt > 0 else int_amt
                if amt_val <= 0:
                    continue
                fp = _sha256_hex('NAMUH_API', 'INFO_INT', clean_acct, trd_day, cur, sps, _num_str(amt_val, 2))
                seq_counter += 1
                raw_candidates.append({
                    'id': fp[:16] + f'_{seq_counter}',
                    'fingerprint': fp,
                    'portfolio_id': pid,
                    'portfolio_name': acc.get('portfolio_name') or pid,
                    'account_id': str(aid),
                    'account_alias': acc['account_alias'],
                    'account_type': acc_type,
                    'masked_account_no': mask_account_no(clean_acct),
                    'event_date': trd_day,
                    'kind': 'INFO_INTEREST',
                    'actionable': False,
                    'summary_label': sps or '예탁금 이용료·이자',
                    'trade_currency': cur,
                    'krw_amount': round(amt_val) if cur == 'KRW' else 0,
                    'usd_amount': round(amt_val, 4) if cur == 'USD' else 0.0,
                    'warnings': ['이자·예탁금이용료는 외부 원금 입금이 아니므로 5번 탭 하단 CMA 이자 또는 예수금 정산 패널에서 반영해주세요.'],
                    '_seq': seq_counter,
                })
                continue

            # Foreign dividend fallback (if not already captured from gbstock/dailyTransaction)
            if cur == 'USD' and ('배당' in sps or '분배' in sps):
                if (trd_day, round(trd_amt, 2)) in handled_us_dividends or trd_amt <= 0:
                    continue
                usd_net = round(trd_amt, 4)
                asset, asset_issue = _match_asset(p_assets, aid, 'US', _clean_us_ticker(raw_ticker), item_nm)
                ex_date = _propose_dividend_ex_date(dividend_cache, existing_notices, aid, asset, trd_day)
                fp = _sha256_hex('NAMUH_API', 'DIV', clean_acct, trd_day, 'USD', raw_ticker or item_nm, _num_str(usd_net, 4), '0.0000')
                warnings = ['세전·세액 상세가 종합거래내역에만 있어 세액 0으로 초기화했습니다. 배당락일과 세액을 확인해주세요.']
                if asset_issue == 'UNMAPPED_ASSET':
                    warnings.insert(0, '배당 종목을 선택해주세요.')
                seq_counter += 1
                raw_candidates.append({
                    'id': fp[:16] + f'_{seq_counter}',
                    'fingerprint': fp,
                    'portfolio_id': pid,
                    'portfolio_name': acc.get('portfolio_name') or pid,
                    'account_id': str(aid),
                    'account_alias': acc['account_alias'],
                    'account_type': acc_type,
                    'masked_account_no': mask_account_no(clean_acct),
                    'event_date': trd_day,
                    'kind': 'DIVIDEND',
                    'actionable': True,
                    'summary_label': sps,
                    'dividend_currency': 'USD',
                    'trade_currency': 'USD',
                    'ticker': asset['ticker'] if asset else raw_ticker,
                    'asset_name': asset['name'] if asset else (item_nm or raw_ticker),
                    'asset_id': str(asset['id']) if asset else '',
                    'asset_issue': asset_issue,
                    'usd_amount': usd_net,
                    'krw_amount': 0,
                    'gross_amount': usd_net,
                    'tax_amount': 0.0,
                    'fee_amount': 0.0,
                    'krw_tax': 0,
                    'receipt_rate': round(fx_fallback, 4),
                    'reference_date': ex_date or '',
                    'dividend_ex_date': ex_date or '',
                    'apply_cash': True,
                    'external': False,
                    'warnings': warnings,
                    '_seq': seq_counter,
                })
                continue

            # Domestic KRW dividend / ETF distribution
            if cur == 'KRW' and ('배당' in sps or '분배' in sps):
                krw_net = int(round(trd_amt))
                if krw_net <= 0:
                    continue
                kr_ticker = _clean_kr_ticker(raw_ticker[-7:-1] if len(raw_ticker) == 12 and raw_ticker.startswith('KR') else raw_ticker)
                asset, asset_issue = _match_asset(p_assets, aid, 'KR', kr_ticker, item_nm)
                ex_date = _propose_dividend_ex_date(dividend_cache, existing_notices, aid, asset, trd_day)
                ref_date = _iso_date(trow.get('ral_trd_dt')) or ex_date or trd_day
                if ref_date > trd_day:
                    ref_date = trd_day
                krw_tax = int(round(max(0.0, tax_sum)))
                gross_krw = krw_net + krw_tax
                fp = _sha256_hex('NAMUH_API', 'DIV', clean_acct, trd_day, 'KRW', asset['ticker'] if asset else raw_ticker, str(krw_net), str(krw_tax))
                warnings = []
                if asset_issue == 'UNMAPPED_ASSET':
                    warnings.append('국내 배당 종목을 선택해주세요.')
                seq_counter += 1
                raw_candidates.append({
                    'id': fp[:16] + f'_{seq_counter}',
                    'fingerprint': fp,
                    'portfolio_id': pid,
                    'portfolio_name': acc.get('portfolio_name') or pid,
                    'account_id': str(aid),
                    'account_alias': acc['account_alias'],
                    'account_type': acc_type,
                    'masked_account_no': mask_account_no(clean_acct),
                    'event_date': trd_day,
                    'kind': 'DIVIDEND',
                    'actionable': True,
                    'summary_label': sps,
                    'dividend_currency': 'KRW',
                    'trade_currency': 'KRW',
                    'ticker': asset['ticker'] if asset else kr_ticker,
                    'asset_name': asset['name'] if asset else (item_nm or kr_ticker),
                    'asset_id': str(asset['id']) if asset else '',
                    'asset_issue': asset_issue,
                    'krw_amount': krw_net,
                    'usd_amount': 0.0,
                    'gross_amount': gross_krw,
                    'tax_amount': krw_tax,
                    'reference_date': ref_date,
                    'dividend_ex_date': ex_date or '',
                    'apply_cash': True,
                    'external': False,
                    'warnings': warnings,
                    '_seq': seq_counter,
                })
                continue

            # FX Conversions: 외화매수 (EXCHANGE_IN) & 외화매도 (EXCHANGE_OUT)
            if '외화매수' in sps or '외화매도' in sps:
                fx_kind = 'EXCHANGE_OUT' if '외화매도' in sps else 'EXCHANGE_IN'
                krw_val = int(round(abs(trd_amt)))
                if krw_val <= 0:
                    continue
                usd_val = round(float(trow.get('trd_qty') or 0.0), 2)
                quoted_rt = float(trow.get('trd_uit_pr') or 0.0)
                matched_fx = next(
                    (
                        item for item in settled_us_fx[fx_kind]
                        if not item['used']
                        and item['event_date'] == trd_day
                        and (item['krw_amount'] == 0 or abs(item['krw_amount'] - krw_val) <= 5)
                    ),
                    None,
                )
                if matched_fx:
                    matched_fx['used'] = True
                    if usd_val <= 0:
                        usd_val = matched_fx['usd_amount']
                    if quoted_rt <= 0 and matched_fx['quoted_rate'] > 0:
                        quoted_rt = matched_fx['quoted_rate']
                if quoted_rt <= 0 and usd_val > 0:
                    quoted_rt = round(krw_val / usd_val, 2)

                occ_key = ('FX', trd_day, fx_kind, krw_val)
                occ_idx = cash_occurrence_counts.get(occ_key, 0) + 1
                cash_occurrence_counts[occ_key] = occ_idx
                fp = _sha256_hex('NAMUH_API', 'FX', clean_acct, trd_day, fx_kind, str(krw_val), str(occ_idx))
                warnings = []
                if usd_val <= 0:
                    warnings.append('종합거래내역에 외화(USD) 환전 금액이 표기되지 않아 USD 금액 입력 후 승인해주세요.')
                seq_counter += 1
                raw_candidates.append({
                    'id': fp[:16] + f'_{seq_counter}',
                    'fingerprint': fp,
                    'portfolio_id': pid,
                    'portfolio_name': acc.get('portfolio_name') or pid,
                    'account_id': str(aid),
                    'account_alias': acc['account_alias'],
                    'account_type': acc_type,
                    'masked_account_no': mask_account_no(clean_acct),
                    'event_date': trd_day,
                    'kind': fx_kind,
                    'actionable': True,
                    'summary_label': sps,
                    'trade_currency': 'USD',
                    'krw_amount': krw_val,
                    'usd_amount': usd_val,
                    'quoted_rate': round(quoted_rt, 2) if quoted_rt > 0 else round(fx_fallback, 2),
                    'needs_usd_input': usd_val <= 0,
                    'warnings': warnings,
                    '_seq': seq_counter,
                })
                continue

            # Foreign currency account-to-account transfer (USD)
            if cur == 'USD' and ('외화대체' in sps or '외화이체' in sps or '입금' in sps or '출금' in sps):
                if trd_amt <= 0:
                    continue
                fp = _sha256_hex('NAMUH_API', 'INFO_USD_XFER', clean_acct, trd_day, sps, _num_str(trd_amt, 2))
                seq_counter += 1
                raw_candidates.append({
                    'id': fp[:16] + f'_{seq_counter}',
                    'fingerprint': fp,
                    'portfolio_id': pid,
                    'portfolio_name': acc.get('portfolio_name') or pid,
                    'account_id': str(aid),
                    'account_alias': acc['account_alias'],
                    'account_type': acc_type,
                    'masked_account_no': mask_account_no(clean_acct),
                    'event_date': trd_day,
                    'kind': 'INFO_USD_TRANSFER',
                    'actionable': False,
                    'summary_label': sps,
                    'trade_currency': 'USD',
                    'krw_amount': 0,
                    'usd_amount': round(trd_amt, 2),
                    'warnings': ['외화(USD) 입출금·대체는 달러 취득원가 보호를 위해 5번 탭 > 달러 관리에서 기준환율과 함께 기록해주세요.'],
                    '_seq': seq_counter,
                })
                continue

            # KRW Deposits, Withdrawals & Internal Transfers
            if cur == 'KRW' and any(kw in sps for kw in ('입금', '출금')):
                krw_val = int(round(abs(trd_amt)))
                if krw_val <= 0:
                    continue
                kind = 'WITHDRAW' if '출금' in sps else 'DEPOSIT'
                is_transfer_hint = '대체' in sps
                occ_key = ('CASH', trd_day, kind, sps, krw_val)
                occ_idx = cash_occurrence_counts.get(occ_key, 0) + 1
                cash_occurrence_counts[occ_key] = occ_idx
                dca_tag = str(int(round(af_dca))) if af_dca > 0 else f'occ{occ_idx}'
                fp = _sha256_hex('NAMUH_API', 'CASH', clean_acct, trd_day, kind, sps, str(krw_val), dca_tag)
                warnings = []
                if is_transfer_hint:
                    warnings.append('NH 계좌 간 대체 내역입니다. 앱 내 다른 계좌(ISA·연금·위탁 등)와의 이체라면 상대 계좌를 선택해주세요.')
                seq_counter += 1
                raw_candidates.append({
                    'id': fp[:16] + f'_{seq_counter}',
                    'fingerprint': fp,
                    'portfolio_id': pid,
                    'portfolio_name': acc.get('portfolio_name') or pid,
                    'account_id': str(aid),
                    'account_alias': acc['account_alias'],
                    'account_type': acc_type,
                    'masked_account_no': mask_account_no(clean_acct),
                    'event_date': trd_day,
                    'kind': kind,
                    'actionable': True,
                    'summary_label': sps,
                    'trade_currency': 'KRW',
                    'krw_amount': krw_val,
                    'usd_amount': 0.0,
                    'reported_available_krw': round(af_dca) if kind == 'WITHDRAW' and af_dca > 0 else None,
                    'external': not is_transfer_hint,
                    'cross_portfolio': False,
                    'source_account_id': '',
                    'destination_account_id': '',
                    'transfer_hint': is_transfer_hint,
                    'paired': False,
                    'apply_cash': True,
                    'warnings': warnings,
                    '_seq': seq_counter,
                })

    deduped_raw = _dedupe_raw_candidates(raw_candidates)
    paired_candidates = _pair_internal_transfers(deduped_raw, portfolio_id=portfolio_id)
    deduped_candidates = [_classify_dedup_status(c, snapshot) for c in paired_candidates]

    if portfolio_id and portfolio_id != 'all':
        scoped_pid = str(portfolio_id)
        deduped_candidates = [
            c for c in deduped_candidates
            if str(c['portfolio_id']) == scoped_pid
            or str(c.get('peer_portfolio_id') or '') == scoped_pid
        ]
        # Ensure primary account belongs to scoped_pid when a cross-portfolio transfer was anchored on peer
        deduped_candidates = [_reanchor_transfer_for_portfolio(c, scoped_pid, accounts_by_id) for c in deduped_candidates]

    ordered = sorted(deduped_candidates, key=_candidate_sort_key)

    counts = {
        'unrecorded': sum(1 for c in ordered if c['status'] == 'UNRECORDED' and c['actionable']),
        'possible_duplicate': sum(1 for c in ordered if c['status'] == 'POSSIBLE_DUPLICATE'),
        'already_recorded': sum(1 for c in ordered if c['status'] == 'ALREADY_RECORDED'),
        'dismissed': sum(1 for c in ordered if c['status'] == 'DISMISSED'),
        'informational': sum(1 for c in ordered if not c['actionable'] and c['status'] != 'DISMISSED'),
    }
    return {
        'candidates': ordered,
        'counts': counts,
    }


def _dedupe_raw_candidates(candidates: list) -> list:
    """Collapse duplicate broker records returned across overlapping date queries within one scan."""
    deduped = []
    seen_fingerprints = set()
    trade_index_by_key = {}

    for cand in candidates:
        fp = cand['fingerprint']
        order_no = str(cand.get('broker_order_no') or '').strip()
        if cand.get('kind') in ('BUY', 'SELL') and order_no:
            trade_key = (
                str(cand['account_id']),
                str(cand.get('market') or ''),
                str(cand['event_date']),
                str(cand['kind']),
                order_no,
            )
            if trade_key in trade_index_by_key:
                existing_idx = trade_index_by_key[trade_key]
                existing = deduped[existing_idx]
                if existing.get('fee_amount') is None and cand.get('fee_amount') is not None:
                    deduped[existing_idx] = cand
                    seen_fingerprints.add(fp)
                continue
            deduped.append(cand)
            seen_fingerprints.add(fp)
            trade_index_by_key[trade_key] = len(deduped) - 1
            continue

        if fp in seen_fingerprints:
            continue
        deduped.append(cand)
        seen_fingerprints.add(fp)

    return deduped


def _pair_internal_transfers(candidates: list, portfolio_id: str | None = None) -> list:
    """Merge matching (event_date, krw_amount) WITHDRAW + DEPOSIT across distinct app accounts into 1 transfer."""
    withdraw_indices = [
        idx for idx, c in enumerate(candidates)
        if c['kind'] == 'WITHDRAW' and c['actionable']
    ]
    deposit_indices = [
        idx for idx, c in enumerate(candidates)
        if c['kind'] == 'DEPOSIT' and c['actionable']
    ]

    used_deposits = set()
    merged_withdraws = {}

    # Pass 1: pair explicit '대체출금' + '대체입금'; Pass 2: pair if at least one side has transfer_hint
    for require_both_hints in (True, False):
        for w_idx in withdraw_indices:
            if w_idx in merged_withdraws:
                continue
            w = candidates[w_idx]
            match_d_idx = None
            for d_idx in deposit_indices:
                if d_idx in used_deposits:
                    continue
                d = candidates[d_idx]
                if d['account_id'] == w['account_id']:
                    continue
                if d['event_date'] != w['event_date'] or d['krw_amount'] != w['krw_amount']:
                    continue
                if require_both_hints and not (w.get('transfer_hint') and d.get('transfer_hint')):
                    continue
                if not require_both_hints and not (w.get('transfer_hint') or d.get('transfer_hint')):
                    continue
                match_d_idx = d_idx
                break
            if match_d_idx is not None:
                used_deposits.add(match_d_idx)
                merged_withdraws[w_idx] = match_d_idx

    result = []
    for idx, cand in enumerate(candidates):
        if idx in used_deposits:
            continue
        if idx in merged_withdraws:
            dep = candidates[merged_withdraws[idx]]
            cross = str(cand['portfolio_id']) != str(dep['portfolio_id'])
            merged = {
                **cand,
                'external': False,
                'cross_portfolio': cross,
                'destination_account_id': str(dep['account_id']),
                'destination_account_alias': dep['account_alias'],
                'peer_portfolio_id': str(dep['portfolio_id']),
                'peer_portfolio_name': dep['portfolio_name'],
                'paired': True,
                'paired_fingerprint': dep['fingerprint'],
                'summary_label': f'계좌 이체 ({cand["account_alias"]} → {dep["account_alias"]})',
                'warnings': [w for w in cand.get('warnings', []) if '상대 계좌를 선택해주세요' not in w],
            }
            result.append(merged)
        else:
            result.append(cand)
    return result


def _reanchor_transfer_for_portfolio(cand: dict, scoped_pid: str, accounts_by_id: dict) -> dict:
    if str(cand['portfolio_id']) == scoped_pid or not cand.get('paired'):
        return cand
    peer_aid = cand.get('destination_account_id') or cand.get('source_account_id')
    peer_acc = accounts_by_id.get(str(peer_aid))
    if not peer_acc or str(peer_acc['portfolio_id']) != scoped_pid:
        return cand
    # Flip WITHDRAW(source -> dest) to DEPOSIT(dest <- source) so commitNhNotices(scoped_pid) owns primary account!
    if cand['kind'] == 'WITHDRAW':
        return {
            **cand,
            'kind': 'DEPOSIT',
            'portfolio_id': scoped_pid,
            'portfolio_name': peer_acc.get('portfolio_name') or scoped_pid,
            'account_id': str(peer_acc['id']),
            'account_alias': peer_acc['account_alias'],
            'account_type': peer_acc['account_type'],
            'source_account_id': str(cand['account_id']),
            'destination_account_id': '',
            'fingerprint': cand.get('paired_fingerprint') or cand['fingerprint'],
            'paired_fingerprint': cand['fingerprint'],
        }
    return cand


def _classify_dedup_status(cand: dict, snapshot: dict) -> dict:
    aid = str(cand['account_id'])
    pid = str(cand['portfolio_id'])
    day = str(cand['event_date'])
    fp = cand['fingerprint']
    paired_fp = cand.get('paired_fingerprint')

    dismissals = snapshot.get('dismissals') or []
    if any(
        str(d['account_id']) == aid and d['fingerprint'] == fp
        or (paired_fp and d['fingerprint'] == paired_fp)
        for d in dismissals
    ):
        return {**cand, 'status': 'DISMISSED', 'status_reason': '사용자가 무시 처리한 항목', 'default_selected': False}

    notices = snapshot.get('notices') or []
    if any(
        (str(n['account_id']) == aid and n.get('fingerprint') == fp)
        or (paired_fp and n.get('fingerprint') == paired_fp)
        for n in notices
    ):
        return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '이미 알림·탐색으로 장부에 반영됨', 'default_selected': False}

    kind = cand['kind']
    if kind in ('BUY', 'SELL'):
        trades = snapshot.get('trades') or []
        order_no = cand.get('broker_order_no') or ''
        asset_id = cand.get('asset_id') or ''
        qty = float(cand.get('quantity') or 0.0)
        price = float(cand.get('price') or 0.0)

        for t in trades:
            if str(t.get('account_id')) != aid or str(t.get('trade_date')) != day or str(t.get('trade_type')) != kind:
                continue
            t_order = _clean_order_no(t.get('broker_order_no'))
            if order_no and t_order and order_no == t_order:
                return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': f'동일 주문번호({order_no}) 장부 반영 완료', 'default_selected': False}
            if asset_id and str(t.get('asset_id')) == asset_id and math.isclose(float(t.get('quantity') or 0), qty, abs_tol=1e-6):
                if math.isclose(float(t.get('price') or 0), price, rel_tol=1e-5, abs_tol=1e-4) and t.get('import_source'):
                    return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '동일 체결 내역이 이미 장부에 존재', 'default_selected': False}
                return {
                    **cand,
                    'status': 'POSSIBLE_DUPLICATE',
                    'status_reason': '같은 날 동일 종목·수량의 수동 매매 기록이 있습니다. 중복 여부를 확인해주세요.',
                    'default_selected': False,
                }

    elif kind in ('EXCHANGE_IN', 'EXCHANGE_OUT'):
        krw_val = float(cand.get('krw_amount') or 0.0)
        for ev in (snapshot.get('usd_events') or []):
            if str(ev.get('account_id')) == aid and str(ev.get('event_date')) == day and ev.get('kind') == kind:
                if abs(float(ev.get('krw_amount') or 0.0) - krw_val) <= 2.0:
                    return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '동일 환전 내역이 달러 원가 장부에 반영됨', 'default_selected': False}

    elif kind == 'DIVIDEND':
        asset_id = cand.get('asset_id') or ''
        ex_date = cand.get('dividend_ex_date') or ''
        ref_date = cand.get('reference_date') or ''
        for n in notices:
            if n.get('kind') != 'DIVIDEND' or str(n.get('account_id')) != aid:
                continue
            np = n.get('payload') or {}
            if asset_id and str(np.get('asset_id') or '') == asset_id:
                if (ex_date and str(np.get('dividend_ex_date') or '') == ex_date) or (
                    cand.get('dividend_currency') == 'KRW' and ref_date and str(np.get('reference_date') or '') == ref_date
                ):
                    return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '동일 종목·기준일 배당이 이미 반영됨', 'default_selected': False}
                if str(n.get('event_date')) == day:
                    n_amt = float(np.get('usd_amount') if cand.get('dividend_currency') == 'USD' else np.get('krw_amount') or 0)
                    c_amt = float(cand.get('usd_amount') if cand.get('dividend_currency') == 'USD' else cand.get('krw_amount') or 0)
                    if math.isclose(n_amt, c_amt, abs_tol=0.01):
                        return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '동일 입금일·금액 배당이 이미 반영됨', 'default_selected': False}

    elif kind in ('DEPOSIT', 'WITHDRAW'):
        krw_val = float(cand.get('krw_amount') or 0.0)
        peer_aid = str(cand.get('destination_account_id') or cand.get('source_account_id') or '')
        for n in notices:
            if str(n.get('event_date')) != day or n.get('kind') not in ('DEPOSIT', 'WITHDRAW'):
                continue
            np = n.get('payload') or {}
            n_krw = float(np.get('krw_amount') or 0.0)
            if not math.isclose(n_krw, krw_val, abs_tol=1.0):
                continue
            if str(n.get('account_id')) == aid and n.get('kind') == kind:
                return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '동일 입출금·이체가 이미 장부에 반영됨', 'default_selected': False}
            if peer_aid and str(n.get('account_id')) == peer_aid and str(np.get('peer_account_id') or np.get('source_account_id') or np.get('destination_account_id') or '') == aid:
                return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '상대 계좌 기준으로 이미 이체 반영됨', 'default_selected': False}

        signed_krw = krw_val if kind == 'DEPOSIT' else -krw_val
        matching_flows = [
            f for f in (snapshot.get('flows') or [])
            if str(f.get('account_id')) == aid
            and str(f.get('event_date')) == day
            and str(f.get('currency') or 'KRW') == 'KRW'
            and math.isclose(float(f.get('amount_krw') or 0.0), signed_krw, abs_tol=1.0)
        ]
        if matching_flows:
            if any(f.get('cash_handled') for f in matching_flows):
                return {**cand, 'status': 'ALREADY_RECORDED', 'status_reason': '성과 입출금 및 예수금 반영 완료', 'default_selected': False}
            return {
                **cand,
                'matching_flows': [{'id': str(f['id']), 'amount_krw': f['amount_krw'], 'notes': f.get('notes') or ''} for f in matching_flows],
                'existing_flow_id': str(matching_flows[0]['id']) if len(matching_flows) == 1 and cand.get('external') else '',
                'status': 'POSSIBLE_DUPLICATE',
                'status_reason': f'동일 금액의 성과 입출금 기록({len(matching_flows)}건)이 이미 존재합니다. 기존 기록 연결 또는 중복 여부를 확인해주세요.',
                'default_selected': False,
            }

    if not cand.get('actionable'):
        return {**cand, 'status': 'INFORMATIONAL', 'status_reason': '참고용 안내 항목', 'default_selected': False}

    # Unrecorded actionable candidate: check whether inline user input is required before commit
    blocking_input = bool(
        cand.get('asset_issue')
        or cand.get('needs_usd_input')
        or (kind in ('DEPOSIT', 'WITHDRAW') and not cand.get('external') and not (cand.get('destination_account_id') or cand.get('source_account_id')))
        or (kind == 'DIVIDEND' and cand.get('dividend_currency') == 'USD' and not cand.get('dividend_ex_date'))
    )
    track = (snapshot.get('trackings') or {}).get(pid)
    before_baseline = bool(track and day < str(track.get('baseline_date') or ''))
    extra_warnings = list(cand.get('warnings') or [])
    apply_cash = bool(cand.get('apply_cash', True))
    if before_baseline and kind in ('DEPOSIT', 'WITHDRAW'):
        apply_cash = False
        extra_warnings.append(f'성과 기준일({track["baseline_date"]}) 이전 입출금이므로 예수금 변동 없이 이력만 저장합니다.')

    return {
        **cand,
        'apply_cash': apply_cash,
        'warnings': extra_warnings,
        'requires_input': blocking_input,
        'status': 'UNRECORDED',
        'status_reason': '입력 확인 필요' if blocking_input else '미반영 신규 거래',
        'default_selected': not blocking_input,
    }


def _candidate_sort_key(cand: dict):
    kind = cand['kind']
    if not cand.get('actionable'):
        priority = 90
    elif kind == 'DEPOSIT':
        priority = 10
    elif kind == 'WITHDRAW' and not cand.get('external', True):
        # Internal/cross-portfolio transfer out funds destination account before buys!
        priority = 15
    elif kind == 'DIVIDEND':
        priority = 20
    elif kind == 'EXCHANGE_OUT':
        priority = 25
    elif kind == 'EXCHANGE_IN':
        priority = 30
    elif kind == 'SELL':
        priority = 40
    elif kind == 'BUY':
        priority = 50
    elif kind == 'WITHDRAW':
        priority = 60
    else:
        priority = 80

    order_raw = cand.get('broker_order_no') or ''
    order_num = int(order_raw) if order_raw.isdigit() else 999999999999
    return (cand['event_date'], priority, order_num, cand.get('_seq', 0))
