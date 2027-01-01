"""Read-only sanitized portfolio query service shared by /mcp and /api/readonly/*.

Guarantees:
1. Strictly read-only: never invokes trade, deposit, adjustment, sync, or cache-mutation writes.
2. Sensitive identifier stripping: removes account_no and credential-like keys recursively and
   redacts account-number patterns in free text.
3. Compact, structured outputs designed for low memory (AWS Lightsail 1GB RAM / --workers 1)
   and clear AI agent consumption.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import math
import re
from typing import Any

from data.data_manager import get_portfolios
from backend.routers.plans import context as repo_context
from backend.routers.portfolios import get_all_portfolios_overview
from backend.routers.dashboard import get_dashboard_bundle
from backend.routers.crypto import get_crypto_summary
from backend.close_performance import schedule_info

KST = timezone(timedelta(hours=9))

SENSITIVE_KEYS = frozenset({
    "account_no",
    "act_no",
    "broker_account_no",
    "password",
    "app_password",
    "app_key",
    "app_secret",
    "namuh_app_key",
    "namuh_app_secret",
    "access_token",
    "session_secret",
    "app_session_secret",
    "client_secret",
    "supabase_url",
    "dsn",
    "raw_response",
    "raw_message",
    "message_text",
})

_ACCOUNT_NO_PATTERN = re.compile(r"\b\d{3}-\d{2,4}-\d{4,8}\b")


def _now_kst_iso() -> str:
    return datetime.now(timezone.utc).astimezone(KST).isoformat(timespec="seconds")


def _today_kst() -> date:
    return datetime.now(timezone.utc).astimezone(KST).date()


def sanitize_readonly_payload(obj: Any) -> Any:
    """Recursively strip sensitive keys and redact account-number patterns."""
    if obj is None or isinstance(obj, (bool, int)):
        return obj
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, str):
        return _ACCOUNT_NO_PATTERN.sub("[MASKED_ACCOUNT]", obj)
    if isinstance(obj, list):
        return [sanitize_readonly_payload(item) for item in obj]
    if isinstance(obj, tuple):
        return [sanitize_readonly_payload(item) for item in obj]
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            key_str = str(k)
            if key_str.lower() in SENSITIVE_KEYS:
                continue
            cleaned[key_str] = sanitize_readonly_payload(v)
        return cleaned
    return str(obj)


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def resolve_portfolio(portfolio_ref: str | None, portfolios: list[dict] | None = None) -> dict:
    """Resolve a portfolio by ID, exact name, normalized name, or unique keyword/alias."""
    items = portfolios if portfolios is not None else (get_portfolios() or [])
    if not items:
        raise LookupError("등록된 포트폴리오가 없습니다.")

    if not portfolio_ref or not str(portfolio_ref).strip():
        return next((p for p in items if p.get("is_default")), items[0])

    raw = str(portfolio_ref).strip()
    norm = _norm_text(raw)

    # 1. Exact ID match
    for p in items:
        if str(p.get("id")) == raw:
            return p
    # 2. Exact / normalized name match
    for p in items:
        if _norm_text(p.get("name", "")) == norm:
            return p
    # 3. Partial match in name or description (handles e.g. '유동성창고' -> '일반투자' or '미래성장')
    matches = [
        p for p in items
        if norm in _norm_text(p.get("name", "")) or norm in _norm_text(p.get("description", ""))
    ]
    if len(matches) == 1:
        return matches[0]
    # Friendly fallback alias for '유동성창고' -> '일반투자'
    if "유동성" in norm:
        gen = [p for p in items if "일반" in _norm_text(p.get("name", ""))]
        if len(gen) == 1:
            return gen[0]

    available = ", ".join(f"{p.get('name')}({p.get('id')})" for p in items)
    raise LookupError(f"포트폴리오 '{raw}'를 찾을 수 없습니다. 사용 가능: {available}")


def _compute_deposit_maturities(assets: list[dict], accounts_data: list[dict], today: date | None = None) -> list[dict]:
    """Compute held deposit maturities using the app's exact 365-day floored-tax policy (no account_no)."""
    ref_day = today or _today_kst()
    maturities = []
    for asset in assets or []:
        if not asset.get("is_deposit"):
            continue
        principal = float(asset.get("deposit_principal") or 0.0)
        if principal <= 0:
            continue
        aid = str(asset["id"])
        holder = next(
            (
                acc for acc in (accounts_data or [])
                if any(str(h.get("asset_id")) == aid and float(h.get("quantity") or 0) > 0 for h in (acc.get("holdings") or []))
            ),
            None,
        )
        start_str = str(asset.get("start_date") or "").strip()
        end_str = str(asset.get("maturity_date") or "").strip()
        rate = float(asset.get("interest_rate") or 0.0)
        tax = float(asset.get("tax_rate") if asset.get("tax_rate") is not None else 15.4)
        start_d = end_d = None
        try:
            if start_str:
                start_d = date.fromisoformat(start_str)
            if end_str:
                end_d = date.fromisoformat(end_str)
        except ValueError:
            pass

        valid = (
            start_d is not None
            and end_d is not None
            and end_d >= start_d
            and rate >= 0
            and 0 <= tax <= 100
        )
        expected_payout = None
        net_interest = None
        if valid:
            days = (end_d - start_d).days
            gross_interest = principal * (rate / 100.0) * (days / 365.0)
            tax_amt = math.floor(gross_interest * (tax / 100.0))
            net_interest = round(gross_interest - tax_amt)
            expected_payout = round(principal + gross_interest - tax_amt)

        days_left = (end_d - ref_day).days if end_d is not None else None
        maturities.append({
            "asset_id": aid,
            "name": asset.get("name", ""),
            "account_alias": (holder.get("account_alias") if holder else None) or "등록 예금",
            "start_date": start_str,
            "maturity_date": end_str,
            "days_left": days_left,
            "principal_krw": round(principal),
            "interest_rate_pct": rate,
            "tax_rate_pct": tax,
            "expected_net_interest_krw": net_interest,
            "expected_payout_krw": expected_payout,
        })
    maturities.sort(key=lambda x: (x["days_left"] if x["days_left"] is not None else 10**9, x["asset_id"]))
    return maturities


