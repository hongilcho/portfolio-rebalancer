"""
FastAPI 애플리케이션 엔트리포인트 모듈
======================================
포트폴리오 리밸런서 백엔드 REST API 서버를 기동하고, 미들웨어 및 라우터를 등록합니다.

주요 아키텍처:
1. Lifespan 이벤트(프리워밍):
   - 서버 시작 시 시세·가상자산 및 보유 종목의 저장된 배당 캐시를 백그라운드에서 준비합니다.
2. W3C Server-Timing 미들웨어:
   - 모든 HTTP 응답 헤더에 실제 백엔드 처리 지연시간(ms)을 기록하여 프론트엔드 및 성능 모니터링 지원.
3. CORS 및 12개 도메인별 라우터 분기 등록.
"""

import os
import sys

import threading
from contextlib import asynccontextmanager

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import time
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from logic.refreshing_cache import MarketRefreshUnavailable
from data.data_manager import init_db, get_overview_batch_data
from backend.routers import forex, plans, performance, nh_notices, activity, ledger_adjustments, deposits, investments
from logic.dividend_fetcher import prepare_dividend_cache
from backend.services import market_service
from backend.close_performance import start_scheduler
from backend.cma_interest import start_scheduler as start_cma_scheduler
from backend.broker_balance_check import start_scheduler as start_broker_check_scheduler
from backend.routers import cma
from backend.routers import cma_diagnostics
from logic.crypto_price_fetcher import get_crypto_prices
from backend.security import ApiAuthenticationMiddleware, validate_settings, cors_origins
from backend.routers import auth, market, dashboard, accounts, assets, holdings, rebalance, trades, sync, crypto, portfolios, system
from backend.routers import mcp as mcp_router, readonly as readonly_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Imports and test collection must not connect to a database.
    validate_settings()
    init_db()
    # Market collection and dividend DB restoration run independently.
    def _background_warmup():
        try:
            market_service.warmup()
            get_crypto_prices()
        except Exception as e:
            print(f"Background warmup notice: {type(e).__name__}")

    threading.Thread(target=_background_warmup, daemon=True).start()
    def _background_dividend_warmup():
        try:
            prepare_dividend_cache(get_overview_batch_data())
        except Exception as e:
            print(f"Dividend cache warmup notice: {type(e).__name__}")

    threading.Thread(target=_background_dividend_warmup, daemon=True).start()
    stop, close_thread = start_scheduler()
    cma_stop, cma_thread = start_cma_scheduler()
    broker_stop, broker_thread = start_broker_check_scheduler()
    try:
        yield
    finally:
        stop.set()
        cma_stop.set()
        broker_stop.set()
        if broker_thread:
            broker_thread.join(timeout=1)
        if cma_thread:
            cma_thread.join(timeout=1)
        # Provider requests are bounded; DB leases survive a forced shutdown.
        if close_thread:
            close_thread.join(timeout=1)

app = FastAPI(
    title="Portfolio Rebalancer API",
    description="High-performance backend API for portfolio rebalancing and multi-account asset management",
    version="2.0.0",
    docs_url=None, redoc_url=None, openapi_url=None,
    lifespan=lifespan
)

@app.exception_handler(RequestValidationError)
async def validation_error(request, error):
    if request.url.path == "/api/auth/verify":
        return JSONResponse({"detail": "로그인 입력 형식이 올바르지 않습니다."}, status_code=422,
                            headers={"Cache-Control": "no-store"})
    return await request_validation_exception_handler(request, error)


@app.exception_handler(MarketRefreshUnavailable)
async def market_unavailable(request, error):
    return JSONResponse(status_code=503, content={
        "detail": "최신 시장 데이터 수집에 실패했습니다. 잠시 후 다시 시도해주세요."})

# Server-Timing Middleware (W3C standard header for performance measurement)
@app.middleware("http")
async def add_server_timing_header(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    duration_ms = round((time.time() - start_time) * 1000, 1)
    response.headers["Server-Timing"] = f"total;desc=\"Total Process Time\";dur={duration_ms}"
    return response

# Authentication covers every HTTP route, including future routers.
app.add_middleware(ApiAuthenticationMiddleware)

# CORS wraps authentication so approved browser preflights can complete.
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["Content-Type", "Authorization", "Accept", "Mcp-Protocol-Version", "Mcp-Session-Id"],
)

# Register Routers
app.include_router(auth.router)
app.include_router(market.router)
app.include_router(dashboard.router)
app.include_router(accounts.router)
app.include_router(assets.router)
app.include_router(holdings.router)
app.include_router(rebalance.router)
app.include_router(trades.router)
app.include_router(sync.router)
app.include_router(crypto.router)
app.include_router(portfolios.router)
app.include_router(system.router)
app.include_router(forex.router)
app.include_router(plans.router)
app.include_router(performance.router)
app.include_router(cma.router)
app.include_router(cma_diagnostics.router)
app.include_router(nh_notices.router)
app.include_router(activity.router)
app.include_router(ledger_adjustments.router)
app.include_router(deposits.router)
app.include_router(investments.router)
app.include_router(mcp_router.router)
app.include_router(readonly_router.router)

@app.get("/api/health")
def health_check():
    return {"status": "ok", "message": "Portfolio Rebalancer API is healthy"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)
