"""Compatibility fallback read-only REST API (/api/readonly/*).

Uses the same PORTFOLIO_MCP_READONLY_TOKEN Bearer authentication and sanitized query service
as /mcp, allowing remote agents or scripts to query live portfolio summaries over plain HTTP GET.
"""
from fastapi import APIRouter, HTTPException, Query

from backend import readonly_service as svc

router = APIRouter(prefix="/api/readonly", tags=["Read-Only Remote API"])


@router.get("/summary")
def readonly_summary(force_refresh: bool = Query(default=False)):
    """One-shot family overview + all portfolios detail + crypto summary."""
    return svc.get_combined_summary_readonly(force_refresh=force_refresh)


@router.get("/overview")
def readonly_overview(
    include_crypto: bool = Query(default=True),
    force_refresh: bool = Query(default=False),
):
    """Family-wide consolidated net worth, asset classes, and portfolio comparison."""
    return svc.get_family_overview_readonly(include_crypto=include_crypto, force_refresh=force_refresh)


@router.get("/portfolios")
def readonly_portfolios():
    """List registered portfolios (sanitized)."""
    return svc.list_portfolios_readonly()


@router.get("/portfolios/{portfolio_ref}")
def readonly_portfolio_detail(
    portfolio_ref: str,
    force_refresh: bool = Query(default=False),
):
    """Detailed portfolio holdings, rebalance drift, deposit maturities, and tax limits."""
    try:
        return svc.get_portfolio_detail_readonly(portfolio_ref=portfolio_ref, force_refresh=force_refresh)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.get("/crypto")
def readonly_crypto(force_refresh: bool = Query(default=False)):
    """Upbit crypto holdings, live prices, and per-owner share breakdown."""
    return svc.get_crypto_readonly(force_refresh=force_refresh)


@router.get("/performance/{portfolio_ref}")
def readonly_performance(
    portfolio_ref: str,
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    daily_limit: int = Query(default=30, ge=1, le=120),
):
    """Closing-based period performance (TWR), dividend details, and realized gains summary."""
    try:
        return svc.get_performance_and_income_readonly(
            portfolio_ref=portfolio_ref,
            start_date=start_date,
            end_date=end_date,
            daily_limit=daily_limit,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
