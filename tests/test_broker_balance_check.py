"""Integration tests for periodic NH balance check worker, repository, and protected HTTP routes."""
from datetime import datetime, timezone
import json
import sqlite3
import uuid

from fastapi.testclient import TestClient
from psycopg2.extras import Json

from backend import broker_balance_check as worker_mod
from backend.main import app
from backend.security import issue_session
from data.repositories import broker_checks as repo
from data.repository_context import RepositoryContext
from logic import broker_reconciliation as br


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

    def _row(self, r):
        if r is None:
            return None
        if not self._dict:
            return tuple(r)
        return dict(r)

    def fetchone(self):
        return self._row(self._raw.fetchone())

    def fetchall(self):
        return [self._row(r) for r in self._raw.fetchall()]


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


def _make_memory_ctx():
    db = sqlite3.connect(':memory:', check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE broker_balance_runs(
            check_date TEXT NOT NULL,
            slot TEXT NOT NULL,
            trigger_type TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            checked_count INTEGER NOT NULL DEFAULT 0,
            mismatch_count INTEGER NOT NULL DEFAULT 0,
            error_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(check_date, slot)
        );
        CREATE TABLE broker_balance_checks(
            id TEXT PRIMARY KEY,
            check_date TEXT NOT NULL,
            slot TEXT NOT NULL,
            portfolio_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            status TEXT NOT NULL,
            book_krw REAL NOT NULL DEFAULT 0,
            broker_krw REAL,
            delta_krw REAL,
            book_usd REAL NOT NULL DEFAULT 0,
            broker_usd REAL,
            delta_usd REAL,
            holding_mismatches TEXT NOT NULL DEFAULT '[]',
            summary TEXT NOT NULL DEFAULT '{}',
            dismissed_at TEXT
        );
    ''')
    return RepositoryContext(lambda: _SqliteConn(db), lambda: uuid.uuid4().hex, lambda: None)


def test_watcher_runs_once_per_slot_handles_partial_errors_and_never_mutates_ledger():
    ctx = _make_memory_ctx()
    accounts = [
        {'id': 'acc_gen', 'account_no': '205-01-111111', 'account_alias': '일반위탁', 'account_type': '일반', 'deposit_krw': 50000.0, 'deposit_usd': 100.0},
        {'id': 'acc_gold', 'account_no': '205-05-222222', 'account_alias': '금현물', 'account_type': '금현물', 'deposit_krw': 20000.0, 'deposit_usd': 0.0},
        {'id': 'acc_isa', 'account_no': '212-02-333333', 'account_alias': 'ISA', 'account_type': 'ISA', 'deposit_krw': 100000.0, 'deposit_usd': 0.0},
    ]
    initial_snapshot = json.dumps(accounts, sort_keys=True)
    calls = []

    def fake_fetch(acc):
        calls.append(acc['id'])
        if acc['id'] == 'acc_gen':
            return {'deposit_krw': 49820.0, 'deposit_usd': 99.85, 'holdings': []}, None
        return None, 'timeout'

    now_ref = [datetime(2026, 12, 20, 7, 35, tzinfo=br.KST).astimezone(timezone.utc)]
    watcher = worker_mod.BrokerBalanceWatcher(
        ctx,
        fetch_balance=fake_fetch,
        now=lambda: now_ref[0],
        read_portfolios=lambda: [{'id': 'p1'}],
        read_accounts=lambda portfolio_id=None: accounts,
        read_assets=lambda portfolio_id=None: [],
        read_holdings=lambda portfolio_id=None: [],
    )

    first = watcher.tick()
    assert first is not None
    assert first['slot'] == '07:30'
    assert first['status'] == 'PARTIAL'
    assert first['checked_count'] == 1
    assert first['mismatch_count'] == 1
    assert first['error_count'] == 1
    assert calls == ['acc_gen', 'acc_gold']  # ISA excluded

    # Second tick in the same 07:30 slot must be a no-op (idempotent)
    assert watcher.tick() is None
    assert calls == ['acc_gen', 'acc_gold']

    # Ledger data is strictly read-only
    assert json.dumps(accounts, sort_keys=True) == initial_snapshot

    # Read status shows 2 active items (acc_gen micro fee + acc_gold error)
    status = watcher.read_status(portfolio_id='p1')
    assert status['supported_account_count'] == 2
    assert status['active_mismatch_count'] == 2
    gen_item = next(i for i in status['active_items'] if i['account_id'] == 'acc_gen')
    assert gen_item['status'] == 'MICRO_FEE_DRIFT'
    assert len(gen_item['summary']['settlement_suggestions']) == 2

    # Simulate user confirming KRW + USD settlements -> live balance now matches broker
    accounts[0]['deposit_krw'] = 49820.0
    accounts[0]['deposit_usd'] = 99.85
    after_settle = watcher.read_status(portfolio_id='p1')
    assert after_settle['active_mismatch_count'] == 1
    assert all(i['account_id'] != 'acc_gen' for i in after_settle['active_items'])

    # Dismissing the error item clears active count to 0
    err_item = after_settle['active_items'][0]
    assert repo.dismiss_check(ctx, err_item['id'], now_ref[0]) is True
    assert watcher.read_status(portfolio_id='p1')['active_mismatch_count'] == 0

    # At 16:00 KST, the second daily slot executes cleanly
    now_ref[0] = datetime(2026, 12, 20, 16, 2, tzinfo=br.KST).astimezone(timezone.utc)
    second = watcher.tick()
    assert second is not None
    assert second['slot'] == '16:00'


def test_sync_checks_routes_require_auth_and_enforce_manual_cooldown(monkeypatch):
    ctx = _make_memory_ctx()
    accounts = [
        {'id': 'acc1', 'account_no': '205-01-111111', 'account_alias': '일반위탁', 'account_type': '일반', 'deposit_krw': 10000.0, 'deposit_usd': 0.0},
    ]
    watcher = worker_mod.BrokerBalanceWatcher(
        ctx,
        fetch_balance=lambda acc: ({'deposit_krw': 9700.0, 'deposit_usd': 0.0, 'holdings': []}, None),
        now=lambda: datetime(2026, 12, 20, 7, 30, tzinfo=br.KST).astimezone(timezone.utc),
        read_portfolios=lambda: [{'id': 'p1'}],
        read_accounts=lambda portfolio_id=None: accounts,
        read_assets=lambda portfolio_id=None: [],
        read_holdings=lambda portfolio_id=None: [],
    )
    worker_mod.reset_manual_cooldown()
    monkeypatch.setattr('backend.routers.sync.BrokerBalanceWatcher', lambda: watcher)
    monkeypatch.setattr('backend.routers.sync.broker_context', lambda: ctx)
    monkeypatch.setattr(
        'backend.routers.sync.run_manual_check',
        lambda **kw: worker_mod.run_manual_check(watcher=watcher, cooldown=30.0, **kw),
    )

    token = issue_session()['access_token']
    headers = {'Authorization': f'Bearer {token}'}
    client = TestClient(app)

    # Unauthenticated blocked
    assert client.get('/api/sync/namuh/checks?portfolio_id=p1').status_code == 401
    assert client.post('/api/sync/namuh/checks/run', json={'portfolio_id': 'p1'}).status_code == 401

    # Manual check succeeds and returns 1 active micro-fee item
    res = client.post('/api/sync/namuh/checks/run', json={'portfolio_id': 'p1'}, headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body['active_mismatch_count'] == 1
    check_id = body['active_items'][0]['id']
    assert body['schedule']['slots'] == ['07:30', '16:00']
    assert body['schedule']['thresholds'] == {'krw': 1000.0, 'usd': 1.0}

    # Immediate second manual run is rate-limited (429)
    res_again = client.post('/api/sync/namuh/checks/run', json={'portfolio_id': 'p1'}, headers=headers)
    assert res_again.status_code == 429

    # GET returns the stored alert; dismiss hides it
    get_res = client.get('/api/sync/namuh/checks?portfolio_id=p1', headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()['active_mismatch_count'] == 1

    dis_res = client.post(f'/api/sync/namuh/checks/{check_id}/dismiss', headers=headers)
    assert dis_res.status_code == 200
    assert client.get('/api/sync/namuh/checks?portfolio_id=p1', headers=headers).json()['active_mismatch_count'] == 0


def test_default_watcher_constructor_binds_real_data_manager_readers():
    watcher = worker_mod.BrokerBalanceWatcher()
    assert callable(watcher.read_portfolios)
    assert callable(watcher.read_accounts)
    assert callable(watcher.read_assets)
    assert callable(watcher.read_holdings)