def _summarize_accounts_and_limits(accounts_data: list[dict]) -> list[dict]:
    """Summarize account balances, IRP risk %, and annual/tax-deduction limits without exposing account numbers."""
    rows = []
    for acc in accounts_data or []:
        annual_limit = float(acc.get("annual_limit") or 0.0)
        tax_limit = float(acc.get("tax_limit") or 0.0)
        deposited = float(
            acc.get("current_year_deposit")
            if acc.get("current_year_deposit") is not None
            else (acc.get("principal_val") or 0.0)
        )
        exhausted = bool(acc.get("is_limit_exhausted"))
        annual_rem = 0.0 if exhausted else max(0.0, annual_limit - deposited) if annual_limit > 0 else None
        tax_rem = 0.0 if exhausted else max(0.0, tax_limit - deposited) if tax_limit > 0 else None

        tax_limits = {
            "annual_limit_krw": round(annual_limit),
            "tax_deduction_limit_krw": round(tax_limit),
            "current_year_deposit_krw": round(deposited),
            "annual_limit_pct": round(float(acc.get("annual_limit_pct") or 0.0) * 100, 2) if annual_limit > 0 else None,
            "tax_limit_pct": round(float(acc.get("tax_limit_pct") or 0.0) * 100, 2) if tax_limit > 0 else None,
            "annual_remaining_krw": round(annual_rem) if annual_rem is not None else None,
            "tax_remaining_krw": round(tax_rem) if tax_rem is not None else None,
            "is_limit_exhausted": exhausted,
        }
        if acc.get("limit_year") is not None:
            tax_limits["limit_year"] = int(acc["limit_year"])

        item = {
            "account_id": str(acc.get("id") or acc.get("account_id") or ""),
            "account_alias": acc.get("account_alias", ""),
            "account_type": acc.get("account_type", ""),
            "deposit_krw": round(float(acc.get("deposit_krw") or 0.0)),
            "deposit_usd": round(float(acc.get("deposit_usd") or 0.0), 2),
            "total_deposit_krw": round(float(acc.get("total_deposit_krw") or 0.0)),
            "stock_eval_krw": round(float(acc.get("stock_eval") or 0.0)),
            "total_eval_krw": round(float(acc.get("total_val") or 0.0)),
            "profit_krw": round(float(acc.get("total_profit_krw") if acc.get("total_profit_krw") is not None else (acc.get("profit_krw") or 0.0))),
            "profit_pct": round(float(acc.get("total_profit_pct") if acc.get("total_profit_pct") is not None else (acc.get("profit_pct") or 0.0)), 2),
            "dividend_profit_krw": round(float(acc.get("dividend_profit_krw") or 0.0)),
            "risk_asset_pct": round(float(acc.get("risk_pct") or 0.0), 2),
            "tax_limits": tax_limits,
        }
        if acc.get("account_type") == "CMA" and acc.get("cma_interest_krw") is not None:
            item["cma_interest_krw"] = round(float(acc.get("cma_interest_krw") or 0.0))
        rows.append(item)
    return rows


