"""Scheduled read-only NH broker balance checker (07:30 & 16:00 KST).

Never modifies accounts, holdings, trades, or performance snapshots.
Actual balance corrections happen only after explicit user confirmation via /api/ledger-adjustments.
"""
from datetime import datetime, timezone
import logging
import os
import threading
import time

from data import data_manager as dm
from data.nh_api import nh_api_client
from data.repositories import broker_checks as repo_module
from data.repository_context import RepositoryContext
from logic import broker_reconciliation as policy

log = logging.getLogger(__name__)

MANUAL_COOLDOWN_SECONDS = 30.0
_manual_lock = threading.Lock()
_last_manual_run_monotonic = 0.0


def enabled():
    return os.getenv('BROKER_BALANCE_CHECK_ENABLED', '0').lower() in ('1', 'true', 'on')


def context():
    return RepositoryContext(dm.get_connection, dm.generate_id, dm.clear_all_caches)


def clock():
    return datetime.now(timezone.utc)


def default_fetch_balance(account, client=None):
    nh = client or nh_api_client
    kind = str(account.get('account_type') or '').strip()
    account_no = account.get('account_no', '')
    if kind == '금현물':
        return nh.fetch_gold_account_balance(account_no)
    if kind == 'CMA':
        return nh.fetch_account_balance(account_no)
    return nh.fetch_full_account_balance(account_no)


class BrokerBalanceWatcher:
    def __init__(
        self,
        ctx=None,
        *,
        fetch_balance=None,
        now=None,
        repo=None,
        read_portfolios=None,
        read_accounts=None,
        read_assets=None,
        read_holdings=None,
    ):
        self.ctx = ctx or context()
        self.fetch_balance = fetch_balance or default_fetch_balance
        self.now = now or clock
        self.repo = repo or repo_module
        self.read_portfolios = read_portfolios or dm.get_all_portfolios
        self.read_accounts = read_accounts or dm.get_all_accounts
        self.read_assets = read_assets or dm.get_all_assets
        self.read_holdings = read_holdings or dm.get_all_holdings

    def _target_portfolios(self, portfolio_id=None):
        if portfolio_id:
            return [str(portfolio_id)]
        return [str(p['id']) for p in (self.read_portfolios() or [])]

    def run_once(self, slot, trigger_type='SCHEDULED', *, portfolio_id=None, account_id=None):
        started_at = self.now()
        check_date = policy.moment_kst(started_at).date()
        if not self.repo.claim_run(self.ctx, check_date, slot, trigger_type, started_at):
            return None

        checked_count = 0
        mismatch_count = 0
        error_count = 0
        results = []

        try:
            for pid in self._target_portfolios(portfolio_id):
                accounts = self.read_accounts(portfolio_id=pid) or []
                supported = [a for a in accounts if policy.is_supported_account(a)]
                if account_id:
                    supported = [a for a in supported if str(a['id']) == str(account_id)]
                if not supported:
                    continue

                assets = self.read_assets(portfolio_id=pid) or []
                holdings = self.read_holdings(portfolio_id=pid) or []
                assets_by_ticker = {
                    str(a.get('ticker') or '').strip().upper(): a
                    for a in assets
                    if a.get('ticker')
                }

                for account in supported:
                    aid = str(account['id'])
                    observed_at = self.now()
                    try:
                        broker_data, _err = self.fetch_balance(account)
                    except Exception:
                        broker_data = None

                    if not broker_data:
                        error_count += 1
                        record = {
                            'status': 'ERROR',
                            'book_krw': float(account.get('deposit_krw') or 0),
                            'broker_krw': None,
                            'delta_krw': None,
                            'book_usd': float(account.get('deposit_usd') or 0),
                            'broker_usd': None,
                            'delta_usd': None,
                            'holding_mismatches': [],
                            'summary': {
                                'account_alias': account.get('account_alias', ''),
                                'account_type': account.get('account_type', ''),
                                'recommended_action': 'RETRY_CHECK',
                                'reason_text': '나무 API 잔고 조회에 실패했습니다. 기존 앱 장부는 변경하지 않았습니다.',
                                'thresholds': {
                                    'krw': float(policy.MICRO_THRESHOLD_KRW),
                                    'usd': float(policy.MICRO_THRESHOLD_USD),
                                },
                                'settlement_suggestions': [],
                            },
                        }
                    else:
                        checked_count += 1
                        record = policy.classify_balance_check(account, broker_data, holdings, assets_by_ticker)
                        if record['status'] != 'MATCHED':
                            mismatch_count += 1

                    check_id = self.repo.save_check(self.ctx, check_date, slot, pid, aid, observed_at, record)
                    results.append({'id': check_id, 'portfolio_id': pid, 'account_id': aid, **record})

            if error_count > 0 and checked_count == 0:
                run_status = 'FAILED'
            elif error_count > 0:
                run_status = 'PARTIAL'
            else:
                run_status = 'COMPLETED'
        except Exception:
            run_status = 'FAILED'
            log.warning('Broker balance check run failed; existing ledger retained', exc_info=False)
        finally:
            self.repo.finish_run(
                self.ctx,
                check_date,
                slot,
                run_status,
                checked_count=checked_count,
                mismatch_count=mismatch_count,
                error_count=error_count,
                finished_at=self.now(),
            )

        return {
            'check_date': check_date.isoformat(),
            'slot': slot,
            'trigger_type': trigger_type,
            'status': run_status,
            'checked_count': checked_count,
            'mismatch_count': mismatch_count,
            'error_count': error_count,
            'results': results,
        }

    def tick(self):
        now = self.now()
        today_kst = policy.moment_kst(now).date()
        done = self.repo.completed_slots(self.ctx, today_kst)
        slot = policy.due_slot(now, done)
        if slot is None:
            return None
        return self.run_once(slot, 'SCHEDULED')

    def read_status(self, portfolio_id=None):
        now = self.now()
        checks = self.repo.latest_checks(self.ctx, portfolio_id=portfolio_id)
        last_run = self.repo.latest_run(self.ctx)

        portfolios = self._target_portfolios(portfolio_id)
        accounts_by_key = {}
        holdings_by_pid = {}
        supported_count = 0
        for pid in portfolios:
            accs = self.read_accounts(portfolio_id=pid) or []
            for a in accs:
                accounts_by_key[(pid, str(a['id']))] = a
                if policy.is_supported_account(a):
                    supported_count += 1
            holdings_by_pid[pid] = self.read_holdings(portfolio_id=pid) or []

        items = []
        active_items = []
        for row in checks:
            pid = str(row['portfolio_id'])
            aid = str(row['account_id'])
            acc = accounts_by_key.get((pid, aid))
            if not acc:
                continue
            live = policy.evaluate_live_status(row, acc, holdings_by_pid.get(pid, []))
            enriched = {
                **row,
                'account_alias': acc.get('account_alias') or row.get('summary', {}).get('account_alias', ''),
                'account_type': acc.get('account_type') or row.get('summary', {}).get('account_type', ''),
                **live,
            }
            items.append(enriched)
            if enriched['active']:
                active_items.append(enriched)

        return {
            'portfolio_id': str(portfolio_id) if portfolio_id else None,
            'supported_account_count': supported_count,
            'active_mismatch_count': len(active_items),
            'active_items': active_items,
            'items': items,
            'last_run': last_run,
            'schedule': {
                'enabled': enabled(),
                'slots': [name for name, _, _ in policy.CHECK_SLOTS],
                'timezone': 'Asia/Seoul',
                'next_check_at': policy.next_check_at(now),
                'thresholds': {
                    'krw': float(policy.MICRO_THRESHOLD_KRW),
                    'usd': float(policy.MICRO_THRESHOLD_USD),
                },
            },
        }


