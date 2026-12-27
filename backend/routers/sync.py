"""Broker balances & activity discovery are read-only comparisons, never overwrite app bookkeeping."""
from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from backend.broker_balance_check import BrokerBalanceWatcher, run_manual_check, context as broker_context
from data.data_manager import get_all_accounts, get_all_assets, get_all_holdings
from data.nh_api import nh_api_client
from data.repositories import broker_checks as broker_checks_repo
from data.repositories import broker_activity_sync as broker_activity_repo
from logic.broker_activity_sync import (
    classify_accounts_for_discovery,
    clean_account_digits,
    mask_account_no,
    normalize_broker_activities,
)

KST = timezone(timedelta(hours=9))
router = APIRouter(prefix='/api/sync', tags=['sync'])


class Compare(BaseModel):
    portfolio_id: str
    account_id: str


class ManualCheckRequest(BaseModel):
    portfolio_id: str | None = None
    account_id: str | None = None


@router.post('/namuh')
def sync_namuh_accounts():
    raise HTTPException(status_code=410, detail='자동 잔고 덮어쓰기를 중단했습니다. 5번 탭의 나무 잔고 대조를 이용해주세요.')


@router.post('/namuh/compare')
def compare_namuh(req: Compare):
    account = next((a for a in get_all_accounts(portfolio_id=req.portfolio_id) if str(a['id']) == req.account_id), None)
    if not account:
        raise HTTPException(status_code=404, detail='현재 포트폴리오의 계좌를 선택해주세요.')
    kind = account.get('account_type', '')
    if kind in ('ISA', 'IRP', '연금저축계좌', '연금', 'PENSION'):
        raise HTTPException(status_code=400, detail='이 계좌는 현재 나무 API 조회를 지원하지 않습니다. 실제 잔고를 확인해 수동 정정해주세요.')
    if kind == '금현물':
        data, error = nh_api_client.fetch_gold_account_balance(account['account_no'])
    elif kind == 'CMA':
        data, error = nh_api_client.fetch_account_balance(account['account_no'])
    else:
        data, error = nh_api_client.fetch_full_account_balance(account['account_no'])
    if not data:
        raise HTTPException(status_code=502, detail='나무 잔고 조회에 실패했습니다. 현재 장부는 변경하지 않았습니다.')
    holdings = get_all_holdings(portfolio_id=req.portfolio_id)
    assets = {str(a['ticker']).upper(): a for a in get_all_assets(portfolio_id=req.portfolio_id)}
    comparison = []
    provided = isinstance(data.get('holdings'), list)
    if provided:
        for h in data['holdings']:
            asset = assets.get(str(h['ticker']).upper())
            aid = asset['id'] if asset else None
            old = next((v for v in holdings if v['account_id'] == req.account_id and v['asset_id'] == aid), {})
            comparison.append(dict(
                asset_id=aid,
                ticker=h['ticker'],
                name=asset['name'] if asset else h.get('name', h['ticker']),
                book_quantity=old.get('quantity', 0),
                broker_quantity=h['quantity'],
                broker_avg_price=h.get('avg_price'),
                broker_avg_price_usd=h.get('avg_price_usd'),
                market=asset['market'] if asset else None,
            ))
        # An omitted ticker may reflect pagination or one market failing. Never infer zero.
    return dict(
        account_id=req.account_id,
        book_krw=account['deposit_krw'],
        book_usd=account.get('deposit_usd', 0),
        broker_krw=data.get('deposit_krw'),
        broker_usd=data.get('deposit_usd'),
        holdings_provided=provided,
        holdings=comparison,
        message='조회 결과입니다. 아직 예수금·수량·평단가를 변경하지 않았습니다.',
    )


@router.get('/namuh/checks')
def get_namuh_balance_checks(portfolio_id: str | None = Query(default=None)):
    """Return latest read-only periodic NH balance checks with live resolution overlay."""
    return BrokerBalanceWatcher().read_status(portfolio_id=portfolio_id)


@router.post('/namuh/checks/run')
def trigger_namuh_balance_checks(req: ManualCheckRequest | None = None):
    """Run an on-demand read-only NH balance check (never modifies bookkeeping)."""
    payload = req or ManualCheckRequest()
    try:
        return run_manual_check(portfolio_id=payload.portfolio_id, account_id=payload.account_id)
    except ValueError as exc:
        raise HTTPException(status_code=429, detail=str(exc))


@router.post('/namuh/checks/{check_id}/dismiss')
def dismiss_namuh_balance_check(check_id: str):
    """Hide a balance mismatch alert until the next scheduled check."""
    updated = broker_checks_repo.dismiss_check(broker_context(), check_id, datetime.now(timezone.utc))
    if not updated:
        raise HTTPException(status_code=404, detail='숨김 처리할 점검 항목을 찾지 못했습니다.')
    return {'status': 'dismissed', 'id': check_id}


