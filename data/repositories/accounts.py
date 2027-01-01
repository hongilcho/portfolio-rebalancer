"""Account balances, limits and settings persistence."""
import psycopg2
from psycopg2.extras import RealDictCursor,Json
from logic.account_limits import current_kst_year
from logic.trading_fees import schedule
from data.repository_context import RepositoryContext

YEARLY_DEPOSITS_SUBQUERY = r"""
SELECT account_id, GREATEST(0.0, COALESCE(SUM(amt), 0.0))::double precision AS ledger_year_deposit_krw
FROM (
    SELECT account_id, amount_krw::double precision AS amt
    FROM performance_flows
    WHERE NOT voided
      AND currency = 'KRW'
      AND event_date >= make_date(EXTRACT(YEAR FROM (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul'))::int, 1, 1)
      AND event_date <= make_date(EXTRACT(YEAR FROM (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul'))::int, 12, 31)
    UNION ALL
    SELECT account_id,
           CASE WHEN kind = 'DEPOSIT' THEN (payload->>'krw_amount')::double precision
                ELSE -((payload->>'krw_amount')::double precision) END AS amt
    FROM nh_notice_items
    WHERE reversed_at IS NULL
      AND performance_flow_id IS NULL
      AND kind IN ('DEPOSIT', 'WITHDRAW')
      AND COALESCE(payload->>'krw_amount', '') ~ '^[0-9]+(\.[0-9]+)?$'
      AND event_date >= make_date(EXTRACT(YEAR FROM (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul'))::int, 1, 1)
      AND event_date <= make_date(EXTRACT(YEAR FROM (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul'))::int, 12, 31)
    UNION ALL
    SELECT CASE WHEN kind = 'WITHDRAW'
                THEN COALESCE(NULLIF(payload->>'destination_account_id', ''), NULLIF(payload->>'peer_account_id', ''))
                ELSE COALESCE(NULLIF(payload->>'source_account_id', ''), NULLIF(payload->>'peer_account_id', '')) END AS account_id,
           CASE WHEN kind = 'WITHDRAW' THEN (payload->>'krw_amount')::double precision
                ELSE -((payload->>'krw_amount')::double precision) END AS amt
    FROM nh_notice_items
    WHERE reversed_at IS NULL
      AND performance_flow_id IS NULL
      AND kind IN ('DEPOSIT', 'WITHDRAW')
      AND COALESCE(payload->>'external', 'true') = 'false'
      AND COALESCE(payload->>'cross_portfolio', 'false') = 'false'
      AND COALESCE(payload->>'krw_amount', '') ~ '^[0-9]+(\.[0-9]+)?$'
      AND event_date >= make_date(EXTRACT(YEAR FROM (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul'))::int, 1, 1)
      AND event_date <= make_date(EXTRACT(YEAR FROM (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul'))::int, 12, 31)
      AND CASE WHEN kind = 'WITHDRAW'
               THEN COALESCE(NULLIF(payload->>'destination_account_id', ''), NULLIF(payload->>'peer_account_id', ''))
               ELSE COALESCE(NULLIF(payload->>'source_account_id', ''), NULLIF(payload->>'peer_account_id', '')) END IS NOT NULL
) yflows
GROUP BY account_id
"""

def get_all_accounts(db: RepositoryContext, portfolio_id: str = None):
    conn = db.connect()
    try:
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        if portfolio_id:
            cursor.execute("SELECT * FROM accounts WHERE portfolio_id = %s ORDER BY account_alias ASC", (portfolio_id,))
        else:
            cursor.execute("SELECT * FROM accounts ORDER BY account_alias ASC")
        rows = cursor.fetchall()
        year = current_kst_year()
        result = []
        for r in rows:
            item = dict(r)
            if "last_updated_year" in item:
                stored_year = item.get("last_updated_year")
                if stored_year is not None and int(stored_year) < year:
                    item["is_limit_exhausted"] = False
                    item["current_year_deposit"] = 0.0
            result.append(item)
        return result
    finally:
        conn.close()


