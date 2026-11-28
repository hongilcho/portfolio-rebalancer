"""Private current-data review: READ ONLY production snapshot -> separate local DB.

Capture needs only the existing DB connection in the main checkout. Serve never
loads private configuration, connects remotely, calls providers or runs jobs.
All copied data, local credentials and generated review pages stay git-ignored.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
MAIN = Path(r'C:\Users\hammo\Documents\portfolio-rebalancer')
BIN = MAIN/'backups/local_validation/pgsql/bin'
BASE = ROOT/'backups/local_allocation_review'
SCHEMAS = ('public','portfolio_execution','portfolio_cma','portfolio_analytics','portfolio_security')
PORT = 55457
API_PORT = 8767
FRONT_PORT = 5214
FLAGS = getattr(subprocess,'CREATE_NO_WINDOW',0)
import psycopg2
from psycopg2 import sql
from psycopg2.extensions import parse_dsn


def private_json(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')


def local_settings(settings):
    if settings.get('host')!='127.0.0.1' or int(settings.get('port',0))!=PORT:
        raise RuntimeError('Unexpected local connection')
    if not re.fullmatch(r'allocation_review_[0-9]{8}_[0-9]{6}',settings.get('dbname','')):
        raise RuntimeError('Unexpected local database')
    return settings


def fingerprints(c,tables,ignore_policy=False):
    result={}
    for schema,table in tables:
        row = "to_jsonb(t)-'allocation_policy'" if ignore_policy and (schema,table)==('public','portfolios') else 'to_jsonb(t)'
        c.execute(sql.SQL('SELECT '+row+' FROM {}.{} t').format(sql.Identifier(schema),sql.Identifier(table)))
        rows=sorted(json.dumps(r[0],sort_keys=True,separators=(',',':'),default=str) for r in c.fetchall())
        result[schema+'.'+table]=dict(rows=len(rows),sha256=hashlib.sha256('\n'.join(rows).encode()).hexdigest())
    return result


def capture():
    for port in (PORT,API_PORT):
        with socket.socket() as check:
            if check.connect_ex(('127.0.0.1',port))==0:
                raise RuntimeError('Review port already occupied; existing review must be preserved')
    sys.path.insert(0,str(ROOT/'scripts'))
    import backup_database as backup
    backup.ROOT=MAIN
    from clone_local_rehearsal import pg_environment
    settings=backup.connection_settings()
    if settings.get('user')!='postgres.skeihahzseeyglvlprbe':
        raise RuntimeError('Unexpected source project')
    now=datetime.now(timezone.utc)
    run=BASE/now.strftime('%Y%m%dT%H%M%SZ')
    run.mkdir(parents=True,exist_ok=False)
    archive=run/'application.dump'
    metadata=dict(source_project='skeihahzseeyglvlprbe',source_read_only=True,captured_at_utc=now.isoformat())
    print('Capturing one READ ONLY snapshot; private values are not printed.',flush=True)
    with psycopg2.connect(**settings) as source:
        source.set_session(isolation_level='REPEATABLE READ',readonly=True)
        with source.cursor() as c:
            c.execute('SHOW transaction_read_only')
            if c.fetchone()[0]!='on':raise RuntimeError('Source is not READ ONLY')
            c.execute('SHOW server_version');metadata['source_version']=c.fetchone()[0]
            for setting in ('TimeZone','extra_float_digits','DateStyle'):
                c.execute('SHOW '+setting)
                metadata.setdefault('serialization',{})[setting]=c.fetchone()[0]
            c.execute("SELECT schemaname,tablename FROM pg_tables WHERE schemaname=ANY(%s) ORDER BY 1,2",(list(SCHEMAS),))
            tables=c.fetchall()
            if not {('public',t) for t in ('portfolios','accounts','assets','holdings','trade_history','performance_snapshots','market_cache')}.issubset(tables):
                raise RuntimeError('Required app tables missing')
            metadata['tables']=fingerprints(c,tables)
            metadata['financial_basis']=fingerprints(c,tables,True)
            c.execute('SELECT pg_export_snapshot()');snapshot=c.fetchone()[0]
            args=[str(BIN/'pg_dump.exe'),'--format=custom','--no-password','--no-owner','--no-privileges',
                  '--lock-wait-timeout=10s','--snapshot='+snapshot,'--file='+str(archive)]
            args += ['--schema='+schema for schema in SCHEMAS]
            with (run/'dump.log').open('wb') as log:
                subprocess.run(args,env=pg_environment(settings),stdout=log,stderr=log,check=True,timeout=180,creationflags=FLAGS)
        source.rollback()
    metadata['archive_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
    print('Source connection closed. Further changes are loopback-only.',flush=True)
    local=dict(host='127.0.0.1',port=PORT,dbname='allocation_review_'+now.strftime('%Y%m%d_%H%M%S'),
               user='allocation_review',password=secrets.token_urlsafe(32),passfile='NUL',
               sslmode='disable',connect_timeout=5,options='-c statement_timeout=60000 -c lock_timeout=10000')
    local_settings(local)
    cluster=run/'cluster'
    pw=run/'init-password'
    pw.write_text(local['password'],encoding='ascii')
    env={k:v for k,v in os.environ.items() if not k.startswith('PG')}
    started=False
    try:
        with (run/'init.log').open('wb') as log:
            subprocess.run([str(BIN/'initdb.exe'),'-D',str(cluster),'-U',local['user'],'-A','scram-sha-256',
                            '--pwfile',str(pw),'--encoding=UTF8','--locale=C'],env=env,stdout=log,stderr=log,
                           check=True,timeout=60,creationflags=FLAGS)
        pw.unlink()
        subprocess.run([str(BIN/'pg_ctl.exe'),'-D',str(cluster),'-l',str(run/'postgres.log'),
                        '-o',f'-h 127.0.0.1 -p {PORT}','-w','start'],env=env,stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,check=True,timeout=30,creationflags=FLAGS)
        started=True
        admin=psycopg2.connect(**{**local,'dbname':'postgres'})
        try:
            admin.autocommit=True
            with admin.cursor() as c:
                c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(local['dbname'])))
                for role in ('postgres','anon','authenticated','service_role','authenticator'):
                    c.execute(sql.SQL('CREATE ROLE {} NOLOGIN').format(sql.Identifier(role)))
        finally:admin.close()
        with psycopg2.connect(**local) as conn,conn.cursor() as c:
            c.execute('DROP SCHEMA public')
        with (run/'restore.log').open('wb') as log:
            subprocess.run([str(BIN/'pg_restore.exe'),'--no-password','--no-owner','--no-privileges','--exit-on-error',
                            '--single-transaction','--dbname='+local['dbname'],str(archive)],
                           env=pg_environment(local),stdout=log,stderr=log,check=True,timeout=180,creationflags=FLAGS)
        with psycopg2.connect(**local) as conn,conn.cursor() as c:
            for setting,value in metadata['serialization'].items():
                c.execute('SELECT set_config(%s,%s,true)',(setting,value))
            if fingerprints(c,tables)!=metadata['tables']:
                raise RuntimeError('Source and local copy differ')
        metadata.update(all_table_values_match=True,table_count=len(tables),local_only=True)
        private_json(run/'local.json',local)
        private_json(run/'metadata.json',metadata)
        private_json(BASE/'current.json',dict(directory=str(run)))
        print('COPY VERIFIED:',len(tables),'tables; all row fingerprints match.',flush=True)
        return run
    except Exception:
        if started:
            subprocess.run([str(BIN/'pg_ctl.exe'),'-D',str(cluster),'-m','fast','-w','stop'],
                           env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=FLAGS)
        raise
    finally:
        if pw.exists():pw.unlink()


def serve():
    run=Path(json.loads((BASE/'current.json').read_text(encoding='utf-8'))['directory']).resolve()
    if not run.is_relative_to(BASE.resolve()):raise RuntimeError('Invalid private review pointer')
    settings=local_settings(json.loads((run/'local.json').read_text(encoding='utf-8')))
    metadata=json.loads((run/'metadata.json').read_text(encoding='utf-8'))
    original_connect=psycopg2.connect
    for key in list(os.environ):
        if key.startswith(('PG','NAMUH_')) or key in ('SUPABASE_URL','SUPABASE_SESSION_URL'):
            os.environ.pop(key,None)
    os.environ.update(PORTFOLIO_LOAD_CONFIG_FILES='0',SUPABASE_URL='',SUPABASE_SESSION_URL='',
                      APP_PASSWORD='local-review',APP_SESSION_SECRET='local-current-allocation-review-secret-2026-only',
                      APP_ALLOWED_ORIGINS=f'http://127.0.0.1:{FRONT_PORT}',
                      NAMUH_APP_KEY='',NAMUH_APP_SECRET='',PERFORMANCE_CLOSE_SCHEDULER_ENABLED='0',
                      CMA_INTEREST_ENABLED='0',CMA_INTEREST_WRITES_ENABLED='0',CMA_DIAGNOSTICS_ENABLED='0',
                      PORTFOLIO_DB_SECURITY_ENABLED='0')
    def guarded(dsn=None,**kwargs):
        params=parse_dsn(dsn) if dsn else {}
        params.update(kwargs)
        local_settings(params)
        return original_connect(**params)
    psycopg2.connect=guarded
    def blocked(*_,**__):raise RuntimeError('External IO disabled in local current-data review')
    import requests
    from curl_cffi import requests as curl_requests
    requests.sessions.Session.request=blocked
    curl_requests.Session.request=blocked
    original_socket_connect=socket.socket.connect
    def local_socket(sock,address):
        if isinstance(address,tuple) and address[0] not in ('127.0.0.1','::1','localhost'):
            return blocked()
        return original_socket_connect(sock,address)
    socket.socket.connect=local_socket

    from data import data_manager as dm
    from data.repository_context import RepositoryContext
    from data.repositories import allocations
    from logic.asset_allocation import GROUPS, normalize
    import uuid
    class Connection:
        def __init__(self):self.raw=guarded(**settings)
        def __getattr__(self,name):return getattr(self.raw,name)
        def __enter__(self):return self
        def __exit__(self,*_):self.raw.close()
    dm.get_connection=Connection
    tables=[tuple(name.split('.')) for name in metadata['tables']]
    with Connection() as conn,conn.cursor() as c:
        c.execute("ALTER TABLE portfolios ADD COLUMN IF NOT EXISTS allocation_policy JSONB NOT NULL DEFAULT '{}'::jsonb")
        conn.commit()
        for setting,value in metadata['serialization'].items():
            c.execute('SELECT set_config(%s,%s,true)',(setting,value))
        if fingerprints(c,tables,True)!=metadata['financial_basis']:
            raise RuntimeError('Protected copied data changed before review setup')
    portfolios=dm.get_portfolios()
    targets=[p for p in portfolios if '미래성장' in re.sub(r'\s+','',p['name'])]
    if len(targets)!=1:raise RuntimeError('Select one future growth portfolio explicitly')
    target=targets[0]
    pid=target['id']
    assets=dm.get_all_assets(pid)
    assignments={}
    for a in assets:
        ticker=a['ticker'].upper()
        name=re.sub(r'\s+','',a['name'])
        group=None
        if ticker=='VT' or re.search('나스닥100|배당다우존스|CSI300|차이나H',name):group='equity'
        elif ticker=='PDBC':group='gold'
        elif ticker=='M04020000':group='gold'
        elif '미국10년국채' in name:group='us10_hedged' if re.search(r'\(H\)|환헤지',name) else 'us10_open'
        elif '미국30년국채' in name and not re.search(r'\(H\)|환헤지',name):group='us30_open'
        if group:
            protected=ticker=='PDBC' or (group=='equity' and ticker!='VT')
            assignments[a['id']]=dict(group_id=group,allow_buy=False,
                allow_sell=not protected and a.get('is_active') is not False and a.get('include_in_rebalance') is not False)
    groups=[]
    for key,name,weight in GROUPS:
        candidates=[a for a in assets if assignments.get(a['id'],{}).get('group_id')==key
                    and a.get('is_active') is not False and a.get('include_in_rebalance') is not False
                    and not a.get('is_deposit') and a['ticker'].upper()!='PDBC' and (key!='equity' or a['ticker'].upper()=='VT')]
        buy=candidates[0]['id'] if len(candidates)==1 and key not in ('us10_hedged','commodities') else None
        if buy:assignments[buy]['allow_buy']=True
        groups.append(dict(id=key,name=name,target_weight=weight,buy_asset_id=buy))
    policy=dict(version=2,include_cma_cash=False,groups=groups,assignments=assignments)

    from backend.services import market_service
    from logic import dividend_fetcher,crypto_price_fetcher
    with Connection() as conn,conn.cursor() as c:
        c.execute('SELECT key,data,updated_at FROM market_cache')
        caches={key:(data,updated) for key,data,updated in c.fetchall()}
    rows,price_at=caches.get('prices',(None,None))
    rates,rate_at=caches.get('exchange_rate',({},None))
    if not rows or not isinstance(rows,list):raise RuntimeError('No saved quote snapshot')
    fx=float(rates.get('usd_krw') or rows[0].get('usd_krw') or 0)
    if fx<=0:raise RuntimeError('No saved exchange rate')
    price_map={str(row['id']):float(row['price_krw']) for row in rows}
    for holding in dm.get_all_holdings(pid):
        if float(holding['quantity'])>0 and price_map.get(str(holding['asset_id']),0)<=0:
            raise RuntimeError('A held asset lacks a copied quote')
    status=dict(updated_at=price_at.isoformat(),stale=False,refreshing=False,refresh_failed=False)
    snapshot=dict(prices=rows,usd_krw=fx,rate_source='복사한 저장 환율 · 로컬 고정')
    market_service.usd_krw=fx
    market_service.price_data=rows
    market_service.rate_source=snapshot['rate_source']
    market_service.get_prices=lambda **_: (rows,price_map)
    market_service.request_snapshot=lambda: snapshot
    market_service.current_snapshot=lambda: snapshot
    market_service.request_status=lambda: status
    def copied_dividends(ticker,market):
        return caches.get(f'div_{market}_{ticker}',([],None))[0] or []
    dividend_fetcher.fetch_dividend_history=copied_dividends
    crypto_prices=caches.get('crypto',({},None))[0]
    crypto_price_fetcher.get_crypto_prices=lambda **_: crypto_prices
    crypto_price_fetcher.get_crypto_status=lambda: status
    from backend.main import app
    from backend.routers import crypto,portfolios as portfolios_router,dashboard
    for module in (crypto,portfolios_router):
        module.get_crypto_prices=lambda **_: crypto_prices
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def no_jobs(_app):yield
    app.router.lifespan_context=no_jobs
    before=dashboard.get_dashboard_bundle(pid)['dashboard']['kpi']
    ctx=RepositoryContext(Connection,lambda:str(uuid.uuid4()),dm.clear_all_caches)
    if not target.get('allocation_policy'):
        allocations.save(ctx,pid,policy,0)
    elif target['allocation_policy'].get('version')==1:
        allocations.save(ctx,pid,normalize(target['allocation_policy']),target['allocation_policy']['revision'])
    after=dashboard.get_dashboard_bundle(pid)['dashboard']
    if before!=after['kpi']:raise RuntimeError('Dashboard financial KPI changed with group policy')
    with Connection() as conn,conn.cursor() as c:
        for setting,value in metadata['serialization'].items():
            c.execute('SELECT set_config(%s,%s,true)',(setting,value))
        if fingerprints(c,tables,True)!=metadata['financial_basis']:
            raise RuntimeError('Protected copied journal/history changed')
    metadata.update(local_policy_applied=True,target_portfolio_id=pid,
                    journal_and_period_data_unchanged=True,kpi_unchanged=True,
                    quote_captured_at_utc=price_at.isoformat())
    private_json(run/'review-verification.json',metadata)
    from zoneinfo import ZoneInfo
    kst=ZoneInfo('Asia/Seoul')
    captured=datetime.fromisoformat(metadata['captured_at_utc']).astimezone(kst).strftime('%m/%d %H:%M')
    quotes=price_at.astimezone(kst).strftime('%m/%d %H:%M')
    note=f'로컬 검토용 복사본 · 장부 {captured} / 저장 시세 {quotes} · 모든 시험 입력은 로컬에만 저장됩니다.'
    page=ROOT/'frontend/dev/asset-allocation-current/index.html'
    page.parent.mkdir(parents=True,exist_ok=True)
    page.write_text('<!doctype html><html lang="ko"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>실제 포트폴리오 로컬 검토</title></head><body>'
        '<aside role="status" style="padding:12px 16px;background:#1e3a5f;color:white;font:14px sans-serif;line-height:1.5">'+html.escape(note)+'</aside><div id="root"></div>'
        '<script type="module">localStorage.setItem("active_portfolio_id",'+json.dumps(pid)+');'
        'for(const key of Object.keys(sessionStorage)){if(key.startsWith("portfolio_dashboard_v2_")||key.startsWith("portfolio_overview_v2_"))sessionStorage.removeItem(key);}'
        'await import("/src/main.jsx");</script></body></html>',encoding='utf-8')
    print('LOCAL REVIEW VERIFIED: copied financial rows, period history and dashboard KPI preserved.',flush=True)
    print('Review URL: http://127.0.0.1:5214/dev/asset-allocation-current/index.html',flush=True)
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=API_PORT,access_log=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--capture',action='store_true')
    parser.add_argument('--serve',action='store_true')
    args=parser.parse_args()
    try:
        if args.capture and not args.serve:capture()
        elif args.serve and not args.capture:serve()
        else:parser.error('Select capture or serve')
    except Exception as error:
        # Connection/restore exceptions can contain private values; never echo.
        print('Review stopped safely:',type(error).__name__,flush=True)
        raise SystemExit(1)
