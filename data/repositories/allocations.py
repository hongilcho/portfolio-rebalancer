"""Allocation configuration is isolated from financial journals."""
from datetime import datetime, timezone
from psycopg2.extras import Json, RealDictCursor
from logic.asset_allocation import validate


def save(db, pid, policy, expected_revision):
    conn = db.connect()
    try:
        c = conn.cursor(cursor_factory=RealDictCursor)
        c.execute('SELECT allocation_policy FROM portfolios WHERE id=%s FOR UPDATE', (pid,))
        current = c.fetchone()
        if not current:
            raise ValueError('포트폴리오를 찾을 수 없습니다.')
        old = current['allocation_policy'] or {}
        if old.get('revision', 0) != expected_revision:
            raise ValueError('다른 곳에서 설정이 변경됐습니다. 최신 설정을 다시 확인해주세요.')
        c.execute('SELECT * FROM assets WHERE portfolio_id=%s ORDER BY id', (pid,))
        assets = c.fetchall()
        c.execute('SELECT * FROM accounts WHERE portfolio_id=%s ORDER BY id', (pid,))
        accounts = c.fetchall()
        cleaned = validate(policy, assets, accounts)
        cleaned.update(revision=expected_revision+1, saved_at=datetime.now(timezone.utc).isoformat())
        c.execute('UPDATE portfolios SET allocation_policy=%s WHERE id=%s', (Json(cleaned), pid))
        conn.commit()
        db.invalidate()
        return cleaned
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
