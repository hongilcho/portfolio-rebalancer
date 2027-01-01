"""Pure KST annual and tax-deduction limit rollover helpers.

Never imports database, pandas, or network provider modules so valuation and
rebalancing calculators stay strictly pure and fast.
"""
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def current_kst_year(now: datetime | None = None) -> int:
    """Return the active calendar year in Korea Standard Time (Asia/Seoul)."""
    if now is None:
        return datetime.now(KST).year
    return now.astimezone(KST).year


def resolve_account_limit_usage(
    acc: dict,
    principal_val: float,
    current_year: int | None = None,
) -> dict:
    """Resolve current-year deposit usage and limit-exhausted state for an account.

    Legacy callers/fixtures that omit both ``last_updated_year`` and
    ``ledger_year_deposit_krw`` keep using cumulative ``principal_val`` so
    historical differential tests remain byte-for-byte compatible.
    """
    year_aware = ("last_updated_year" in acc) or ("ledger_year_deposit_krw" in acc)
    if not year_aware:
        return {
            "year_aware": False,
            "limit_year": None,
            "used_deposit_krw": float(principal_val),
            "manual_year_deposit_krw": 0.0,
            "ledger_year_deposit_krw": 0.0,
            "is_limit_exhausted": bool(acc.get("is_limit_exhausted", False)),
        }

    year = int(current_year) if current_year is not None else current_kst_year()
    stored_year = acc.get("last_updated_year")
    stale = stored_year is not None and int(stored_year) < year

    manual_raw = (
        acc["manual_year_deposit_krw"]
        if "manual_year_deposit_krw" in acc
        else acc.get("current_year_deposit", 0.0)
    )
    manual = 0.0 if stale else max(0.0, float(manual_raw or 0.0))
    ledger = max(0.0, float(acc.get("ledger_year_deposit_krw") or 0.0))
    exhausted = False if stale else bool(acc.get("is_limit_exhausted", False))
    used = max(0.0, manual + ledger)

    return {
        "year_aware": True,
        "limit_year": year,
        "used_deposit_krw": used,
        "manual_year_deposit_krw": manual,
        "ledger_year_deposit_krw": ledger,
        "is_limit_exhausted": exhausted,
    }


def normalize_account_year_fields(acc: dict, current_year: int | None = None) -> dict:
    """Attach normalized current-year limit fields without mutating minimal fixtures."""
    if not (("last_updated_year" in acc) or ("ledger_year_deposit_krw" in acc)):
        return acc
    usage = resolve_account_limit_usage(acc, 0.0, current_year=current_year)
    acc["manual_year_deposit_krw"] = usage["manual_year_deposit_krw"]
    acc["ledger_year_deposit_krw"] = usage["ledger_year_deposit_krw"]
    acc["current_year_deposit"] = usage["used_deposit_krw"]
    acc["is_limit_exhausted"] = usage["is_limit_exhausted"]
    acc["limit_year"] = usage["limit_year"]
    return acc
