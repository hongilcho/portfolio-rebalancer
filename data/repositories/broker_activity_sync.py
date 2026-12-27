"""Read-only ledger snapshot & dismissal storage for Namuh transaction discovery.

Writes ONLY to portfolio_analytics.broker_sync_dismissals when the user
explicitly dismisses/restores a discovered broker candidate.
Never modifies public financial tables (accounts, holdings, trades, flows).
"""
from datetime import date, timedelta
import json
from psycopg2.extras import Json, RealDictCursor


def _parse_json(value, default):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _normalize_dismissal(row):
    item = dict(row)
    item['event_date'] = str(item['event_date']) if item.get('event_date') is not None else None
    val = item.get('dismissed_at')
    item['dismissed_at'] = val.isoformat() if hasattr(val, 'isoformat') else val
    item['summary'] = _parse_json(item.get('summary'), {})
    return item


def list_dismissed(ctx, portfolio_id=None, start_date=None):
    clauses = []
    params = []
    if portfolio_id and portfolio_id != 'all':
        clauses.append('portfolio_id=%s')
        params.append(str(portfolio_id))
    if start_date:
        clauses.append('event_date>=%s')
        params.append(start_date)
    where_sql = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    with ctx.connect() as conn, conn.cursor(cursor_factory=RealDictCursor) as c:
        c.execute(
            f'''SELECT portfolio_id, account_id, fingerprint, event_date, kind, summary, dismissed_at
                FROM portfolio_analytics.broker_sync_dismissals
                {where_sql}
                ORDER BY event_date DESC, dismissed_at DESC''',
            tuple(params),
        )
        return [_normalize_dismissal(r) for r in c.fetchall()]


def dismiss_items(ctx, items, now):
    if not items:
        return 0
    count = 0
    with ctx.connect() as conn, conn.cursor() as c:
        for item in items:
            c.execute(
                '''INSERT INTO portfolio_analytics.broker_sync_dismissals(
                       portfolio_id, account_id, fingerprint, event_date, kind, summary, dismissed_at
                   ) VALUES(%s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT(portfolio_id, account_id, fingerprint)
                   DO UPDATE SET event_date=EXCLUDED.event_date,
                                 kind=EXCLUDED.kind,
                                 summary=EXCLUDED.summary,
                                 dismissed_at=EXCLUDED.dismissed_at''',
                (
                    str(item['portfolio_id']),
                    str(item['account_id']),
                    str(item['fingerprint']),
                    item['event_date'],
                    str(item['kind']),
                    Json(item.get('summary') or {}),
                    now,
                ),
            )
            count += 1
        conn.commit()
    return count


def restore_dismissed(ctx, portfolio_id, account_id, fingerprint):
    with ctx.connect() as conn, conn.cursor() as c:
        c.execute(
            '''DELETE FROM portfolio_analytics.broker_sync_dismissals
               WHERE portfolio_id=%s AND account_id=%s AND fingerprint=%s''',
            (str(portfolio_id), str(account_id), str(fingerprint)),
        )
        deleted = c.rowcount > 0
        conn.commit()
        return deleted


