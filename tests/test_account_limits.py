"""Regression tests for KST annual tax-limit rollover and current-year deposit tracking."""
import subprocess
import sys
from unittest.mock import Mock

from backend.readonly_service import _summarize_accounts_and_limits
from data.repositories import accounts as accounts_repo
from data.repository_context import RepositoryContext
from logic.account_limits import (
    current_kst_year,
    normalize_account_year_fields,
    resolve_account_limit_usage,
)
from logic.dividend_calculator import calculate_holding_dividends
from logic.portfolio_valuation import calculate_portfolio_summary, index_valuation_inputs
from logic.rebalance_calculator import calculate_rebalancing_plan


def test_new_year_kst_auto_resets_exhausted_and_manual_deposit():
    acc = {
        "id": "1",
        "account_no": "SYNTH-ISA",
        "account_alias": "ISA",
        "account_type": "ISA",
        "deposit_krw": 0.0,
        "deposit_usd": 0.0,
        "annual_limit": 20000000.0,
        "tax_limit": 0.0,
        "current_year_deposit": 5000000.0,
        "ledger_year_deposit_krw": 0.0,
        "last_updated_year": 2026,
        "is_limit_exhausted": True,
    }
    usage = resolve_account_limit_usage(acc, principal_val=20000000.0, current_year=2027)
    assert usage == {
        "year_aware": True,
        "limit_year": 2027,
        "used_deposit_krw": 0.0,
        "manual_year_deposit_krw": 0.0,
        "ledger_year_deposit_krw": 0.0,
        "is_limit_exhausted": False,
    }

    normalized = normalize_account_year_fields(dict(acc), current_year=2027)
    assert normalized["is_limit_exhausted"] is False
    assert normalized["current_year_deposit"] == 0.0
    assert normalized["limit_year"] == 2027

    # Also verify portfolio_valuation uses normalized year-aware deposit instead of principal
    assets = [
        {"id": "a1", "name": "Test ETF", "ticker": "000000", "market": "KR", "target_weight": 100.0, "is_risk_asset": True},
    ]
    holdings = [
        {"account_id": "1", "asset_id": "a1", "quantity": 2000, "avg_price": 10000.0, "asset_name": "Test ETF", "ticker": "000000", "market": "KR"},
    ]
    inputs = index_valuation_inputs(holdings, [], [{"id": "a1", "price_krw": 10000.0, "price_usd": 0.0}])
    adjustments = {
        ("1", "a1"): calculate_holding_dividends(
            holdings[0], assets[0], 1400.0, account_type="ISA", trades=[], dividend_records=[]
        )
    }
    summary = calculate_portfolio_summary([normalized], assets, inputs, adjustments, {"a1": 10000.0}, 1400.0)
    out = summary["accounts"][0]
    assert out["principal_val"] == 20000000.0
    assert out["current_year_deposit"] == 0.0
    assert out["annual_limit_pct"] == 0.0
    assert out["is_limit_exhausted"] is False
    assert out["can_exhaust_limit"] is False
    assert out["limit_year"] == 2027


def test_current_year_combines_ledger_and_manual_deposits_for_valuation_and_rebalance():
    year = current_kst_year()
    acc = {
        "id": "isa1",
        "account_no": "SYNTH-ISA",
        "account_alias": "ISA",
        "account_type": "ISA",
        "priority": 1,
        "limit_preference": "ANNUAL",
        "deposit_krw": 0.0,
        "deposit_usd": 0.0,
        "annual_limit": 20000000.0,
        "tax_limit": 0.0,
        "current_year_deposit": 1000000.0,
        "ledger_year_deposit_krw": 2000000.0,
        "last_updated_year": year,
        "is_limit_exhausted": False,
    }
    assets = [
        {"id": "a1", "name": "Test ETF", "ticker": "000000", "market": "KR", "target_weight": 100.0, "allowed_accounts": ["isa1"], "is_risk_asset": True},
    ]
    # Cumulative principal is 25M (above 20M annual limit), but current-year usage is only 3M.
    holdings = [
        {"account_id": "isa1", "asset_id": "a1", "quantity": 2500, "avg_price": 10000.0, "asset_name": "Test ETF", "ticker": "000000", "market": "KR"},
    ]
    inputs = index_valuation_inputs(holdings, [], [{"id": "a1", "price_krw": 10000.0, "price_usd": 0.0}])
    adjustments = {
        ("isa1", "a1"): calculate_holding_dividends(
            holdings[0], assets[0], 1400.0, account_type="ISA", trades=[], dividend_records=[]
        )
    }
    summary = calculate_portfolio_summary([acc], assets, inputs, adjustments, {"a1": 10000.0}, 1400.0)
    out = summary["accounts"][0]
    assert out["principal_val"] == 25000000.0
    assert out["current_year_deposit"] == 3000000.0
    assert out["manual_year_deposit_krw"] == 1000000.0
    assert out["ledger_year_deposit_krw"] == 2000000.0
    assert out["annual_limit_pct"] == 0.15

    trade_plan, _transfers, _sim, success, _msg = calculate_rebalancing_plan(
        assets=assets,
        portfolio_assets={"a1": {"qty": 2500, "eval_amt_krw": 25000000.0}},
        accounts=[acc],
        holdings=holdings,
        price_map={"a1": 10000.0},
        total_krw_cash=0.0,
        usd_krw_rate=1400.0,
        scenario="NEW_CASH",
        new_cash_krw=17500000.0,
    )
    assert success is True
    buys = [t for t in trade_plan if t["account_id"] == "isa1" and t["type"] == "BUY"]
    assert buys and sum(t["qty"] for t in buys) == 1700


