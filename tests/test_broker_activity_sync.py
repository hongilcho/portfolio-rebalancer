"""Unit and route tests for Namuh PLUG unrecorded transaction discovery & approval."""
from datetime import date, datetime, timezone
import json
import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient
from psycopg2.extras import Json

from backend.main import app
from backend.security import issue_session
from data.nh_api import NamuhAPIClient
from data.repositories import broker_activity_sync as sync_repo
from data.repository_context import RepositoryContext
from logic.broker_activity_sync import (
    classify_accounts_for_discovery,
    mask_account_no,
    normalize_broker_activities,
)
from logic.trade_entry import validate_notice_asset, validate_notice_fields


class _FakeResponse:
    def __init__(self, status_code=200, body=None, headers=None):
        self.status_code = status_code
        self._body = body if body is not None else {}
        self.headers = headers or {}
        self.text = json.dumps(self._body, ensure_ascii=False)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


class _SqliteCursor:
    def __init__(self, raw, dict_rows=False):
        self._raw = raw
        self._dict = dict_rows
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._raw.close()

    def execute(self, sql, params=None):
        sql = sql.replace('portfolio_analytics.', '').replace('%s', '?')
        sql = sql.replace(
            'ON CONFLICT(portfolio_id, account_id, fingerprint)',
            'ON CONFLICT(portfolio_id, account_id, fingerprint)',
        )
        converted = []
        for p in (params or ()):
            if isinstance(p, Json):
                converted.append(json.dumps(p.adapted))
            elif hasattr(p, 'isoformat'):
                converted.append(p.isoformat())
            else:
                converted.append(p)
        self._raw.execute(sql, converted)
        self.rowcount = self._raw.rowcount

    def fetchall(self):
        rows = self._raw.fetchall()
        return [dict(r) if self._dict else tuple(r) for r in rows]


class _SqliteConn:
    def __init__(self, db):
        self._db = db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def cursor(self, cursor_factory=None):
        return _SqliteCursor(self._db.cursor(), dict_rows=cursor_factory is not None)

    def commit(self):
        self._db.commit()

    def rollback(self):
        self._db.rollback()