def run_manual_check(*, portfolio_id=None, account_id=None, watcher=None, cooldown=MANUAL_COOLDOWN_SECONDS):
    global _last_manual_run_monotonic
    now_mono = time.monotonic()
    with _manual_lock:
        remaining = cooldown - (now_mono - _last_manual_run_monotonic)
        if _last_manual_run_monotonic > 0 and remaining > 0:
            raise ValueError(f'나무 API 연속 조회 보호 중입니다. {int(remaining) + 1}초 후 다시 시도해주세요.')
        _last_manual_run_monotonic = now_mono

    worker = watcher or BrokerBalanceWatcher()
    slot = f'MANUAL:{worker.ctx.new_id()[:8]}'
    run_result = worker.run_once(slot, 'MANUAL', portfolio_id=portfolio_id, account_id=account_id)
    status_payload = worker.read_status(portfolio_id=portfolio_id)
    return {
        'run': run_result,
        **status_payload,
    }


def reset_manual_cooldown():
    """Helper for isolated tests."""
    global _last_manual_run_monotonic
    with _manual_lock:
        _last_manual_run_monotonic = 0.0


def start_scheduler():
    stop = threading.Event()
    if not enabled():
        return stop, None
    worker = BrokerBalanceWatcher()

    def loop():
        while not stop.is_set():
            try:
                worker.tick()
            except Exception:
                log.warning('Broker balance check deferred; existing ledger retained', exc_info=False)
            stop.wait(30)

    thread = threading.Thread(target=loop, name='broker-balance-check', daemon=True)
    thread.start()
    return stop, thread
