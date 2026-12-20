"""Read-only observation repository for periodic NH broker balance checks.

Writes only to portfolio_analytics.broker_balance_runs and broker_balance_checks.
Never modifies accounts, holdings, trades, or performance tables.
"""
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


def _normalize_check(row):
    item = dict(row)
    item['check_date'] = str(item['check_date']) if item.get('check_date') is not None else None
    for ts_key in ('checked_at', 'dismissed_at'):
        val = item.get(ts_key)
        item[ts_key] = val.isoformat() if hasattr(val, 'isoformat') else val
    for num_key in ('book_krw', 'broker_krw', 'delta_krw', 'book_usd', 'broker_usd', 'delta_usd'):
        val = item.get(num_key)
        item[num_key] = float(val) if val is not None else None
    item['holding_mismatches'] = _parse_json(item.get('holding_mismatches'), [])
    item['summary'] = _parse_json(item.get('summary'), {})
    return item


def _normalize_run(row):
    if not row:
        return None
    item = dict(row)
    item['check_date'] = str(item['check_date']) if item.get('check_date') is not None else None
    for ts_key in ('started_at', 'finished_at'):
        val = item.get(ts_key)
        item[ts_key] = val.isoformat() if hasattr(val, 'isoformat') else val
    return item


def completed_slots(ctx, check_date):
    with ctx.connect() as conn, conn.cursor(cursor_factory=RealDictCursor) as c:
        c.execute(
            '''SELECT slot FROM portfolio_analytics.broker_balance_runs
               WHERE check_date=%s AND trigger_type='SCHEDULED' ''',
            (check_date,),
        )
        return {r['slot'] for r in c.fetchall()}


def claim_run(ctx, check_date, slot, trigger_type, now):
    with ctx.connect() as conn, conn.cursor() as c:
        c.execute(
            '''INSERT INTO portfolio_analytics.broker_balance_runs(
                   check_date, slot, trigger_type, status, started_at
               ) VALUES(%s, %s, %s, 'RUNNING', %s)
               ON CONFLICT(check_date, slot) DO NOTHING''',
            (check_date, slot, trigger_type, now),
        )
        claimed = c.rowcount == 1
        conn.commit()
        return claimed


def save_check(ctx, check_date, slot, portfolio_id, account_id, checked_at, result):
    ident = ctx.new_id()
    with ctx.connect() as conn, conn.cursor() as c:
        c.execute(
            '''INSERT INTO portfolio_analytics.broker_balance_checks(
                   id, check_date, slot, portfolio_id, account_id, checked_at, status,
                   book_krw, broker_krw, delta_krw, book_usd, broker_usd, delta_usd,
                   holding_mismatches, summary
               ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (
                ident,
                check_date,
                slot,
                str(portfolio_id),
                str(account_id),
                checked_at,
                result['status'],
                result.get('book_krw', 0),
                result.get('broker_krw'),
                result.get('delta_krw'),
                result.get('book_usd', 0),
                result.get('broker_usd'),
                result.get('delta_usd'),
                Json(result.get('holding_mismatches') or []),
                Json(result.get('summary') or {}),
            ),
        )
        conn.commit()
    return ident


def finish_run(ctx, check_date, slot, status, *, checked_count, mismatch_count, error_count, finished_at):
    with ctx.connect() as conn, conn.cursor() as c:
        c.execute(
            '''UPDATE portfolio_analytics.broker_balance_runs
               SET status=%s, finished_at=%s, checked_count=%s, mismatch_count=%s, error_count=%s
               WHERE check_date=%s AND slot=%s''',
            (status, finished_at, checked_count, mismatch_count, error_count, check_date, slot),
        )
        conn.commit()


def latest_checks(ctx, portfolio_id=None):
    """Return the latest observation row for each account (optionally scoped to one portfolio)."""
    with ctx.connect() as conn, conn.cursor(cursor_factory=RealDictCursor) as c:
        if portfolio_id:
            c.execute(
                '''SELECT * FROM portfolio_analytics.broker_balance_checks
                   WHERE portfolio_id=%s
                   ORDER BY checked_at DESC, id DESC''',
                (str(portfolio_id),),
            )
        else:
            c.execute(
                '''SELECT * FROM portfolio_analytics.broker_balance_checks
                   ORDER BY checked_at DESC, id DESC'''
            )
        rows = c.fetchall()
    seen = set()
    latest = []
    for row in rows:
        key = (str(row['portfolio_id']), str(row['account_id']))
        if key in seen:
            continue
        seen.add(key)
        latest.append(_normalize_check(row))
    return latest


def latest_run(ctx):
    with ctx.connect() as conn, conn.cursor(cursor_factory=RealDictCursor) as c:
        c.execute(
            '''SELECT * FROM portfolio_analytics.broker_balance_runs
               ORDER BY started_at DESC LIMIT 1'''
        )
        return _normalize_run(c.fetchone())


def dismiss_check(ctx, check_id, now):
    with ctx.connect() as conn, conn.cursor() as c:
        c.execute(
            '''UPDATE portfolio_analytics.broker_balance_checks
               SET dismissed_at=%s
               WHERE id=%s AND dismissed_at IS NULL''',
            (now, str(check_id)),
        )
        updated = c.rowcount == 1
        conn.commit()
        return updated