def _summarize_rebalance_drift(dashboard: dict) -> dict:
    """Extract asset-group or asset-level target weight vs current weight drift summary."""
    allocation = dashboard.get("allocation")
    if allocation and allocation.get("mode") == "GROUPS":
        total_val = float(allocation.get("total_value") or 0.0)
        groups = []
        for g in allocation.get("groups") or []:
            eval_amt = float(g.get("eval_amount") or 0.0)
            target_pct = float(g.get("target_weight_pct") or 0.0)
            target_val = total_val * (target_pct / 100.0)
            members = [
                {
                    "asset_id": str(m.get("asset_id") or ""),
                    "name": m.get("name", ""),
                    "eval_krw": round(float(m.get("eval_amount") or 0.0)),
                    "allow_buy": bool(m.get("allow_buy")),
                    "allow_sell": bool(m.get("allow_sell")),
                }
                for m in (g.get("members") or [])
            ]
            groups.append({
                "group_id": g.get("group_id"),
                "name": g.get("name"),
                "target_weight_pct": round(target_pct, 2),
                "current_weight_pct": round(float(g.get("weight_pct") or 0.0), 2),
                "drift_pct": round(float(g.get("drift_pct") or 0.0), 2),
                "current_value_krw": round(eval_amt),
                "target_value_krw": round(target_val),
                "diff_krw": round(eval_amt - target_val),
                "members": members,
            })
        return {
            "mode": "GROUPS",
            "include_deposits": bool(allocation.get("include_deposits")),
            "include_cma_cash": bool(allocation.get("include_cma_cash")),
            "allocation_base_krw": round(total_val),
            "cash_value_krw": round(float(allocation.get("cash_value") or 0.0)),
            "excluded_deposit_krw": round(float(allocation.get("excluded_deposit_value") or 0.0)),
            "unassigned_value_krw": round(float(allocation.get("unassigned_value") or 0.0)),
            "groups": groups,
        }

    items = []
    for row in dashboard.get("stock_assets") or []:
        target = float(row.get("target_weight_pct") or 0.0)
        current = float(row.get("weight_pct") or 0.0)
        qty = float(row.get("quantity") or 0.0)
        if target <= 0 and qty <= 0 and not row.get("is_deposit"):
            continue
        items.append({
            "asset_id": str(row.get("asset_id") or ""),
            "name": row.get("name", ""),
            "ticker": row.get("ticker", ""),
            "market": row.get("market", ""),
            "is_deposit": bool(row.get("is_deposit")),
            "target_weight_pct": round(target, 2),
            "current_weight_pct": round(current, 2),
            "drift_pct": round(float(row.get("drift_pct") if row.get("drift_pct") is not None else (current - target)), 2),
            "eval_krw": round(float(row.get("eval_amount") or 0.0)),
        })
    return {
        "mode": "ASSETS",
        "items": items,
    }


def _summarize_dividends_by_account(accounts_data: list[dict]) -> list[dict]:
    """Extract per-account and per-holding dividend breakdown without exposing account_no."""
    rows = []
    for acc in accounts_data or []:
        holding_divs = []
        for h in acc.get("holdings") or []:
            div_krw = float(h.get("dividend_profit_krw") or 0.0)
            div_usd = float(h.get("dividend_profit_usd") or 0.0)
            if div_krw > 0 or div_usd > 0 or int(h.get("dividend_count") or 0) > 0:
                holding_divs.append({
                    "asset_id": str(h.get("asset_id") or ""),
                    "name": h.get("name") or h.get("asset_name") or "",
                    "ticker": h.get("ticker", ""),
                    "dividend_profit_krw": round(div_krw),
                    "dividend_profit_usd": round(div_usd, 2),
                    "dividend_count": int(h.get("dividend_count") or 0),
                    "first_buy_date": h.get("first_buy_date") or "",
                })
        total_div = float(acc.get("dividend_profit_krw") or 0.0)
        if total_div > 0 or holding_divs:
            rows.append({
                "account_alias": acc.get("account_alias", ""),
                "account_type": acc.get("account_type", ""),
                "total_dividend_profit_krw": round(total_div),
                "holdings": holding_divs,
            })
    return rows