def read_discovery_snapshot(ctx, start_date: date, end_date: date):
    """Read accounts, assets, and recent ledger records in one read-only snapshot."""
    window_start = start_date - timedelta(days=7)
    window_end = end_date + timedelta(days=3)
    with ctx.connect() as conn, conn.cursor(cursor_factory=RealDictCursor) as c:
        c.execute('SELECT id, name, is_default FROM portfolios ORDER BY is_default DESC, id ASC')
        portfolios = [dict(r) for r in c.fetchall()]

        c.execute(
            '''SELECT a.id, a.portfolio_id, COALESCE(p.name, a.portfolio_id) AS portfolio_name,
                      a.account_no, a.account_alias, a.account_type,
                      a.deposit_krw, a.deposit_usd, a.fee_schedule, a.priority
               FROM accounts a
               LEFT JOIN portfolios p ON p.id = a.portfolio_id
               ORDER BY a.portfolio_id, a.priority, a.account_alias'''
        )
        accounts = [dict(r) for r in c.fetchall()]
        for acc in accounts:
            acc['deposit_krw'] = float(acc.get('deposit_krw') or 0.0)
            acc['deposit_usd'] = float(acc.get('deposit_usd') or 0.0)
            acc['fee_schedule'] = _parse_json(acc.get('fee_schedule'), {})

        c.execute(
            '''SELECT id, portfolio_id, name, ticker, market, allowed_accounts,
                      COALESCE(is_deposit, FALSE) AS is_deposit,
                      COALESCE(is_active, TRUE) AS is_active
               FROM assets'''
        )
        assets = [dict(r) for r in c.fetchall()]
        for ast in assets:
            ast['allowed_accounts'] = [str(x) for x in _parse_json(ast.get('allowed_accounts'), [])]

        c.execute(
            '''SELECT id, account_id, asset_id, trade_date, trade_type, currency,
                      quantity, price, exchange_rate, import_source, broker_order_no
               FROM trade_history
               WHERE trade_type <> 'INIT'
                 AND trade_date >= %s AND trade_date <= %s''',
            (window_start.isoformat(), window_end.isoformat()),
        )
        trades = [dict(r) for r in c.fetchall()]

        c.execute(
            '''SELECT id, portfolio_id, account_id, event_date, kind, fingerprint, payload
               FROM nh_notice_items
               WHERE reversed_at IS NULL
                 AND (kind = 'DIVIDEND' OR (event_date >= %s AND event_date <= %s))''',
            (window_start, window_end),
        )
        notices = []
        for r in c.fetchall():
            item = dict(r)
            item['event_date'] = str(item['event_date'])
            item['payload'] = _parse_json(item.get('payload'), {})
            notices.append(item)

        c.execute(
            '''SELECT f.id, f.portfolio_id, f.account_id, f.event_date,
                      f.amount_krw, f.currency, f.native_amount, f.notes,
                      EXISTS(
                          SELECT 1 FROM nh_notice_items n
                          WHERE n.performance_flow_id = f.id AND n.reversed_at IS NULL
                      ) AS cash_handled
               FROM performance_flows f
               WHERE NOT f.voided
                 AND f.event_date >= %s AND f.event_date <= %s''',
            (window_start, window_end),
        )
        flows = []
        for r in c.fetchall():
            item = dict(r)
            item['event_date'] = str(item['event_date'])
            item['amount_krw'] = float(item.get('amount_krw') or 0.0)
            flows.append(item)

        c.execute(
            '''SELECT id, account_id, event_date, kind, usd_amount, krw_amount, fx_rate
               FROM usd_cash_events
               WHERE reversed_at IS NULL
                 AND event_date >= %s AND event_date <= %s''',
            (window_start, window_end),
        )
        usd_events = []
        for r in c.fetchall():
            item = dict(r)
            item['event_date'] = str(item['event_date'])
            item['usd_amount'] = float(item.get('usd_amount') or 0.0)
            item['krw_amount'] = float(item.get('krw_amount') or 0.0)
            item['fx_rate'] = float(item.get('fx_rate') or 0.0)
            usd_events.append(item)

        c.execute('SELECT account_id, usd_balance, cost_krw, last_event_date FROM usd_cash_state')
        usd_states = {}
        for r in c.fetchall():
            usd_states[str(r['account_id'])] = {
                'account_id': str(r['account_id']),
                'usd_balance': float(r.get('usd_balance') or 0.0),
                'cost_krw': float(r.get('cost_krw') or 0.0),
                'last_event_date': str(r.get('last_event_date') or ''),
            }

        c.execute('SELECT portfolio_id, baseline_date FROM performance_tracking')
        trackings = {
            str(r['portfolio_id']): {'portfolio_id': str(r['portfolio_id']), 'baseline_date': str(r['baseline_date'])}
            for r in c.fetchall()
        }

        c.execute("SELECT key, data FROM market_cache WHERE key LIKE 'div_%'")
        dividend_cache = {}
        for r in c.fetchall():
            records = _parse_json(r.get('data'), [])
            if isinstance(records, list):
                dividend_cache[str(r['key'])] = records

        c.execute(
            '''SELECT portfolio_id, account_id, fingerprint, event_date, kind, summary, dismissed_at
               FROM portfolio_analytics.broker_sync_dismissals
               WHERE event_date >= %s''',
            (window_start,),
        )
        dismissals = [_normalize_dismissal(r) for r in c.fetchall()]

    try:
        fx_rate = float(ctx.exchange_rate() or 1380.0)
    except Exception:
        fx_rate = 1380.0

    return {
        'portfolios': portfolios,
        'accounts': accounts,
        'assets': assets,
        'trades': trades,
        'notices': notices,
        'flows': flows,
        'usd_events': usd_events,
        'usd_states': usd_states,
        'trackings': trackings,
        'dividend_cache': dividend_cache,
        'dismissals': dismissals,
        'exchange_rate': fx_rate,
    }