class DiscoverActivitiesRequest(BaseModel):
    portfolio_id: str = 'all'
    start_date: date | None = None
    end_date: date | None = None
    days: int = Field(default=3, ge=1, le=15)


class DismissActivityItem(BaseModel):
    portfolio_id: str = Field(min_length=1, max_length=100)
    account_id: str = Field(min_length=1, max_length=100)
    fingerprint: str = Field(min_length=16, max_length=128)
    event_date: date
    kind: str = Field(min_length=1, max_length=40)
    summary: dict = Field(default_factory=dict)
    paired_account_id: str | None = None
    paired_portfolio_id: str | None = None
    paired_fingerprint: str | None = None


class DismissActivitiesRequest(BaseModel):
    items: list[DismissActivityItem] = Field(min_length=1, max_length=100)


class RestoreActivityRequest(BaseModel):
    portfolio_id: str = Field(min_length=1, max_length=100)
    account_id: str = Field(min_length=1, max_length=100)
    fingerprint: str = Field(min_length=16, max_length=128)


@router.post('/namuh/discover')
def discover_namuh_activities(req: DiscoverActivitiesRequest | None = None):
    """Read-only discovery of unrecorded Namuh transactions across accounts."""
    payload = req or DiscoverActivitiesRequest()
    today_kst = datetime.now(KST).date()
    end_day = min(payload.end_date or today_kst, today_kst)
    start_day = payload.start_date or (end_day - timedelta(days=max(1, payload.days) - 1))
    if start_day > end_day:
        raise HTTPException(status_code=400, detail='탐색 시작일은 종료일보다 늦을 수 없습니다.')
    if (end_day - start_day).days > 14:
        raise HTTPException(status_code=400, detail='한 번에 최대 15일 범위까지 탐색할 수 있습니다.')

    ctx = broker_context()
    snapshot = broker_activity_repo.read_discovery_snapshot(ctx, start_day, end_day)

    api_accounts, acct_err = nh_api_client.fetch_account_list()
    if api_accounts is None:
        raise HTTPException(
            status_code=502,
            detail='나무 API 계좌 목록 조회에 실패했습니다. 잠시 후 다시 시도해주세요. 현재 장부는 변경하지 않았습니다.',
        )
    allowed_digits = {a['account_no'] for a in api_accounts} if api_accounts else None

    target_supported, unsupported = classify_accounts_for_discovery(
        snapshot['accounts'], allowed_digits, portfolio_id=payload.portfolio_id
    )
    all_supported, _ = classify_accounts_for_discovery(
        snapshot['accounts'], allowed_digits, portfolio_id='all'
    )
    target_ids = {str(a['id']) for a in target_supported}

    start_ymd = start_day.strftime('%Y%m%d')
    end_ymd = end_day.strftime('%Y%m%d')
    us_start_day = start_day - timedelta(days=1)
    us_start_ymd = us_start_day.strftime('%Y%m%d')
    kr_days = [start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1)]
    us_days = [us_start_day] + kr_days

    account_payloads = {}
    account_errors = []

    for acc in all_supported:
        aid = str(acc['id'])
        is_target = aid in target_ids
        acc_no = acc['account_no']
        acc_type = str(acc.get('account_type') or '')

        tot_res, tot_err = nh_api_client.fetch_total_transactions(acc_no, start_ymd, end_ymd)
        if tot_err:
            if str(tot_err).startswith('UNSUPPORTED_ACCOUNT:'):
                if is_target:
                    unsupported.append({
                        'account_id': aid,
                        'portfolio_id': str(acc['portfolio_id']),
                        'portfolio_name': acc.get('portfolio_name') or str(acc['portfolio_id']),
                        'account_alias': acc['account_alias'],
                        'account_type': acc_type,
                        'masked_account_no': mask_account_no(acc_no),
                        'reason': '나무 Open API 정책상 거래내역 조회가 제한된 계좌입니다.',
                    })
                continue
            if is_target:
                account_errors.append({
                    'account_id': aid,
                    'account_alias': acc['account_alias'],
                    'message': '종합거래내역 조회 중 일시적 오류가 발생했습니다.',
                })
            continue

        acc_bundle = {
            'total_transactions': tot_res.get('rows', []),
            'kr_executions': {},
            'gold_executions': {},
            'us_executions': {},
            'us_daily_transactions': [],
        }

        if is_target:
            if acc_type == '금현물':
                for d in kr_days:
                    g_res, g_err = nh_api_client.fetch_gold_order_executions(acc_no, d.strftime('%Y%m%d'))
                    if g_res is not None:
                        acc_bundle['gold_executions'][d.isoformat()] = g_res.get('rows', [])
                    elif g_err and not str(g_err).startswith('UNSUPPORTED_ACCOUNT:'):
                        account_errors.append({
                            'account_id': aid,
                            'account_alias': acc['account_alias'],
                            'message': f'{d.isoformat()} 금현물 체결 조회 중 일시적 오류가 발생했습니다.',
                        })
            elif acc_type != 'CMA':
                us_tx_res, _ = nh_api_client.fetch_us_daily_transactions(acc_no, us_start_ymd, end_ymd)
                if us_tx_res is not None:
                    acc_bundle['us_daily_transactions'] = us_tx_res.get('rows', [])
                for d in kr_days:
                    k_res, k_err = nh_api_client.fetch_kr_order_executions(acc_no, d.strftime('%Y%m%d'))
                    if k_res is not None:
                        acc_bundle['kr_executions'][d.isoformat()] = k_res.get('rows', [])
                    elif k_err and not str(k_err).startswith('UNSUPPORTED_ACCOUNT:'):
                        account_errors.append({
                            'account_id': aid,
                            'account_alias': acc['account_alias'],
                            'message': f'{d.isoformat()} 국내 체결 조회 중 일시적 오류가 발생했습니다.',
                        })
                for d in us_days:
                    u_res, _ = nh_api_client.fetch_us_order_executions(acc_no, d.strftime('%Y%m%d'))
                    if u_res is not None:
                        acc_bundle['us_executions'][d.isoformat()] = u_res.get('rows', [])

        account_payloads[aid] = acc_bundle

    normalized = normalize_broker_activities(
        snapshot,
        account_payloads,
        start_date=start_day.isoformat(),
        end_date=end_day.isoformat(),
        portfolio_id=payload.portfolio_id,
    )

    sanitized_accounts = [
        {
            'id': str(a['id']),
            'portfolio_id': str(a['portfolio_id']),
            'portfolio_name': a.get('portfolio_name') or str(a['portfolio_id']),
            'account_alias': a['account_alias'],
            'account_type': a['account_type'],
            'masked_account_no': mask_account_no(a.get('account_no')),
            'deposit_krw': a['deposit_krw'],
            'deposit_usd': a['deposit_usd'],
            'fee_schedule': a.get('fee_schedule') or {},
        }
        for a in snapshot['accounts']
        if str(a.get('account_type') or '') != '정기예금'
    ]

    return {
        'portfolio_id': payload.portfolio_id,
        'start_date': start_day.isoformat(),
        'end_date': end_day.isoformat(),
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'candidates': normalized['candidates'],
        'counts': normalized['counts'],
        'unsupported_accounts': unsupported,
        'account_errors': account_errors,
        'accounts': sanitized_accounts,
        'assets': snapshot['assets'],
        'usd_states': snapshot['usd_states'],
        'trackings': snapshot['trackings'],
        'flows': snapshot['flows'],
        'exchange_rate': snapshot['exchange_rate'],
        'message': '읽기 전용 탐색 결과입니다. 승인 반영 전까지 장부는 변경되지 않습니다.',
    }