def list_portfolios_readonly() -> dict:
    portfolios = get_portfolios() or []
    rows = []
    for p in portfolios:
        policy = p.get("allocation_policy") or {}
        rows.append({
            "id": str(p.get("id")),
            "name": p.get("name", ""),
            "description": p.get("description") or "",
            "is_default": bool(p.get("is_default")),
            "allocation_mode": "GROUPS" if policy.get("version") else "ASSETS",
        })
    return sanitize_readonly_payload({
        "as_of_kst": _now_kst_iso(),
        "count": len(rows),
        "portfolios": rows,
    })


def get_family_overview_readonly(include_crypto: bool = True, force_refresh: bool = False) -> dict:
    overview = get_all_portfolios_overview(include_crypto=include_crypto, force_refresh=force_refresh)
    return sanitize_readonly_payload({
        "as_of_kst": _now_kst_iso(),
        "include_crypto": include_crypto,
        "usd_krw": overview.get("usd_krw"),
        "rate_source": overview.get("rate_source"),
        "grand_total": overview.get("grand_total"),
        "portfolios": overview.get("portfolios"),
        "aggregated_assets": overview.get("aggregated_assets"),
        "crypto": overview.get("crypto"),
        "market_status": overview.get("market_status"),
    })


def get_portfolio_detail_readonly(portfolio_ref: str | None = None, force_refresh: bool = False) -> dict:
    target = resolve_portfolio(portfolio_ref)
    pid = str(target["id"])
    bundle = get_dashboard_bundle(portfolio_id=pid, force_refresh=force_refresh)
    dash = bundle.get("dashboard") or {}
    assets = bundle.get("assets") or []
    accounts_data = dash.get("accounts") or dash.get("account_summaries") or []

    holdings = []
    for row in dash.get("stock_assets") or []:
        qty = float(row.get("quantity") or 0.0)
        if not row.get("is_deposit") and qty <= 0:
            continue
        holdings.append({
            "asset_id": str(row.get("asset_id") or ""),
            "name": row.get("name", ""),
            "ticker": row.get("ticker", ""),
            "market": row.get("market", ""),
            "is_deposit": bool(row.get("is_deposit")),
            "is_risk_asset": bool(row.get("is_risk_asset")),
            "quantity": qty,
            "avg_price": row.get("avg_price"),
            "avg_price_usd": row.get("avg_price_usd"),
            "current_price": row.get("current_price"),
            "current_price_usd": row.get("current_price_usd"),
            "buy_amount_krw": round(float(row.get("buy_amount") or 0.0)),
            "eval_amount_krw": round(float(row.get("eval_amount") or 0.0)),
            "eval_profit_krw": round(float(row.get("eval_profit_krw") or 0.0)),
            "dividend_profit_krw": round(float(row.get("dividend_profit_krw") or 0.0)),
            "total_profit_krw": round(float(row.get("total_profit_krw") if row.get("total_profit_krw") is not None else (row.get("profit_krw") or 0.0))),
            "total_return_pct": round(float(row.get("total_profit_pct") if row.get("total_profit_pct") is not None else (row.get("profit_pct") or 0.0)), 2),
            "current_weight_pct": round(float(row.get("weight_pct") or 0.0), 2),
            "target_weight_pct": round(float(row.get("target_weight_pct") or 0.0), 2),
            "drift_pct": round(float(row.get("drift_pct") or 0.0), 2),
            "allocation_group_id": row.get("allocation_group_id"),
            "allocation_trade_status": row.get("allocation_trade_status"),
        })

    return sanitize_readonly_payload({
        "as_of_kst": _now_kst_iso(),
        "portfolio": {
            "id": pid,
            "name": target.get("name", ""),
            "description": target.get("description") or "",
            "allocation_mode": "GROUPS" if (target.get("allocation_policy") or {}).get("version") else "ASSETS",
        },
        "usd_krw": bundle.get("usd_krw"),
        "rate_source": bundle.get("rate_source"),
        "kpi": dash.get("kpi"),
        "realized_profit_summary": dash.get("realized_profit"),
        "cash_assets": dash.get("cash_assets"),
        "holdings": holdings,
        "rebalance_drift": _summarize_rebalance_drift(dash),
        "deposit_maturities": _compute_deposit_maturities(assets, accounts_data),
        "accounts_and_tax_limits": _summarize_accounts_and_limits(accounts_data),
        "market_status": dash.get("market_status"),
    })