def _make_dismissal_ctx():
    db = sqlite3.connect(':memory:', check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE broker_sync_dismissals(
            portfolio_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            event_date TEXT NOT NULL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '{}',
            dismissed_at TEXT NOT NULL,
            PRIMARY KEY(portfolio_id, account_id, fingerprint)
        );
    ''')
    return RepositoryContext(lambda: _SqliteConn(db), lambda: uuid.uuid4().hex, lambda: None, lambda: 1380.0)


def test_namuh_inquiry_pagination_empty_codes_401_retry_and_unsupported_gateway(monkeypatch):
    client = NamuhAPIClient()
    client._min_call_interval = 0.0
    client.access_token = 'tok_old'
    client.token_expiry = 9999999999.0

    calls = []

    def fake_post(url, headers=None, json=None, data=None, timeout=10, verify=False):
        calls.append((url, headers, json))
        if url.endswith('/oauth2/token'):
            return _FakeResponse(200, {'access_token': 'tok_new', 'expires_in': 86400})
        if len(calls) == 1:
            # First inquiry gets 401 -> triggers single token refresh
            return _FakeResponse(401, {'rsp_cd': 'IGW40001', 'rsp_msg': 'expired'})
        if url.endswith('/common/inquiry/v1/totalTransaction'):
            cts = (headers or {}).get('cts', '')
            if not cts:
                return _FakeResponse(
                    200,
                    {'rsp_cd': '00218', 'rsp_msg': '계속 조회', 'Output_0': [{'trd_dt': '20261228', 'trd_amt': 1000}]},
                    headers={'cts_flag': 'Y', 'cts': 'PAGE2'},
                )
            # Page 2 returns same cts 'PAGE2' -> loop guard stops cleanly
            return _FakeResponse(
                200,
                {'rsp_cd': '00166', 'rsp_msg': '완료', 'Output_0': [{'trd_dt': '20261228', 'trd_amt': 2000}]},
                headers={'cts_flag': 'Y', 'cts': 'PAGE2'},
            )
        if url.endswith('/krstock/inquiry/v1/dailyOrderExecution'):
            # Empty result code 11512 with omitted Output_0 -> 0 rows, not an error
            return _FakeResponse(200, {'rsp_cd': '11512', 'rsp_msg': '조회내역 없음'})
        # Unsupported ISA gateway error
        return _FakeResponse(400, {'rsp_cd': 'IGW40018', 'rsp_msg': '토큰정보에 발급된 계좌정보가 존재하지 않습니다'})

    monkeypatch.setattr('data.nh_api.requests.post', fake_post)

    res, err = client.fetch_total_transactions('205-01-987654', '2026-12-28', '2026-12-28')
    assert err is None
    assert len(res['rows']) == 2
    assert client.access_token == 'tok_new'

    empty_res, empty_err = client.fetch_kr_order_executions('205-01-987654', '2026-12-28')
    assert empty_err is None
    assert empty_res['rows'] == []

    unsup_res, unsup_err = client.fetch_deposit_withdrawals('212-02-123456', '2026-12-28', '2026-12-28')
    assert unsup_res is None
    assert unsup_err.startswith('UNSUPPORTED_ACCOUNT:IGW40018')
    assert '123456' not in mask_account_no('212-02-123456')[:8]


def test_normalize_multi_account_scenario_pairing_cash_first_ordering_and_dedup():
    snapshot = {
        'portfolios': [
            {'id': 'default', 'name': '미래 성장포트', 'is_default': True},
            {'id': 'general', 'name': '일반투자', 'is_default': False},
        ],
        'accounts': [
            {'id': 'acc_cma', 'portfolio_id': 'default', 'portfolio_name': '미래 성장포트', 'account_no': '11122233344', 'account_alias': '현금저장소', 'account_type': 'CMA', 'deposit_krw': 2500000, 'deposit_usd': 0, 'fee_schedule': {}},
            {'id': 'acc_etf', 'portfolio_id': 'default', 'portfolio_name': '미래 성장포트', 'account_no': '22233344455', 'account_alias': '해외ETF직투계좌', 'account_type': '종합매매', 'deposit_krw': 480000, 'deposit_usd': 500, 'fee_schedule': {}},
            {'id': 'acc_gold', 'portfolio_id': 'default', 'portfolio_name': '미래 성장포트', 'account_no': '33344455566', 'account_alias': '금현물계좌', 'account_type': '금현물', 'deposit_krw': 5000, 'deposit_usd': 0, 'fee_schedule': {}},
            {'id': 'acc_isa', 'portfolio_id': 'default', 'portfolio_name': '미래 성장포트', 'account_no': '44455566677', 'account_alias': '본인 ISA', 'account_type': 'ISA', 'deposit_krw': 10000, 'deposit_usd': 0, 'fee_schedule': {}},
            {'id': 'acc_liq', 'portfolio_id': 'general', 'portfolio_name': '일반투자', 'account_no': '55566677788', 'account_alias': '유동성창고', 'account_type': '종합매매', 'deposit_krw': 20000, 'deposit_usd': 150, 'fee_schedule': {}},
        ],
        'assets': [
            {'id': 'ast_n0', 'portfolio_id': 'default', 'name': 'ACE 미국30년국채액티브', 'ticker': '0085N0', 'market': 'KR', 'allowed_accounts': ['acc_etf'], 'is_deposit': False},
            {'id': 'ast_p0', 'portfolio_id': 'default', 'name': 'ACE 미국10년국채액티브', 'ticker': '0085P0', 'market': 'KR', 'allowed_accounts': ['acc_etf', 'acc_isa'], 'is_deposit': False},
            {'id': 'ast_gold', 'portfolio_id': 'default', 'name': 'KRX 금현물', 'ticker': 'M04020000', 'market': 'KR', 'allowed_accounts': ['acc_gold'], 'is_deposit': False},
            {'id': 'ast_pdbc', 'portfolio_id': 'default', 'name': 'Invesco PDBC', 'ticker': 'PDBC', 'market': 'US', 'allowed_accounts': ['acc_etf'], 'is_deposit': False},
            {'id': 'ast_mmf', 'portfolio_id': 'general', 'name': 'KODEX 머니마켓액티브', 'ticker': '488770', 'market': 'KR', 'allowed_accounts': ['acc_liq'], 'is_deposit': False},
            {'id': 'ast_sgov', 'portfolio_id': 'general', 'name': 'iShares SGOV', 'ticker': 'SGOV', 'market': 'US', 'allowed_accounts': ['acc_liq'], 'is_deposit': False},
        ],
        'trades': [
            # Already recorded order #9001 must classify as ALREADY_RECORDED
            {'id': 'tr_done', 'account_id': 'acc_etf', 'asset_id': 'ast_p0', 'trade_date': '2026-12-28', 'trade_type': 'BUY', 'currency': 'KRW', 'quantity': 10, 'price': 10100, 'import_source': 'NAMUH_API', 'broker_order_no': '9001'},
        ],
        'notices': [],
        'flows': [],
        'usd_events': [],
        'usd_states': {
            'acc_etf': {'account_id': 'acc_etf', 'usd_balance': 500, 'cost_krw': 690000, 'last_event_date': '2026-12-20'},
            'acc_liq': {'account_id': 'acc_liq', 'usd_balance': 150, 'cost_krw': 207000, 'last_event_date': '2026-12-20'},
        },
        'trackings': {},
        'dividend_cache': {'div_US_PDBC': [{'date': '2026-12-18', 'amount': 0.52}]},
        'dismissals': [],
        'exchange_rate': 1390.0,
    }

    supported, unsupported = classify_accounts_for_discovery(snapshot['accounts'])
    assert {a['id'] for a in supported} == {'acc_cma', 'acc_etf', 'acc_gold', 'acc_liq'}
    assert len(unsupported) == 1
    assert unsupported[0]['account_alias'] == '본인 ISA'
    assert '44455566677' not in unsupported[0]['masked_account_no']

    payloads = {
        'acc_cma': {
            'total_transactions': [
                # Unpaired NH internal transfer to ISA -> external=False, transfer_hint=True
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '대체출금', 'cur_cd': 'KRW', 'trd_amt': 2000000, 'trd_af_dca': 500000},
                # Paired cross-portfolio transfer to 유동성창고 -> auto-merged!
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '대체출금', 'cur_cd': 'KRW', 'trd_amt': 300000, 'trd_af_dca': 200000},
                # CMA sweep noise -> skipped!
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '발행어음매수', 'iem_cd': 'NHKRCMA030', 'cur_cd': 'KRW', 'trd_amt': 200000},
            ],
        },
        'acc_etf': {
            'total_transactions': [
                # T+2 stock settlement row -> skipped (zero duplication with execution API!)
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '코스피매수', 'iem_cd': '0085P0', 'cur_cd': 'KRW', 'trd_qty': 34, 'trd_uit_pr': 10200, 'trd_amt': 346800},
                # FX conversion
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '외화매도', 'cur_cd': 'USD', 'trd_amt': 478479, 'trd_af_dca': 478485},
            ],
            'kr_executions': {
                '2026-12-28': [
                    # Listed BUY before SELL in raw feed to verify cash-first sort puts SELL (priority 40) before BUY (priority 50)!
                    {'itg_orr_no': 1005, 'iem_cd': '0085P0', 'iem_nm': 'ACE 미국10년국채액티브', 'sby_dit_cd_nm': '현금매수', 'tot_cns_qty': 34, 'cns_avg_uit_pr': 10200, 'cns_amt': 346800},
                    {'itg_orr_no': 1002, 'iem_cd': '0085N0', 'iem_nm': 'ACE 미국30년국채액티브', 'sby_dit_cd_nm': '현금매도', 'tot_cns_qty': 33, 'cns_avg_uit_pr': 10550, 'cns_amt': 348150},
                    {'itg_orr_no': 9001, 'iem_cd': '0085P0', 'iem_nm': 'ACE 미국10년국채액티브', 'sby_dit_cd_nm': '현금매수', 'tot_cns_qty': 10, 'cns_avg_uit_pr': 10100, 'cns_amt': 101000},
                ],
            },
            'us_daily_transactions': [
                {'trd_dt': '20261228', 'sps_cd_nm': '외화배당금입금', 'iem_cd': 'PDBC US', 'iem_nm': 'INVESCO PDBC', 'fc_trd_amt': 136.08, 'fc_tax_sum': 24.01, 'ose_fee': 0.0, 'tax_sum': 0, 'aly_xcg_rt': 1337.2},
            ],
        },
        'acc_gold': {
            'total_transactions': [
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '이체입금', 'cur_cd': 'KRW', 'trd_amt': 2550000, 'trd_af_dca': 2555000},
            ],
            'gold_executions': {
                '2026-12-28': [
                    {'itg_orr_no': 2001, 'iem_cd': 'M04020000', 'iem_nm': '금 99.99_1Kg', 'sby_dit_cd_nm': '현금매수', 'tot_cns_qty': 16, 'cns_avg_uit_pr': 158000, 'cns_amt': 2528000},
                ],
            },
        },
        'acc_liq': {
            'total_transactions': [
                # Counterpart of 300,000 transfer from acc_cma
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '대체입금', 'cur_cd': 'KRW', 'trd_amt': 300000, 'trd_af_dca': 320000},
                {'trd_dt': '20261228', 'sps_cd_krl_anm': '이체입금', 'cur_cd': 'KRW', 'trd_amt': 6600000, 'trd_af_dca': 6920000},
            ],
            'kr_executions': {
                '2026-12-28': [
                    {'itg_orr_no': 3001, 'iem_cd': '488770', 'iem_nm': 'KODEX 머니마켓액티브', 'sby_dit_cd_nm': '현금매수', 'tot_cns_qty': 64, 'cns_avg_uit_pr': 103000, 'cns_amt': 6592000},
                ],
            },
            'us_executions': {
                '2026-12-28': [
                    {'orr_no': 4001, 'orr_dt': '20261228', 'sby_dit_cd': '2', 'sby_dit_nm': '매수', 'iem_cd': 'SGOV', 'iem_nm': 'iShares SGOV', 'cns_qty': 1, 'cns_pr': 100.42},
                ],
            },
        },
    }

    result = normalize_broker_activities(
        snapshot, payloads, start_date='2026-12-28', end_date='2026-12-28', portfolio_id='all'
    )
    cands = result['candidates']

    # Verify already recorded order #9001
    done = [c for c in cands if c.get('broker_order_no') == '9001']
    assert len(done) == 1 and done[0]['status'] == 'ALREADY_RECORDED'

    # Verify paired transfer merged into 1 cross-portfolio item
    paired = [c for c in cands if c.get('paired')]
    assert len(paired) == 1
    assert paired[0]['cross_portfolio'] is True
    assert paired[0]['account_id'] == 'acc_cma'
    assert paired[0]['destination_account_id'] == 'acc_liq'
    assert paired[0]['default_selected'] is True

    # Verify unpaired '대체출금' 2,000,000 defaults to internal transfer awaiting counterparty selection
    unpaired = [c for c in cands if c['account_id'] == 'acc_cma' and c['krw_amount'] == 2000000]
    assert len(unpaired) == 1
    assert unpaired[0]['external'] is False
    assert unpaired[0]['requires_input'] is True
    assert unpaired[0]['default_selected'] is False

    # Verify PDBC foreign dividend math & auto ex-date proposal
    div = next(c for c in cands if c['kind'] == 'DIVIDEND')
    assert div['ticker'] == 'PDBC'
    assert div['usd_amount'] == 136.08
    assert div['tax_amount'] == 24.01
    assert div['gross_amount'] == 160.09
    assert div['dividend_ex_date'] == '2026-12-18'

    # Verify cash-first chronological ordering: deposits & transfers & dividends & FX & SELL precede BUY!
    kinds_order = [c['kind'] for c in cands if c['status'] == 'UNRECORDED']
    first_buy_idx = kinds_order.index('BUY')
    sell_idx = kinds_order.index('SELL')
    assert sell_idx < first_buy_idx
    for idx, k in enumerate(kinds_order):
        if k in ('DEPOSIT', 'DIVIDEND', 'EXCHANGE_OUT', 'SELL'):
            assert idx < first_buy_idx


def test_namuh_api_trade_validation_supports_kr_gold_and_us_while_preserving_kakao_rules():
    validate_notice_fields('NAMUH_API', '98200', 'BUY', 'USD', 10, '2026-12-28')
    validate_notice_fields('NAMUH_API', '2001', 'SELL', 'KRW', 16, '2026-12-28')
    validate_notice_asset(
        {'market': 'US', 'is_deposit': False, 'portfolio_id': 'p1', 'account_portfolio': 'p1', 'allowed_accounts': ['acc1']},
        'acc1',
        import_source='NAMUH_API',
    )
    with pytest.raises(ValueError):
        validate_notice_fields('NAMUH_KAKAO', '98200', 'BUY', 'USD', 10, '2026-12-28')


def test_discover_and_dismiss_http_routes_mask_accounts_and_persist_dismissals(monkeypatch):
    ctx = _make_dismissal_ctx()
    fake_snapshot = {
        'portfolios': [{'id': 'default', 'name': '미래 성장포트', 'is_default': True}],
        'accounts': [
            {'id': 'acc_cma', 'portfolio_id': 'default', 'portfolio_name': '미래 성장포트', 'account_no': '99988877766', 'account_alias': '현금저장소', 'account_type': 'CMA', 'deposit_krw': 100000, 'deposit_usd': 0, 'fee_schedule': {}},
            {'id': 'acc_isa', 'portfolio_id': 'default', 'portfolio_name': '미래 성장포트', 'account_no': '11122233344', 'account_alias': '본인 ISA', 'account_type': 'ISA', 'deposit_krw': 50000, 'deposit_usd': 0, 'fee_schedule': {}},
        ],
        'assets': [],
        'trades': [],
        'notices': [],
        'flows': [],
        'usd_events': [],
        'usd_states': {},
        'trackings': {},
        'dividend_cache': {},
        'dismissals': [],
        'exchange_rate': 1385.0,
    }

    def read_snap(_ctx, start_day, end_day):
        return {**fake_snapshot, 'dismissals': sync_repo.list_dismissed(ctx)}

    monkeypatch.setattr('backend.routers.sync.broker_context', lambda: ctx)
    monkeypatch.setattr('backend.routers.sync.broker_activity_repo.read_discovery_snapshot', read_snap)
    monkeypatch.setattr(
        'backend.routers.sync.nh_api_client.fetch_account_list',
        lambda: ([{'account_no': '99988877766', 'acct_type': '01'}], None),
    )
    monkeypatch.setattr(
        'backend.routers.sync.nh_api_client.fetch_total_transactions',
        lambda acc_no, s, e: (
            {'rows': [{'trd_dt': date.today().strftime('%Y%m%d'), 'sps_cd_krl_anm': '이체입금', 'cur_cd': 'KRW', 'trd_amt': 500000, 'trd_af_dca': 600000}]},
            None,
        ),
    )

    client = TestClient(app)
    assert client.post('/api/sync/namuh/discover', json={'days': 1}).status_code == 401

    token = issue_session()['access_token']
    headers = {'Authorization': f'Bearer {token}'}

    caps = client.get('/api/trades/capabilities', headers=headers)
    assert caps.status_code == 200
    assert caps.json()['namuh_activity_sync_protocol'] == 1

    res = client.post('/api/sync/namuh/discover', json={'portfolio_id': 'all', 'days': 1}, headers=headers)
    assert res.status_code == 200
    raw_json = res.text
    # Raw account numbers must never leak in API JSON responses
    assert '99988877766' not in raw_json
    assert '11122233344' not in raw_json

    body = res.json()
    assert body['counts']['unrecorded'] == 1
    assert len(body['unsupported_accounts']) == 1
    cand = body['candidates'][0]
    fp = cand['fingerprint']

    # Dismiss item -> subsequent discover classifies it as DISMISSED
    dis = client.post(
        '/api/sync/namuh/activity/dismiss',
        json={
            'items': [{
                'portfolio_id': 'default',
                'account_id': 'acc_cma',
                'fingerprint': fp,
                'event_date': cand['event_date'],
                'kind': cand['kind'],
                'summary': {'krw': 500000},
            }]
        },
        headers=headers,
    )
    assert dis.status_code == 200

    res2 = client.post('/api/sync/namuh/discover', json={'portfolio_id': 'all', 'days': 1}, headers=headers).json()
    assert res2['counts']['unrecorded'] == 0
    assert res2['counts']['dismissed'] == 1

    # Restore item -> returns to UNRECORDED
    rest = client.post(
        '/api/sync/namuh/activity/restore',
        json={'portfolio_id': 'default', 'account_id': 'acc_cma', 'fingerprint': fp},
        headers=headers,
    )
    assert rest.status_code == 200
    res3 = client.post('/api/sync/namuh/discover', json={'portfolio_id': 'all', 'days': 1}, headers=headers).json()
    assert res3['counts']['unrecorded'] == 1


def test_gold_execution_attaches_broker_confirmed_fee_and_vat_without_duplicating_cash_row():
    snapshot = {
        'portfolios': [{'id': 'default', 'name': '미래 성장포트', 'is_default': True}],
        'accounts': [
            {'id': 'acc_gold', 'portfolio_id': 'default', 'portfolio_name': '미래 성장포트', 'account_no': '33344455566', 'account_alias': '금현물계좌', 'account_type': '금현물', 'deposit_krw': 0, 'deposit_usd': 0, 'fee_schedule': {}},
        ],
        'assets': [
            {'id': 'ast_gold', 'portfolio_id': 'default', 'name': 'KRX 금99.99_1kg', 'ticker': 'M04020000', 'market': 'KR', 'allowed_accounts': ['acc_gold'], 'is_deposit': False},
        ],
        'trades': [],
        'notices': [],
        'flows': [],
        'usd_events': [],
        'usd_states': {},
        'trackings': {},
        'dividend_cache': {},
        'dismissals': [],
        'exchange_rate': 1390.0,
    }
    payloads = {
        'acc_gold': {
            'total_transactions': [
                {'trd_dt': '20261228', 'ral_trd_dt': '20261228', 'sps_cd_krl_anm': '이체입금', 'cur_cd': 'KRW', 'trd_amt': 2520000.0, 'trd_af_dca': 2520000.0, 'trd_orn_fee': 0.0, 'tax_sum': 0.0},
                {'trd_dt': '20261228', 'ral_trd_dt': '20261228', 'sps_cd_krl_anm': '금현물매수', 'iem_cd': 'M04020000', 'cur_cd': 'KRW', 'trd_qty': 16.0, 'trd_uit_pr': 156030.0, 'trd_amt': 2496480.0, 'trd_orn_fee': 4990.0, 'tax_sum': 499.0, 'trd_af_dca': 18031.0},
            ],
            'gold_executions': {
                '2026-12-28': [
                    {'itg_orr_no': 312484, 'iem_cd': 'M04020000', 'iem_nm': '금 99.99_1Kg', 'sby_dit_cd_nm': '현금매수', 'tot_cns_qty': 16, 'cns_avg_uit_pr': 156030, 'cns_amt': 2496480},
                ],
            },
        },
    }
    result = normalize_broker_activities(
        snapshot, payloads, start_date='2026-12-28', end_date='2026-12-28', portfolio_id='default'
    )
    cands = result['candidates']
    assert len(cands) == 2  # Exactly 1 DEPOSIT + 1 BUY (no duplicate settlement row!)
    assert [c['kind'] for c in cands] == ['DEPOSIT', 'BUY']
    gold_buy = cands[1]
    assert gold_buy['fee_amount'] == 5489
    assert gold_buy['fee_detail'] == {'commission': 4990, 'vat': 499}
    assert gold_buy['krw_amount'] == 2496480


def test_us_executions_deduplicates_identical_order_returned_across_kst_dates():
    snapshot = {
        'portfolios': [{'id': 'general', 'name': '일반투자', 'is_default': False}],
        'accounts': [
            {'id': 'acc_liq', 'portfolio_id': 'general', 'portfolio_name': '일반투자', 'account_no': '55566677788', 'account_alias': '유동성창고', 'account_type': '종합매매', 'deposit_krw': 20000, 'deposit_usd': 200, 'fee_schedule': {}},
        ],
        'assets': [
            {'id': 'ast_sgov', 'portfolio_id': 'general', 'name': 'iShares SGOV', 'ticker': 'SGOV', 'market': 'US', 'allowed_accounts': ['acc_liq'], 'is_deposit': False},
        ],
        'trades': [],
        'notices': [],
        'flows': [],
        'usd_events': [],
        'usd_states': {
            'acc_liq': {'account_id': 'acc_liq', 'usd_balance': 200, 'cost_krw': 276000, 'last_event_date': '2026-12-20'},
        },
        'trackings': {},
        'dividend_cache': {},
        'dismissals': [],
        'exchange_rate': 1390.0,
    }
    identical_order = {
        'orr_dt': '20261228',
        'orr_no': 10002254,
        'sby_dit_cd': '2',
        'sby_dit_nm': '매수',
        'iem_cd': 'SGOV',
        'iem_nm': 'iShares SGOV',
        'cns_qty': 1,
        'cns_pr': 100.38,
    }
    payloads = {
        'acc_liq': {
            'us_executions': {
                '2026-12-28': [dict(identical_order)],
                '2026-12-29': [dict(identical_order)],
            },
        },
    }
    result = normalize_broker_activities(
        snapshot, payloads, start_date='2026-12-29', end_date='2026-12-29', portfolio_id='all'
    )
    assert len(result['candidates']) == 1
    assert result['counts']['unrecorded'] == 1
    cand = result['candidates'][0]
    assert cand['broker_order_no'] == '10002254'
    assert cand['event_date'] == '2026-12-28'


def test_nh_balance_price_and_inquiry_auto_refresh_on_http_400_igw40043(monkeypatch):
    def run_case(call_fn, success_body):
        client = NamuhAPIClient()
        client._min_call_interval = 0.0
        client.access_token = 'tok_stale'
        client.token_expiry = 9999999999.0
        auth_headers = []
        token_calls = []

        def fake_post(url, headers=None, json=None, data=None, timeout=10, verify=False):
            if url.endswith('/oauth2/token'):
                token_calls.append(url)
                return _FakeResponse(200, {'access_token': 'tok_fresh', 'expires_in': 86400})
            auth = (headers or {}).get('Authorization')
            auth_headers.append(auth)
            if auth == 'Bearer tok_stale':
                return _FakeResponse(400, {'rsp_cd': 'IGW40043', 'rsp_msg': '유효하지 않은 token 입니다.'})
            return _FakeResponse(200, success_body)

        monkeypatch.setattr('data.nh_api.requests.post', fake_post)
        result = call_fn(client)
        assert auth_headers == ['Bearer tok_stale', 'Bearer tok_fresh']
        assert len(token_calls) == 1
        assert client.access_token == 'tok_fresh'
        return result

    dom_data, dom_err = run_case(
        lambda c: c.fetch_account_balance('205-01-987654'),
        {'Output_0': {'nxt2_dd_dca': '12345'}, 'Output_1': []},
    )
    assert dom_err is None and dom_data['deposit_krw'] == 12345.0

    gold_data, gold_err = run_case(
        lambda c: c.fetch_gold_account_balance('205-03-987654'),
        {'Output_0': {'nxt2_dd_dca': '18031'}, 'Output_1': []},
    )
    assert gold_err is None and gold_data['deposit_krw'] == 18031.0

    ov_data, ov_err = run_case(
        lambda c: c.fetch_overseas_account_balance('205-01-987654'),
        {'Output_0': {'fc_dca': '39.22', 'fc_ny_stl_xcl_amt': '0'}, 'Output_1': []},
    )
    assert ov_err is None and ov_data['deposit_usd'] == 39.22

    gold_price = run_case(
        lambda c: c.fetch_gold_price('M04020000'),
        {'Output_0': {'stck_prpr': '156030'}},
    )
    assert gold_price == 156030.0

    accts, acct_err = run_case(
        lambda c: c.fetch_account_list(),
        {'Output_0': [{'acct_no': '20501987654', 'acct_type': '01'}]},
    )
    assert acct_err is None and len(accts) == 1


def test_nh_rate_limit_429_does_not_refresh_token_and_logs_mask_account_no(monkeypatch, capsys):
    client = NamuhAPIClient()
    client._min_call_interval = 0.0
    client.access_token = 'tok_current'
    client.token_expiry = 9999999999.0
    token_calls = []

    def fake_post(url, headers=None, json=None, data=None, timeout=10, verify=False):
        if url.endswith('/oauth2/token'):
            token_calls.append(url)
            return _FakeResponse(200, {'access_token': 'tok_should_not_fetch', 'expires_in': 86400})
        return _FakeResponse(429, {'rsp_cd': 'IGW40043', 'rsp_msg': 'too many requests'})

    monkeypatch.setattr('data.nh_api.requests.post', fake_post)
    data, err = client.fetch_account_balance('205-01-987654')
    assert data is None and err is not None
    assert token_calls == []
    assert client.access_token == 'tok_current'

    out = capsys.readouterr().out
    assert '987654' not in out
    assert '205-01-987654' not in out
    assert '205****654' in out

    client.access_token = 'tok_newer'
    client._invalidate_token('tok_old')
    assert client.access_token == 'tok_newer'
