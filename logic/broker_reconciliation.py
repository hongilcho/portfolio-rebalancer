"""Pure classification and scheduling rules for read-only NH broker balance checks."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

KST = timezone(timedelta(hours=9))

# Scheduled daily check slots in KST: 07:30 (post-US close/settlement) & 16:00 (post-KRX close).
CHECK_SLOTS = (
    ('07:30', 7, 30),
    ('16:00', 16, 0),
)
SLOT_WINDOW_MINUTES = 60

# Exact match tolerances (floating-point / sub-unit noise ignored; 1 KRW and $0.01 detected).
EXACT_TOLERANCE_KRW = Decimal('0.5')
EXACT_TOLERANCE_USD = Decimal('0.005')
QTY_TOLERANCE = Decimal('0.000001')

# User-configured micro fee / rounding thresholds.
MICRO_THRESHOLD_KRW = Decimal('1000')
MICRO_THRESHOLD_USD = Decimal('1.0')

UNSUPPORTED_ACCOUNT_TYPES = frozenset({
    'ISA', 'IRP', '연금저축계좌', '연금', 'PENSION', '정기예금',
})


def _dec(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        d = Decimal(str(value))
        return d if d.is_finite() else default
    except (InvalidOperation, ValueError, TypeError):
        return default


def _to_float(value):
    d = _dec(value)
    return float(d) if d is not None else None


def moment_kst(now=None):
    dt = now or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST)


def due_slot(now=None, completed_slots=None):
    """Return the due KST slot ('07:30' or '16:00') within its 60-minute window."""
    done = set(completed_slots or ())
    kst = moment_kst(now)
    for slot_name, hour, minute in CHECK_SLOTS:
        if slot_name in done:
            continue
        start = kst.replace(hour=hour, minute=minute, second=0, microsecond=0)
        end = start + timedelta(minutes=SLOT_WINDOW_MINUTES)
        if start <= kst < end:
            return slot_name
    return None


def next_check_at(now=None):
    """Return the ISO-8601 KST timestamp of the next scheduled check slot."""
    kst = moment_kst(now)
    candidates = []
    for day_offset in (0, 1):
        base = (kst + timedelta(days=day_offset)).replace(second=0, microsecond=0)
        for _, hour, minute in CHECK_SLOTS:
            dt = base.replace(hour=hour, minute=minute)
            if dt > kst:
                candidates.append(dt)
    return min(candidates).isoformat()


def is_supported_account(account):
    """Return True if the account can be queried through NH Namuh API."""
    if not account:
        return False
    kind = str(account.get('account_type') or '').strip()
    if kind in UNSUPPORTED_ACCOUNT_TYPES:
        return False
    digits = re.sub(r'\D', '', str(account.get('account_no') or ''))
    return len(digits) >= 8


def compare_holdings(broker_holdings, book_holdings, assets_by_ticker, account_id):
    """Compare broker-reported holdings against app holdings.

    Never infers zero for tickers omitted by the broker response (pagination or single-market failure).
    """
    if not isinstance(broker_holdings, list):
        return []
    book_by_asset = {
        str(h['asset_id']): _dec(h.get('quantity'), Decimal('0'))
        for h in (book_holdings or [])
        if str(h.get('account_id')) == str(account_id)
    }
    mismatches = []
    for item in broker_holdings:
        ticker = str(item.get('ticker') or '').strip().upper()
        if not ticker:
            continue
        broker_qty = _dec(item.get('quantity'), Decimal('0'))
        asset = assets_by_ticker.get(ticker)
        asset_id = str(asset['id']) if asset else None
        book_qty = book_by_asset.get(asset_id, Decimal('0')) if asset_id else Decimal('0')
        delta_qty = broker_qty - book_qty
        if abs(delta_qty) >= QTY_TOLERANCE:
            mismatches.append({
                'asset_id': asset_id,
                'ticker': ticker,
                'name': asset['name'] if asset else str(item.get('name') or ticker),
                'book_quantity': float(book_qty),
                'broker_quantity': float(broker_qty),
                'delta_quantity': float(delta_qty),
            })
    return mismatches


def classify_balance_check(account, broker_data, book_holdings, assets_by_ticker):
    """Classify KRW/USD cash and holding differences between app bookkeeping and NH broker data."""
    account_id = str(account['id'])
    kind = str(account.get('account_type') or '').strip()
    book_krw = _dec(account.get('deposit_krw'), Decimal('0'))
    book_usd = _dec(account.get('deposit_usd'), Decimal('0'))

    broker_krw = _dec(broker_data.get('deposit_krw')) if broker_data else None
    broker_usd = _dec(broker_data.get('deposit_usd')) if broker_data else None

    delta_krw = (broker_krw - book_krw) if broker_krw is not None else None
    delta_usd = (broker_usd - book_usd) if broker_usd is not None else None

    holding_mismatches = compare_holdings(
        broker_data.get('holdings') if broker_data else None,
        book_holdings,
        assets_by_ticker,
        account_id,
    )

    krw_diff = delta_krw is not None and abs(delta_krw) >= EXACT_TOLERANCE_KRW
    usd_diff = delta_usd is not None and abs(delta_usd) >= EXACT_TOLERANCE_USD
    krw_large = delta_krw is not None and abs(delta_krw) > MICRO_THRESHOLD_KRW
    usd_large = delta_usd is not None and abs(delta_usd) > MICRO_THRESHOLD_USD

    settlement_suggestions = []
    if holding_mismatches:
        status = 'MATERIAL_MISMATCH'
        recommended_action = 'REVIEW_LEDGER'
        reason_text = f'보유 수량 불일치 {len(holding_mismatches)}건 — 누락된 매매 기록을 먼저 확인해주세요.'
    elif not krw_diff and not usd_diff:
        status = 'MATCHED'
        recommended_action = 'NONE'
        reason_text = '예수금과 조회된 보유 수량이 앱 장부와 일치합니다.'
    elif kind == 'CMA':
        recommended_action = 'REVIEW_CMA'
        if krw_large:
            status = 'MATERIAL_MISMATCH'
            reason_text = 'CMA 잔고 차이가 1,000원을 초과합니다. 이체·입출금 누락 또는 CMA 잔고·이자 확인을 점검해주세요.'
        elif delta_krw is not None and delta_krw > 0:
            status = 'UNRECORDED_CREDIT'
            reason_text = 'CMA 실제 잔고가 앱보다 많습니다. 미반영 CMA 이자 또는 입금을 확인해주세요.'
        else:
            status = 'MICRO_FEE_DRIFT'
            reason_text = 'CMA 소액 잔고 차이가 감지되었습니다. CMA 잔고·이자 확인 화면에서 점검해주세요.'
    elif krw_large or usd_large:
        status = 'MATERIAL_MISMATCH'
        recommended_action = 'REVIEW_LEDGER'
        reason_text = '소액 기준(1,000원 / $1.00)을 초과하는 잔고 차이입니다. 누락된 매매·환전·입출금을 먼저 확인해주세요.'
    else:
        any_credit = (krw_diff and delta_krw > 0) or (usd_diff and delta_usd > 0)
        if any_credit:
            status = 'UNRECORDED_CREDIT'
            recommended_action = 'SETTLE_BALANCE'
            reason_text = '실제 예수금이 앱보다 소액 많습니다. 배당·환급금 누락 여부 확인 후 잔고 정산을 진행할 수 있습니다.'
        else:
            status = 'MICRO_FEE_DRIFT'
            recommended_action = 'SETTLE_COST'
            reason_text = '소액 수수료·절사 반올림 차이로 추정됩니다. 결제 대기(D+2/T+1) 확인 후 정산할 수 있습니다.'

        if krw_diff:
            is_fee = delta_krw < 0
            settlement_suggestions.append({
                'currency': 'KRW',
                'target_balance': float(broker_krw),
                'book_balance': float(book_krw),
                'delta': float(delta_krw),
                'classification': 'COST_SETTLEMENT' if is_fee else 'BALANCE_SETTLEMENT',
                'default_reason': '나무 잔고 대조 소액 수수료·반올림 정산' if is_fee else '나무 잔고 대조 소액 잔고 차이 정산',
            })
        if usd_diff:
            is_fee = delta_usd < 0
            settlement_suggestions.append({
                'currency': 'USD',
                'target_balance': float(broker_usd),
                'book_balance': float(book_usd),
                'delta': float(delta_usd),
                'classification': 'COST_SETTLEMENT' if is_fee else 'BALANCE_SETTLEMENT',
                'default_reason': '나무 잔고 대조 외화 소액 수수료·반올림 정산' if is_fee else '나무 잔고 대조 외화 소액 잔고 차이 정산',
            })

    return {
        'status': status,
        'book_krw': float(book_krw),
        'broker_krw': _to_float(broker_krw),
        'delta_krw': _to_float(delta_krw),
        'book_usd': float(book_usd),
        'broker_usd': _to_float(broker_usd),
        'delta_usd': _to_float(delta_usd),
        'holding_mismatches': holding_mismatches,
        'summary': {
            'account_alias': account.get('account_alias', ''),
            'account_type': kind,
            'recommended_action': recommended_action,
            'reason_text': reason_text,
            'thresholds': {
                'krw': float(MICRO_THRESHOLD_KRW),
                'usd': float(MICRO_THRESHOLD_USD),
            },
            'settlement_suggestions': settlement_suggestions,
        },
    }


def evaluate_live_status(check_row, current_account, current_holdings):
    """Overlay current live app cash & holdings onto a stored check snapshot.

    If the user has already settled or entered missing trades so live bookkeeping now matches
    the observed broker snapshot, mark resolved=True and active=False immediately.
    """
    status = check_row.get('status', 'MATCHED')
    dismissed = bool(check_row.get('dismissed_at'))
    if status == 'MATCHED':
        return {'resolved': False, 'dismissed': dismissed, 'active': False}
    if status == 'ERROR':
        return {'resolved': False, 'dismissed': dismissed, 'active': not dismissed}
    if not current_account:
        return {'resolved': False, 'dismissed': dismissed, 'active': False}

    live_krw = _dec(current_account.get('deposit_krw'), Decimal('0'))
    live_usd = _dec(current_account.get('deposit_usd'), Decimal('0'))
    broker_krw = _dec(check_row.get('broker_krw'))
    broker_usd = _dec(check_row.get('broker_usd'))

    krw_still_diff = broker_krw is not None and abs(broker_krw - live_krw) >= EXACT_TOLERANCE_KRW
    usd_still_diff = broker_usd is not None and abs(broker_usd - live_usd) >= EXACT_TOLERANCE_USD

    account_id = str(current_account['id'])
    live_qty_by_asset = {
        str(h['asset_id']): _dec(h.get('quantity'), Decimal('0'))
        for h in (current_holdings or [])
        if str(h.get('account_id')) == account_id
    }
    holdings_still_diff = False
    for mismatch in (check_row.get('holding_mismatches') or []):
        aid = mismatch.get('asset_id')
        broker_qty = _dec(mismatch.get('broker_quantity'), Decimal('0'))
        live_qty = live_qty_by_asset.get(str(aid), Decimal('0')) if aid else Decimal('0')
        if abs(broker_qty - live_qty) >= QTY_TOLERANCE:
            holdings_still_diff = True
            break

    resolved = not krw_still_diff and not usd_still_diff and not holdings_still_diff
    return {
        'resolved': resolved,
        'dismissed': dismissed,
        'active': (not resolved) and (not dismissed),
        'live_krw': float(live_krw),
        'live_usd': float(live_usd),
        'live_delta_krw': float(broker_krw - live_krw) if broker_krw is not None else None,
        'live_delta_usd': float(broker_usd - live_usd) if broker_usd is not None else None,
    }