def get_crypto_readonly(force_refresh: bool = False) -> dict:
    summary = get_crypto_summary(portfolio_id="default", include_portfolio=False, force_refresh=force_refresh)
    return sanitize_readonly_payload({
        "as_of_kst": _now_kst_iso(),
        "crypto": summary,
    })


def get_performance_and_income_readonly(
    portfolio_ref: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    daily_limit: int = 30,
) -> dict:
    from data.repositories import performance as perf_repo
    from data.repositories import realized as realized_repo

    target = resolve_portfolio(portfolio_ref)
    pid = str(target["id"])
    ctx = repo_context()

    parsed_start = date.fromisoformat(start_date) if start_date else None
    parsed_end = date.fromisoformat(end_date) if end_date else None
    if parsed_start and parsed_end and parsed_start > parsed_end:
        raise ValueError("조회 시작일·종료일을 확인해주세요.")

    perf = perf_repo.read(ctx, pid)
    try:
        close_sched = schedule_info()
    except Exception:
        close_sched = {"enabled": False}

    daily_rows = perf.get("daily_reports") or []
    clamped_limit = max(1, min(int(daily_limit or 30), 120))
    recent_daily = daily_rows[-clamped_limit:]

    realized = realized_repo.read(ctx, pid, start=parsed_start, end=parsed_end)

    # Extract account-level dividend summary from cached dashboard evaluation (read-only)
    bundle = get_dashboard_bundle(portfolio_id=pid, force_refresh=False)
    dash = bundle.get("dashboard") or {}
    accounts_data = dash.get("accounts") or dash.get("account_summaries") or []
    kpi = dash.get("kpi") or {}

    return sanitize_readonly_payload({
        "as_of_kst": _now_kst_iso(),
        "portfolio": {
            "id": pid,
            "name": target.get("name", ""),
        },
        "period_performance": {
            "tracking": perf.get("tracking"),
            "twr_method": perf.get("twr_method"),
            "reports": perf.get("reports") or [],
            "recent_daily_reports": recent_daily,
            "total_daily_count": len(daily_rows),
            "close_schedule": close_sched,
        },
        "dividends": {
            "total_dividend_profit_krw": round(float(kpi.get("total_dividend_profit") or kpi.get("dividend_profit") or 0.0)),
            "by_account": _summarize_dividends_by_account(accounts_data),
        },
        "realized_gains": {
            "summary": realized.get("summary"),
            "period_reports": realized.get("period_reports") or realized.get("reports") or [],
            "recent_items": (realized.get("items") or [])[:50],
            "total_item_count": len(realized.get("items") or []),
        },
    })


def get_combined_summary_readonly(force_refresh: bool = False) -> dict:
    """One-shot comprehensive read-only snapshot for fallback REST clients."""
    overview = get_family_overview_readonly(include_crypto=True, force_refresh=force_refresh)
    portfolios = get_portfolios() or []
    details = []
    for p in portfolios:
        detail = get_portfolio_detail_readonly(str(p["id"]), force_refresh=False)
        details.append({
            "portfolio": detail["portfolio"],
            "kpi": detail["kpi"],
            "realized_profit_summary": detail["realized_profit_summary"],
            "rebalance_drift": detail["rebalance_drift"],
            "deposit_maturities": detail["deposit_maturities"],
            "accounts_and_tax_limits": detail["accounts_and_tax_limits"],
            "holdings_count": len(detail["holdings"]),
            "holdings": detail["holdings"],
        })
    return sanitize_readonly_payload({
        "as_of_kst": _now_kst_iso(),
        "overview": overview,
        "portfolios_detail": details,
    })