def add_account(
    db: RepositoryContext,
    account_no,
    account_alias,
    account_type,
    deposit_krw=0.0,
    deposit_usd=0.0,
    annual_limit=0.0,
    tax_limit=0.0,
    notes='',
    priority=99,
    limit_preference='ANNUAL',
    current_year_deposit=0.0,
    portfolio_id='default',
    fee_schedule=None,
):
    conn = db.connect()
    cursor = conn.cursor()
    new_id = db.new_id()
    target_pid = portfolio_id or "default"
    year = current_kst_year()
    try:
        cursor.execute('''
            INSERT INTO accounts (id, account_no, account_alias, account_type, deposit_krw, deposit_usd, annual_limit, tax_limit, notes, priority, limit_preference, current_year_deposit, last_updated_year, portfolio_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (new_id, account_no.strip(), account_alias.strip(), account_type, deposit_krw, deposit_usd, annual_limit, tax_limit, notes, priority, limit_preference, max(0.0, float(current_year_deposit or 0.0)), year, target_pid))
        if fee_schedule is not None:
            cursor.execute('UPDATE accounts SET fee_schedule=%s WHERE id=%s',(Json(schedule(fee_schedule)),new_id))
        conn.commit()
        return True, "계좌가 성공적으로 추가되었습니다."
    except psycopg2.IntegrityError:
        conn.rollback()
        return False, f"이미 존재하는 계좌번호입니다: {account_no}"
    except Exception as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()


def update_account(
    db: RepositoryContext,
    account_id,
    account_no,
    account_alias,
    account_type,
    deposit_krw,
    deposit_usd,
    annual_limit,
    tax_limit,
    notes='',
    priority=99,
    limit_preference='ANNUAL',
    current_year_deposit=None,
    fee_schedule=None,
):
    conn = db.connect()
    cursor = conn.cursor()
    year = current_kst_year()
    try:
        cursor.execute('SELECT deposit_krw,deposit_usd FROM accounts WHERE id=%s FOR UPDATE',(str(account_id),))
        current=cursor.fetchone()
        if not current:raise ValueError('계좌를 찾을 수 없습니다.')
        for supplied,old in zip((deposit_krw,deposit_usd),([current['deposit_krw'],current['deposit_usd']] if isinstance(current,dict) else current)):
            if supplied is not None and abs(float(supplied)-float(old or 0))>1e-6:
                raise ValueError('예수금은 5번 탭의 장부 정정 또는 입출금 기록으로 변경해주세요.')
        if current_year_deposit is None:
            cursor.execute('''
                UPDATE accounts
                SET account_no = %s, account_alias = %s, account_type = %s, annual_limit = %s, tax_limit = %s, notes = %s, priority = %s, limit_preference = %s,
                    current_year_deposit = CASE WHEN COALESCE(last_updated_year, 0) < %s THEN 0.0 ELSE current_year_deposit END,
                    is_limit_exhausted = CASE WHEN COALESCE(last_updated_year, 0) < %s THEN FALSE ELSE is_limit_exhausted END,
                    last_updated_year = %s
                WHERE id = %s
            ''', (account_no.strip(), account_alias.strip(), account_type, annual_limit, tax_limit, notes, priority, limit_preference, year, year, year, str(account_id)))
        else:
            cursor.execute('''
                UPDATE accounts
                SET account_no = %s, account_alias = %s, account_type = %s, annual_limit = %s, tax_limit = %s, notes = %s, priority = %s, limit_preference = %s,
                    current_year_deposit = %s,
                    is_limit_exhausted = CASE WHEN COALESCE(last_updated_year, 0) < %s THEN FALSE ELSE is_limit_exhausted END,
                    last_updated_year = %s
                WHERE id = %s
            ''', (account_no.strip(), account_alias.strip(), account_type, annual_limit, tax_limit, notes, priority, limit_preference, max(0.0, float(current_year_deposit)), year, year, str(account_id)))
        if fee_schedule is not None:
            cursor.execute('UPDATE accounts SET fee_schedule=%s WHERE id=%s',(Json(schedule(fee_schedule)),str(account_id)))
        conn.commit()
        return True, "계좌 정보가 성공적으로 수정되었습니다."
    except Exception as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()


def update_account_settings(
    db: RepositoryContext,
    account_id,
    priority,
    limit_preference,
    current_year_deposit,
):
    conn = db.connect()
    cursor = conn.cursor()
    year = current_kst_year()
    try:
        cursor.execute('''
            UPDATE accounts
            SET priority = %s, limit_preference = %s, current_year_deposit = %s,
                is_limit_exhausted = CASE WHEN COALESCE(last_updated_year, 0) < %s THEN FALSE ELSE is_limit_exhausted END,
                last_updated_year = %s
            WHERE id = %s
        ''', (priority, limit_preference, max(0.0, float(current_year_deposit or 0.0)), year, year, str(account_id)))
        conn.commit()
        return True, "계좌 상세 설정이 업데이트되었습니다."
    except Exception as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()


def update_account_limit_exhausted(db: RepositoryContext, account_id, is_exhausted: bool):
    conn = db.connect()
    cursor = conn.cursor()
    year = current_kst_year()
    try:
        cursor.execute('''
            UPDATE accounts
            SET is_limit_exhausted = %s,
                current_year_deposit = CASE WHEN COALESCE(last_updated_year, 0) < %s THEN 0.0 ELSE current_year_deposit END,
                last_updated_year = %s
            WHERE id = %s
        ''', (is_exhausted, year, year, str(account_id)))
        conn.commit()
        return True, "한도 소진 상태가 성공적으로 변경되었습니다."
    except Exception as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()


def update_account_priorities(db: RepositoryContext, priority_map):
    conn = db.connect()
    cursor = conn.cursor()
    try:
        for acc_id, prio in priority_map.items():
            cursor.execute("UPDATE accounts SET priority = %s WHERE id = %s", (prio, str(acc_id)))
        conn.commit()
        return True
    except Exception as e:
        conn.rollback()
        return False
    finally:
        conn.close()


def delete_account(db: RepositoryContext, account_id):
    conn = db.connect()
    cursor = conn.cursor()
    try:
        cursor.execute('SELECT portfolio_id FROM accounts WHERE id=%s',(str(account_id),))
        owner=cursor.fetchone()
        if not owner: raise ValueError('계좌를 찾을 수 없습니다.')
        pid=owner['portfolio_id'] if isinstance(owner,dict) else owner[0]
        cursor.execute('SELECT id FROM portfolios WHERE id=%s FOR UPDATE',(pid,))
        cursor.execute('SELECT deposit_krw,deposit_usd FROM accounts WHERE id=%s FOR UPDATE',(str(account_id),))
        cash=cursor.fetchone()
        values=(cash['deposit_krw'],cash['deposit_usd']) if isinstance(cash,dict) else cash
        if any(abs(float(v or 0))>1e-9 for v in values):
            raise ValueError('잔고가 있는 계좌는 삭제할 수 없습니다. 5번 탭에서 실제 잔고를 먼저 확인해주세요.')
        for table,column in (('holdings','account_id'),('trade_history','account_id'),
                             ('usd_cash_state','account_id'),('usd_cash_events','account_id'),
                             ('performance_flows','account_id'),('nh_notice_items','account_id'),
                             ('ledger_adjustments','account_id')):
            cursor.execute(f'SELECT 1 FROM {table} WHERE {column}=%s LIMIT 1',(str(account_id),))
            if cursor.fetchone(): raise ValueError('보유·거래·정정 이력이 있는 계좌는 삭제할 수 없습니다.')
        cursor.execute('DELETE FROM accounts WHERE id=%s',(str(account_id),))
        conn.commit()
        return True, "사용 이력이 없는 빈 계좌를 삭제했습니다."
    except Exception as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()