def test_stale_year_exhausted_irp_is_eligible_for_new_year_rebalance():
    prev_year = current_kst_year() - 1
    assets = [
        {"id": "1", "name": "ACE 미국10년국채", "ticker": "0085P0", "market": "KR", "target_weight": 50.0, "allowed_accounts": ["irp_1"], "is_risk_asset": 0},
        {"id": "2", "name": "KODEX 나스닥100", "ticker": "379810", "market": "KR", "target_weight": 50.0, "allowed_accounts": ["gen_1"], "is_risk_asset": 1},
    ]
    accounts = [
        {
            "id": "irp_1",
            "account_alias": "IRP",
            "account_type": "IRP",
            "deposit_krw": 0.0,
            "deposit_usd": 0.0,
            "tax_limit": 3000000.0,
            "annual_limit": 3000000.0,
            "priority": 1,
            "limit_preference": "ANNUAL",
            "is_limit_exhausted": True,
            "last_updated_year": prev_year,
            "ledger_year_deposit_krw": 0.0,
        },
        {
            "id": "gen_1",
            "account_alias": "일반계좌",
            "account_type": "종합매매",
            "deposit_krw": 0.0,
            "deposit_usd": 0.0,
            "tax_limit": 0.0,
            "annual_limit": 0.0,
            "priority": 2,
            "is_limit_exhausted": False,
        },
    ]
    holdings = [
        {"account_id": "irp_1", "asset_id": "1", "quantity": 300, "avg_price": 10000.0},
        {"account_id": "gen_1", "asset_id": "2", "quantity": 400, "avg_price": 10000.0},
    ]
    portfolio_assets = {
        "1": {"qty": 300, "eval_amt_krw": 3000000.0},
        "2": {"qty": 400, "eval_amt_krw": 4000000.0},
    }
    trade_plan, _tr, _sim, success, _msg = calculate_rebalancing_plan(
        assets=assets,
        portfolio_assets=portfolio_assets,
        accounts=accounts,
        holdings=holdings,
        price_map={"1": 10000.0, "2": 10000.0},
        total_krw_cash=0.0,
        usd_krw_rate=1400.0,
        scenario="NEW_CASH",
        new_cash_krw=1000000.0,
    )
    assert success is True
    irp_buys = [t for t in trade_plan if t["account_id"] == "irp_1" and t["type"] == "BUY"]
    assert len(irp_buys) > 0


def test_readonly_summary_uses_current_year_deposit_over_cumulative_principal():
    rows = _summarize_accounts_and_limits([
        {
            "id": "1",
            "account_alias": "ISA",
            "account_type": "ISA",
            "deposit_krw": 0.0,
            "deposit_usd": 0.0,
            "total_deposit_krw": 0.0,
            "stock_eval": 21000000.0,
            "total_val": 21000000.0,
            "annual_limit": 20000000.0,
            "tax_limit": 0.0,
            "principal_val": 20000000.0,
            "current_year_deposit": 0.0,
            "annual_limit_pct": 0.0,
            "tax_limit_pct": 0.0,
            "is_limit_exhausted": False,
            "limit_year": 2027,
        }
    ])
    tax = rows[0]["tax_limits"]
    assert tax["current_year_deposit_krw"] == 0
    assert tax["annual_remaining_krw"] == 20000000
    assert tax["annual_limit_pct"] == 0.0
    assert tax["is_limit_exhausted"] is False
    assert tax["limit_year"] == 2027


def test_accounts_repo_resets_stale_year_on_read_and_stamps_year_on_toggle():
    year = current_kst_year()
    conn = Mock()
    conn.cursor.return_value.fetchall.return_value = [
        {"id": "1", "last_updated_year": year - 1, "is_limit_exhausted": True, "current_year_deposit": 3000000.0},
        {"id": "minimal"},
    ]
    ctx = RepositoryContext(Mock(return_value=conn), Mock(), Mock())
    res = accounts_repo.get_all_accounts(ctx)
    assert res[0]["is_limit_exhausted"] is False
    assert res[0]["current_year_deposit"] == 0.0
    assert res[1] == {"id": "minimal"}

    conn2 = Mock()
    ctx2 = RepositoryContext(Mock(return_value=conn2), Mock(), Mock())
    ok, _msg = accounts_repo.update_account_limit_exhausted(ctx2, "1", True)
    assert ok is True
    sql, params = conn2.cursor.return_value.execute.call_args.args
    assert "last_updated_year" in sql
    assert params == (True, year, year, "1")
    conn2.commit.assert_called_once_with()


def test_account_limits_module_stays_pure():
    check = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import logic.account_limits; "
            'assert not ({"psycopg2", "yfinance", "pandas", "backend.config"} & set(sys.modules))',
        ],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr
