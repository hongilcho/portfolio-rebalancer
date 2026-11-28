"""Isolated synthetic PostgreSQL verification and optional full-app review.

REALIZED_QA_PG_BIN must point to already installed PostgreSQL binaries.
No production configuration, restored backups or broker/network requests.
Use --serve for a loopback-only review API (password: local-review).
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import verify_realized_postgres as qa

qa.PORT = 55455
qa.DB = 'allocation_synthetic'
qa.settings.update(port=qa.PORT, dbname=qa.DB)
qa.RUN = ROOT / 'backups/local_validation' / ('allocation_' + qa.uuid.uuid4().hex)
os.environ.update(APP_PASSWORD='local-review', APP_SESSION_SECRET='synthetic-allocation-review-secret-2026-only',
                  APP_ALLOWED_ORIGINS='http://127.0.0.1:5214,http://localhost:5214')
from psycopg2.extras import Json
from data import data_manager as dm
from data.repositories import allocations, plans, investments
from logic.asset_allocation import GROUPS
from logic.group_rebalance import calculate

dm.get_connection = qa.Connection
FX = 1350
PRICES = dict(vt=200000, nasdaq=20000, dividend=10000, csi=10000, chinah=10000,
              ten=10000, thirty=10000, gold=100000, pdbc=80000, ordinary=10000)


def seed():
    qa.query("UPDATE portfolios SET name='미래 성장포트 · 로컬 합성' WHERE id='default'")
    qa.query("INSERT INTO portfolios(id,name) VALUES('other','일반투자 · 로컬 합성')")
    accounts = [('cma','CMA 자금 계좌','CMA',3000000,0,99),
                ('us','해외 ETF 계좌','종합매매',200000,300,4),
                ('isa','ISA','ISA',300000,0,2),('irp','IRP','IRP',200000,0,1),
                ('pension','연금저축','PENSION',100000,0,3),
                ('goldacc','금현물계좌','금현물',100000,0,5)]
    for aid, name, kind, cash, usd, priority in accounts:
        qa.query("""INSERT INTO accounts(id,account_no,account_alias,account_type,deposit_krw,
            deposit_usd,priority) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                 (aid,'QA-'+aid,name,kind,cash,usd,priority))
    qa.query("""INSERT INTO accounts(id,account_no,account_alias,account_type,portfolio_id,deposit_krw)
        VALUES('otheracc','QA-other','일반투자 계좌','종합매매','other',1000000)""")
    specs = [
        ('vt','뱅가드 세계 주식 ETF','VT','US',True,['us'],'equity',20,'us'),
        ('nasdaq','KODEX 미국나스닥100','QA-NAS','KR',True,['isa'],'equity',200,'isa'),
        ('dividend','TIGER 미국배당다우존스','QA-DIV','KR',True,['pension'],'equity',200,'pension'),
        ('csi','KODEX 차이나CSI300','QA-CSI','KR',True,['isa'],'equity',200,'isa'),
        ('chinah','KODEX 차이나H','QA-H','KR',True,['isa'],'equity',100,'isa'),
        ('ten','ACE 미국10년국채액티브','QA-10','KR',False,['irp','isa','pension'],'us10_open',300,'irp'),
        ('thirty','ACE 미국30년국채액티브','QA-30','KR',False,['irp','isa','pension'],'us30_open',100,'irp'),
        ('gold','KRX 금현물','M04020000','KR',False,['goldacc'],'gold',100,'goldacc'),
        ('pdbc','INVESCO 원자재 파생 ETF','PDBC','US',True,['us'],'gold',50,'us'),
    ]
    assignments = {}
    buys = {'equity':'vt','us10_open':'ten','us30_open':'thirty','gold':'gold'}
    for aid,name,ticker,market,risk,allowed,group,qty,acc in specs:
        qa.query("""INSERT INTO assets(id,name,ticker,market,target_weight,allowed_accounts,is_risk_asset)
            VALUES(%s,%s,%s,%s,10,%s,%s)""",(aid,name,ticker,market,json.dumps(allowed),int(risk)))
        avg = PRICES[aid]*0.9
        qa.query("""INSERT INTO holdings(id,account_id,asset_id,quantity,avg_price,original_avg_price,
            avg_price_usd,original_avg_price_usd,buy_fx_rate,first_buy_date)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'2026-10-05')""",
                 ('h-'+aid,acc,aid,qty,avg,avg,avg/FX if market=='US' else 0,
                  avg/FX if market=='US' else 0,FX if market=='US' else 0))
        qa.query("""INSERT INTO trade_history(id,trade_date,account_id,asset_id,trade_type,quantity,price,currency,exchange_rate)
            VALUES(%s,'2026-10-05',%s,%s,'INIT',%s,%s,%s,%s)""",
                 ('t-'+aid,acc,aid,qty,avg/FX if market=='US' else avg,'USD' if market=='US' else 'KRW',FX))
        assignments[aid]=dict(group_id=group,allow_buy=aid in buys.values(),
                              allow_sell=aid not in ('nasdaq','dividend','csi','chinah','pdbc'))
    qa.query("""INSERT INTO assets(id,name,ticker,market,target_weight,allowed_accounts,portfolio_id)
        VALUES('ordinary','일반투자 종목 · 합성','QA-OTHER','KR',100,'["otheracc"]','other')""")
    # Non-empty period history lets preservation checks cover real saved rows.
    qa.query("""INSERT INTO performance_tracking(portfolio_id,baseline_date,baseline_value,baseline_payload,close_started_on)
        VALUES('default','2026-10-05',34000000,%s,'2026-10-05')""",(Json({'synthetic':True}),))
    qa.query("""INSERT INTO performance_snapshots(portfolio_id,snapshot_date,value_krw,payload,record_kind,valuation_at)
        VALUES('default','2026-10-06',34100000,%s,'close','2026-10-06T07:00:00Z')""",(Json({'synthetic':True}),))
    return dict(version=2,include_cma_cash=False,
                groups=[dict(id=key,name=name,target_weight=weight,buy_asset_id=buys.get(key))
                        for key,name,weight in GROUPS],assignments=assignments)


def fingerprint():
    """All journal/history tables, portfolio metadata except the new policy."""
    tables = qa.query("""SELECT schemaname,tablename FROM pg_tables
        WHERE schemaname IN ('public','portfolio_execution','portfolio_analytics','portfolio_cma')
        AND tablename NOT IN ('rebalance_plans') ORDER BY 1,2""")
    result = {}
    for schema,table in tables:
        # Identifiers are catalog-sourced, quote rather than interpolate values.
        from psycopg2 import sql
        with qa.Connection() as conn,conn.cursor() as c:
            row = "to_jsonb(t)-'allocation_policy'" if table=='portfolios' else 'to_jsonb(t)'
            c.execute(sql.SQL("SELECT COALESCE(jsonb_agg(r ORDER BY r::text),'[]'::jsonb) FROM "
                              "(SELECT "+row+" AS r FROM {}.{} t) q").format(sql.Identifier(schema),sql.Identifier(table)))
            result[schema+'.'+table]=hashlib.sha256(json.dumps(c.fetchone()[0],sort_keys=True).encode()).hexdigest()
    return result


def offline_market():
    from backend.services import market_service
    from logic import dividend_fetcher, crypto_price_fetcher
    assets = dm.get_all_assets()
    rows = [dict(id=a['id'],name=a['name'],ticker=a['ticker'],market=a['market'],
                 price_krw=PRICES[a['id']],price_usd=PRICES[a['id']]/FX if a['market']=='US' else 0,
                 usd_krw=FX,source='로컬 합성 시세',is_deposit=False) for a in assets]
    market_service.usd_krw=FX
    market_service.price_data=rows
    snapshot=dict(prices=rows,usd_krw=FX,rate_source='로컬 합성 환율')
    market_service.get_prices=lambda **_: (rows,PRICES.copy())
    market_service.request_snapshot=lambda: snapshot
    market_service.current_snapshot=lambda: snapshot
    market_service.request_status=lambda: dict(stale=False,refreshing=False,refresh_failed=False,updated_at=datetime.now(timezone.utc).isoformat())
    dividend_fetcher.fetch_dividend_history=lambda *_,**__: []
    crypto_price_fetcher.get_crypto_prices=lambda **_: {}
    return snapshot


def verify(policy):
    checks=[]
    def passed(label):
        checks.append(label)
        print('PASS:',label,flush=True)
    before=fingerprint()
    qa.schema.init_db(qa.ctx)
    assert fingerprint()==before
    passed('repeated additive schema initialization preserves financial and period rows')
    saved=allocations.save(qa.ctx,'default',policy,0)
    assert saved['revision']==1 and fingerprint()==before
    passed('group settings save changes only allocation policy')
    for candidate,revision in [(policy,0),({**policy,'assignments':{**policy['assignments'],
                                   'ordinary':dict(group_id='equity',allow_buy=False,allow_sell=False)}},1)]:
        try: allocations.save(qa.ctx,'default',candidate,revision)
        except ValueError: pass
        else: raise AssertionError('invalid/stale policy accepted')
    assert dm.get_portfolio('default')['allocation_policy']==saved
    assert fingerprint()==before
    passed('stale revisions and cross-portfolio asset assignments roll back')
    batch=dm.get_rebalance_batch_data('default')
    result=calculate(saved,batch['assets'],batch['accounts'],batch['holdings'],PRICES,FX,'NEW_CASH',6000000)
    assert all(t['asset_id'] not in ('pdbc','nasdaq','dividend','csi','chinah') for t in result['trade_plan'])
    payload=dict(name='미래 성장포트 합성 투자',scenario='NEW_CASH',new_cash_krw=6000000,
                 drift_threshold=5,trade_plan=result['trade_plan'],transfer_plan=result['transfer_plan'],
                 allocation_snapshot=saved)
    ident=plans.save(qa.ctx,'default',payload['name'],payload)
    setup=dict(plan_id=ident,representative_account_id='cma',additional_cash_krw=6000000,
               usd_krw=FX,price_buffer_percent=1,fx_buffer_percent=1,
               source_limits={a['id']:max(0,a['deposit_krw']) for a in batch['accounts']
                              if a['account_type'] not in ('ISA','IRP','PENSION')})
    preview=investments.prepare(qa.ctx,'default',setup)
    assert preview['steps'] and any(s['kind']=='BUY' and s['asset_id']=='vt' for s in preview['steps'])
    assert fingerprint()==before
    passed('actual saved plan and investment preparation share group rules without journal writes')
    bad=deepcopy(payload)
    bad['trade_plan']=[dict(account_id='us',asset_id='pdbc',type='BUY',qty=1,price=80000,total_krw=80000)]
    try:plans.save(qa.ctx,'default','blocked',bad)
    except ValueError:pass
    else:raise AssertionError('protected recommendation accepted')
    allocations.save(qa.ctx,'default',saved,1)
    try:investments.prepare(qa.ctx,'default',setup)
    except ValueError:pass
    else:raise AssertionError('stale investment plan accepted')
    assert fingerprint()==before
    passed('protected plans and starting with outdated policy are blocked; old plans retained')
    return checks


def verify_http():
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.security import issue_session
    client=TestClient(app)
    headers={'Authorization':'Bearer '+issue_session()['access_token']}
    before=fingerprint()
    unauthorized=client.get('/api/dashboard/bundle')
    assert unauthorized.status_code==401
    bundle=client.get('/api/dashboard/bundle',headers=headers).raise_for_status().json()
    assert bundle['dashboard']['allocation']['mode']=='GROUPS'
    assert sum(g['target_weight_pct'] for g in bundle['dashboard']['allocation']['groups'])==100
    calc=client.post('/api/rebalance/calculate',headers=headers,json=dict(portfolio_id='default',scenario='NEW_CASH',new_cash_krw=6000000))
    calc.raise_for_status()
    assert calc.json()['allocation_snapshot']['revision']==2
    other=client.get('/api/dashboard/bundle?portfolio_id=other',headers=headers).raise_for_status().json()
    assert not other['dashboard'].get('allocation')
    assert fingerprint()==before
    print('PASS: authenticated real API / group calculation / legacy portfolio / no financial writes',flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--serve',action='store_true')
    parser.add_argument('--pg-port',type=int,default=55455,choices=[55455,55458])
    args=parser.parse_args()
    qa.PORT=args.pg_port
    qa.settings['port']=qa.PORT
    with socket.socket() as s:
        assert s.connect_ex(('127.0.0.1',qa.PORT))!=0,'Synthetic database port is occupied'
    qa.RUN.mkdir(parents=True)
    cluster=qa.RUN/'cluster'
    pw=qa.RUN/'password'
    pw.write_text(qa.settings['password'],encoding='ascii')
    env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    started=False
    try:
        with (qa.RUN/'init.log').open('wb') as out:
            subprocess.run([str(qa.BIN/'initdb.exe'),'-D',str(cluster),'-U',qa.settings['user'],
                            '-A','scram-sha-256','--pwfile',str(pw),'--encoding=UTF8','--locale=C'],
                           env=env,stdout=out,stderr=out,check=True,creationflags=flags)
        pw.unlink()
        subprocess.run([str(qa.BIN/'pg_ctl.exe'),'-D',str(cluster),'-l',str(qa.RUN/'server.log'),
                        '-o',f'-h 127.0.0.1 -p {qa.PORT}','-w','start'],env=env,check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
        started=True
        admin=qa.guarded(**{**qa.settings,'dbname':'postgres'})
        try:
            admin.autocommit=True
            with admin.cursor() as c:
                c.execute('CREATE DATABASE '+qa.DB)
                for role in ('anon','authenticated','service_role'):
                    c.execute('CREATE ROLE '+role+' NOLOGIN')
        finally:admin.close()
        qa.schema.init_db(qa.ctx)
        policy=seed()
        offline_market()
        # Disable only background jobs for this loopback synthetic review harness.
        from backend.main import app
        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def local_lifespan(_app):yield
        app.router.lifespan_context=local_lifespan
        checks=verify(policy)
        verify_http()
        report=dict(status='passed',checks=checks,external_calls=0,production_access=0,
                    protected_financial_and_period_data='unchanged',database='loopback synthetic only')
        (qa.RUN/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print('REPORT:',qa.RUN/'report.json',flush=True)
        if args.serve:
            import uvicorn
            print('SYNTHETIC REVIEW API: http://127.0.0.1:8766 | password local-review',flush=True)
            uvicorn.run(app,host='127.0.0.1',port=8766,access_log=False)
    finally:
        if pw.exists():pw.unlink()
        if started:
            subprocess.run([str(qa.BIN/'pg_ctl.exe'),'-D',str(cluster),'-m','fast','-w','stop'],
                           env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)


if __name__=='__main__':main()