@router.post('/namuh/activity/dismiss')
def dismiss_namuh_activities(req: DismissActivitiesRequest):
    """Persistently hide selected discovered transactions from future scans."""
    now = datetime.now(timezone.utc)
    rows = []
    for item in req.items:
        rows.append({
            'portfolio_id': item.portfolio_id,
            'account_id': item.account_id,
            'fingerprint': item.fingerprint,
            'event_date': item.event_date,
            'kind': item.kind,
            'summary': item.summary,
        })
        if item.paired_fingerprint and item.paired_account_id:
            rows.append({
                'portfolio_id': item.paired_portfolio_id or item.portfolio_id,
                'account_id': item.paired_account_id,
                'fingerprint': item.paired_fingerprint,
                'event_date': item.event_date,
                'kind': 'DEPOSIT' if item.kind == 'WITHDRAW' else 'WITHDRAW',
                'summary': item.summary,
            })
    saved = broker_activity_repo.dismiss_items(broker_context(), rows, now)
    return {'status': 'dismissed', 'count': saved}


@router.post('/namuh/activity/restore')
def restore_namuh_activity(req: RestoreActivityRequest):
    """Restore a previously dismissed transaction fingerprint."""
    restored = broker_activity_repo.restore_dismissed(
        broker_context(), req.portfolio_id, req.account_id, req.fingerprint
    )
    if not restored:
        raise HTTPException(status_code=404, detail='복원할 무시 항목을 찾지 못했습니다.')
    return {'status': 'restored', 'fingerprint': req.fingerprint}
