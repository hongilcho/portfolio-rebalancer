"""Private analytics & read-only broker balance check tables; public financial records are unchanged."""
def initialize(c):
    c.execute('CREATE SCHEMA IF NOT EXISTS portfolio_analytics')
    c.execute("""DO $$ BEGIN
      IF (SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='portfolio_analytics')<>current_user THEN
        RAISE EXCEPTION 'Analytics schema ownership differs';
      END IF;
    END $$""")
    c.execute('''CREATE TABLE IF NOT EXISTS portfolio_analytics.crypto_snapshots(
      snapshot_date DATE PRIMARY KEY,valuation_at TIMESTAMPTZ NOT NULL,
      payload JSONB NOT NULL,recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    c.execute('''CREATE TABLE IF NOT EXISTS portfolio_analytics.broker_balance_runs(
      check_date DATE NOT NULL,
      slot TEXT NOT NULL,
      trigger_type TEXT NOT NULL,
      status TEXT NOT NULL,
      started_at TIMESTAMPTZ NOT NULL,
      finished_at TIMESTAMPTZ,
      checked_count INTEGER NOT NULL DEFAULT 0,
      mismatch_count INTEGER NOT NULL DEFAULT 0,
      error_count INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY(check_date, slot))''')
    c.execute('''CREATE TABLE IF NOT EXISTS portfolio_analytics.broker_balance_checks(
      id TEXT PRIMARY KEY,
      check_date DATE NOT NULL,
      slot TEXT NOT NULL,
      portfolio_id TEXT NOT NULL REFERENCES public.portfolios(id) ON DELETE CASCADE,
      account_id TEXT NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
      checked_at TIMESTAMPTZ NOT NULL,
      status TEXT NOT NULL,
      book_krw NUMERIC(28,8) NOT NULL DEFAULT 0,
      broker_krw NUMERIC(28,8),
      delta_krw NUMERIC(28,8),
      book_usd NUMERIC(28,8) NOT NULL DEFAULT 0,
      broker_usd NUMERIC(28,8),
      delta_usd NUMERIC(28,8),
      holding_mismatches JSONB NOT NULL DEFAULT '[]'::jsonb,
      summary JSONB NOT NULL DEFAULT '{}'::jsonb,
      dismissed_at TIMESTAMPTZ)''')
    c.execute('''CREATE INDEX IF NOT EXISTS idx_broker_balance_checks_scope
      ON portfolio_analytics.broker_balance_checks(portfolio_id, account_id, checked_at DESC)''')
    c.execute('''CREATE TABLE IF NOT EXISTS portfolio_analytics.broker_sync_dismissals(
      portfolio_id TEXT NOT NULL REFERENCES public.portfolios(id) ON DELETE CASCADE,
      account_id TEXT NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
      fingerprint TEXT NOT NULL,
      event_date DATE NOT NULL,
      kind TEXT NOT NULL,
      summary JSONB NOT NULL DEFAULT '{}'::jsonb,
      dismissed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(portfolio_id, account_id, fingerprint))''')
    c.execute('''CREATE INDEX IF NOT EXISTS idx_broker_sync_dismissals_date
      ON portfolio_analytics.broker_sync_dismissals(portfolio_id, event_date DESC)''')
    tables = ('crypto_snapshots', 'broker_balance_runs', 'broker_balance_checks', 'broker_sync_dismissals')
    for table in tables:
        c.execute(f"""DO $$ BEGIN
          IF (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='portfolio_analytics.{table}'::regclass)<>current_user THEN
            RAISE EXCEPTION 'Analytics table ownership differs';
          END IF;
        END $$""")
    c.execute('REVOKE ALL ON SCHEMA portfolio_analytics FROM PUBLIC')
    for table in tables:
        c.execute(f'REVOKE ALL ON portfolio_analytics.{table} FROM PUBLIC')
        c.execute(f'ALTER TABLE portfolio_analytics.{table} ENABLE ROW LEVEL SECURITY')
    c.execute("""DO $$ DECLARE r text; t text; BEGIN
      FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','service_role') LOOP
        EXECUTE format('REVOKE ALL ON SCHEMA portfolio_analytics FROM %I',r);
        FOREACH t IN ARRAY ARRAY['crypto_snapshots','broker_balance_runs','broker_balance_checks','broker_sync_dismissals'] LOOP
          EXECUTE format('REVOKE ALL ON portfolio_analytics.%I FROM %I',t,r);
        END LOOP;
      END LOOP;
    END $$""")
