"""Security, protocol, and data redaction tests for read-only /mcp and /api/readonly/*."""
import json

from fastapi.testclient import TestClient

from backend.main import app
from backend import readonly_service as svc
from backend.security import issue_session, readonly_auth_limiter

VALID_RO_TOKEN = "ro-test-token-synthetic-only-64chars-0123456789abcdef0123456789"


def _auth(token=VALID_RO_TOKEN):
    return {"Authorization": f"Bearer {token}"}


def _install_synthetic_readers(monkeypatch):
    portfolios = [
        {
            "id": "p_growth",
            "name": "미래 성장포트",
            "description": "자산군 배분 포트폴리오",
            "is_default": True,
            "allocation_policy": {"version": 2, "revision": 1},
        },
        {
            "id": "p_liquid",
            "name": "일반투자",
            "description": "유동성창고 단기운용",
            "is_default": False,
            "allocation_policy": None,
        },
    ]

    def fake_portfolios():
        return portfolios

    def fake_overview(include_crypto=True, force_refresh=False):
        return {
            "usd_krw": 1400.0,
            "rate_source": "Naver",
            "grand_total": {
                "total_buy": 100000000.0,
                "total_eval": 120000000.0,
                "total_profit": 20000000.0,
                "total_profit_pct": 20.0,
                "dividend_profit": 1500000.0,
                "eval_profit": 18500000.0,
                "total_cash_krw": 10000000.0,
            },
            "portfolios": [
                {"id": "p_growth", "name": "미래 성장포트", "total_eval": 90000000.0, "account_no": "205-01-999888"},
                {"id": "p_liquid", "name": "일반투자", "total_eval": 20000000.0},
            ],
            "aggregated_assets": [{"ticker": "VT", "name": "VT", "total_eval_amount": 50000000.0}],
            "crypto": {"crypto_total_eval": 10000000.0} if include_crypto else None,
            "market_status": {"prices": {"stale": False}},
        }

    def fake_bundle(portfolio_id="default", force_refresh=False):
        is_growth = portfolio_id == "p_growth"
        return {
            "portfolios": portfolios,
            "usd_krw": 1400.0,
            "rate_source": "Naver",
            "assets": [
                {
                    "id": "dep1",
                    "name": "신한 정기예금",
                    "ticker": "DEP-01",
                    "is_deposit": True,
                    "deposit_principal": 10000000.0,
                    "interest_rate": 3.6,
                    "tax_rate": 15.4,
                    "start_date": "2026-01-01",
                    "maturity_date": "2027-01-01",
                    "account_no": "110-123-456789",
                },
            ] if is_growth else [],
            "dashboard": {
                "kpi": {
                    "total_portfolio_eval": 90000000.0 if is_growth else 20000000.0,
                    "total_dividend_profit": 1200000.0 if is_growth else 300000.0,
                    "total_stock_return": 18.5 if is_growth else 4.2,
                },
                "realized_profit": {"total_realized_profit_krw": 500000.0},
                "cash_assets": {"krw_cash": 3000000.0, "usd_cash": 500.0, "account_no": "205-01-999888"},
                "stock_assets": [
                    {
                        "asset_id": "a_vt",
                        "name": "VT",
                        "ticker": "VT",
                        "market": "US",
                        "is_deposit": False,
                        "is_risk_asset": True,
                        "quantity": 100,
                        "avg_price": 150000,
                        "avg_price_usd": 110.0,
                        "current_price": 170000,
                        "current_price_usd": 121.4,
                        "buy_amount": 15000000,
                        "eval_amount": 17000000,
                        "eval_profit_krw": 2000000,
                        "dividend_profit_krw": 400000,
                        "total_profit_krw": 2400000,
                        "total_profit_pct": 16.0,
                        "weight_pct": 62.0,
                        "target_weight_pct": 60.0,
                        "drift_pct": 2.0,
                        "allocation_group_id": "equity",
                        "allocation_trade_status": "매수 가능",
                        "account_no": "205-01-999888",
                    }
                ],
                "allocation": {
                    "mode": "GROUPS",
                    "total_value": 80000000.0,
                    "cash_value": 3000000.0,
                    "include_cma_cash": False,
                    "include_deposits": False,
                    "excluded_deposit_value": 10000000.0,
                    "unassigned_value": 0.0,
                    "groups": [
                        {
                            "group_id": "equity",
                            "name": "주식",
                            "eval_amount": 49600000.0,
                            "weight_pct": 62.0,
                            "target_weight_pct": 60.0,
                            "drift_pct": 2.0,
                            "members": [{"asset_id": "a_vt", "name": "VT", "eval_amount": 49600000.0, "allow_buy": True, "allow_sell": True}],
                        }
                    ],
                } if is_growth else None,
                "accounts": [
                    {
                        "id": "acc_isa",
                        "account_no": "212-02-999888",
                        "account_alias": "ISA 계좌 (메모 212-02-999888)",
                        "account_type": "ISA",
                        "deposit_krw": 1500000.0,
                        "deposit_usd": 0.0,
                        "total_deposit_krw": 1500000.0,
                        "stock_eval": 30000000.0,
                        "total_val": 31500000.0,
                        "total_profit_krw": 2400000.0,
                        "total_profit_pct": 8.0,
                        "dividend_profit_krw": 400000.0,
                        "risk_pct": 65.0,
                        "annual_limit": 20000000.0,
                        "tax_limit": 0.0,
                        "principal_val": 12000000.0,
                        "annual_limit_pct": 0.6,
                        "tax_limit_pct": 0.0,
                        "is_limit_exhausted": False,
                        "holdings": [
                            {
                                "asset_id": "a_vt",
                                "name": "VT",
                                "ticker": "VT",
                                "dividend_profit_krw": 400000.0,
                                "dividend_profit_usd": 285.71,
                                "dividend_count": 4,
                                "first_buy_date": "2025-01-10",
                            }
                        ],
                    }
                ],
                "market_status": {"prices": {"stale": False}},
            },
        }

    def fake_crypto(portfolio_id="default", include_portfolio=False, force_refresh=False):
        return {
            "crypto_total_buy": 7000000.0,
            "crypto_total_eval": 10000000.0,
            "crypto_total_profit": 3000000.0,
            "by_owner": {"홍일": {"total_eval": 6000000.0}, "윤아": {"total_eval": 4000000.0}},
        }

    def fake_perf_read(ctx, pid):
        return {
            "tracking": {"baseline_date": "2026-01-02"},
            "twr_method": "closing",
            "reports": [{"label": "2026-12", "twr_pct": 3.45, "profit": 1500000.0}],
            "daily_reports": [{"label": "2026-12-19", "profit": 120000.0}],
        }

    def fake_realized_read(ctx, pid, start=None, end=None):
        return {
            "summary": {"total_realized_profit_krw": 500000.0, "sell_count": 2},
            "period_reports": [{"label": "2026", "realized_profit_krw": 500000.0}],
            "items": [{"asset_name": "VT", "realized_profit_krw": 500000.0, "account_no": "205-01-999888"}],
        }

    monkeypatch.setattr(svc, "get_portfolios", fake_portfolios)
    monkeypatch.setattr(svc, "get_all_portfolios_overview", fake_overview)
    monkeypatch.setattr(svc, "get_dashboard_bundle", fake_bundle)
    monkeypatch.setattr(svc, "get_crypto_summary", fake_crypto)
    monkeypatch.setattr(svc, "schedule_info", lambda: {"enabled": True})
    monkeypatch.setattr("data.repositories.performance.read", fake_perf_read)
    monkeypatch.setattr("data.repositories.realized.read", fake_realized_read)


def test_readonly_token_fail_closed_and_strict_write_isolation(monkeypatch):
    readonly_auth_limiter.failures.clear()
    client = TestClient(app)

    # 1. Unauthenticated always returns 401; unset token with Bearer -> 503 fail-closed
    monkeypatch.setenv("PORTFOLIO_MCP_READONLY_TOKEN", "")
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert client.get("/api/readonly/summary").status_code == 401
    assert client.post("/mcp", headers=_auth(), json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 503
    assert client.get("/api/readonly/summary", headers=_auth()).status_code == 503

    # 2. Token too short or equal to APP_SESSION_SECRET -> 503 fail-closed
    monkeypatch.setenv("PORTFOLIO_MCP_READONLY_TOKEN", "short-token")
    assert client.get("/api/readonly/summary", headers=_auth("short-token")).status_code == 503
    monkeypatch.setenv("PORTFOLIO_MCP_READONLY_TOKEN", "synthetic-session-secret-for-tests-only-32")
    assert client.get("/api/readonly/summary", headers=_auth("synthetic-session-secret-for-tests-only-32")).status_code == 503

    # 3. Valid distinct read-only token configured
    monkeypatch.setenv("PORTFOLIO_MCP_READONLY_TOKEN", VALID_RO_TOKEN)

    # Unauthenticated and wrong token blocked with 401
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert client.get("/api/readonly/summary", headers=_auth("wrong-token")).status_code == 401

    # Owner APP_PASSWORD session token cannot access /mcp or /api/readonly/* (strict separation)
    owner_token = issue_session()["access_token"]
    assert client.get("/api/readonly/summary", headers=_auth(owner_token)).status_code == 401
    assert client.post("/mcp", headers=_auth(owner_token), json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401

    # Read-only token MUST be rejected (401) on ALL regular owner & write routes
    for method, path in (
        ("GET", "/api/accounts/"),
        ("POST", "/api/accounts/"),
        ("POST", "/api/trades/"),
        ("DELETE", "/api/trades/batch"),
        ("POST", "/api/ledger-adjustments/default"),
        ("POST", "/api/sync/namuh"),
        ("POST", "/api/sync/namuh/checks/run"),
        ("POST", "/api/performance/default/flows"),
        ("POST", "/api/deposit-ledger/default"),
        ("POST", "/api/investments/default"),
    ):
        resp = client.request(method, path, headers=_auth())
        assert resp.status_code == 401, f"{method} {path} unexpectedly returned {resp.status_code}"

    # Write HTTP methods on /api/readonly/* blocked with 405
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        resp = client.request(method, "/api/readonly/summary", headers=_auth())
        assert resp.status_code == 405

    # Streamable HTTP GET /mcp -> 405, DELETE /mcp -> 204
    get_mcp = client.get("/mcp", headers=_auth())
    assert get_mcp.status_code == 405
    assert "POST" in get_mcp.headers.get("allow", "")
    assert client.delete("/mcp", headers=_auth()).status_code == 204


def test_mcp_streamable_http_protocol_tools_and_redaction(monkeypatch):
    readonly_auth_limiter.failures.clear()
    monkeypatch.setenv("PORTFOLIO_MCP_READONLY_TOKEN", VALID_RO_TOKEN)
    _install_synthetic_readers(monkeypatch)
    client = TestClient(app)

    # 1. initialize (negotiates 2025-06-18)
    init = client.post(
        "/mcp",
        headers={**_auth(), "Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        },
    )
    assert init.status_code == 200
    assert init.headers["cache-control"] == "no-store"
    assert init.headers["mcp-protocol-version"] == "2025-06-18"
    init_body = init.json()
    assert init_body["result"]["protocolVersion"] == "2025-06-18"
    assert init_body["result"]["serverInfo"]["name"] == "portfolio-rebalancer-readonly"

    # 2. notifications/initialized -> 202 Accepted with empty body
    notif = client.post(
        "/mcp",
        headers=_auth(),
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif.status_code == 202
    assert notif.content == b""

    # 3. tools/list -> 5 strictly read-only tools
    listed = client.post("/mcp", headers=_auth(), json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert listed.status_code == 200
    tools = listed.json()["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names == [
        "list_portfolios",
        "get_family_overview",
        "get_portfolio_detail",
        "get_crypto_summary",
        "get_performance_and_income",
    ]
    assert all(t["annotations"]["readOnlyHint"] is True and t["annotations"]["destructiveHint"] is False for t in tools)

    # 4. Call all 5 tools and assert zero account_no / raw account-number leakage
    calls = [
        ("list_portfolios", {}),
        ("get_family_overview", {"include_crypto": True}),
        ("get_portfolio_detail", {"portfolio": "미래 성장포트"}),
        ("get_portfolio_detail", {"portfolio": "유동성창고"}),
        ("get_crypto_summary", {}),
        ("get_performance_and_income", {"portfolio": "미래 성장포트"}),
    ]
    for idx, (tool_name, args) in enumerate(calls, start=10):
        resp = client.post(
            "/mcp",
            headers=_auth(),
            json={"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": {"name": tool_name, "arguments": args}},
        )
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["isError"] is False
        raw_text = result["content"][0]["text"]
        assert "account_no" not in raw_text
        assert "999888" not in raw_text
        assert "456789" not in raw_text
        parsed = json.loads(raw_text)
        assert parsed == result["structuredContent"]

    # Check specific detail accuracy (group drift, deposit maturity, tax limits, redaction in alias)
    detail_resp = client.post(
        "/mcp",
        headers=_auth(),
        json={"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "get_portfolio_detail", "arguments": {"portfolio": "미래 성장포트"}}},
    ).json()["result"]["structuredContent"]
    assert detail_resp["rebalance_drift"]["mode"] == "GROUPS"
    assert detail_resp["rebalance_drift"]["groups"][0]["drift_pct"] == 2.0
    assert detail_resp["deposit_maturities"][0]["principal_krw"] == 10000000
    assert detail_resp["deposit_maturities"][0]["account_alias"] == "등록 예금"
    assert detail_resp["accounts_and_tax_limits"][0]["tax_limits"]["annual_remaining_krw"] == 8000000
    assert "[MASKED_ACCOUNT]" in detail_resp["accounts_and_tax_limits"][0]["account_alias"]

    # 5. SSE-only Accept header returns valid Streamable HTTP SSE frame
    sse = client.post(
        "/mcp",
        headers={**_auth(), "Accept": "text/event-stream"},
        json={"jsonrpc": "2.0", "id": 100, "method": "ping"},
    )
    assert sse.status_code == 200
    assert sse.headers["content-type"].startswith("text/event-stream")
    assert "event: message\ndata: " in sse.text

    # 6. Unknown method -> JSON-RPC -32601
    unknown = client.post("/mcp", headers=_auth(), json={"jsonrpc": "2.0", "id": 101, "method": "tools/delete"})
    assert unknown.status_code == 200
    assert unknown.json()["error"]["code"] == -32601


def test_readonly_fallback_rest_endpoints_and_redaction(monkeypatch):
    readonly_auth_limiter.failures.clear()
    monkeypatch.setenv("PORTFOLIO_MCP_READONLY_TOKEN", VALID_RO_TOKEN)
    _install_synthetic_readers(monkeypatch)
    client = TestClient(app)

    for path in (
        "/api/readonly/summary",
        "/api/readonly/overview",
        "/api/readonly/portfolios",
        "/api/readonly/portfolios/미래 성장포트",
        "/api/readonly/portfolios/유동성창고",
        "/api/readonly/crypto",
        "/api/readonly/performance/미래 성장포트",
    ):
        resp = client.get(path, headers=_auth())
        assert resp.status_code == 200, f"GET {path} failed: {resp.text}"
        assert resp.headers["cache-control"] == "no-store"
        text = resp.text
        assert "account_no" not in text
        assert "999888" not in text
        assert "456789" not in text

    summary = client.get("/api/readonly/summary", headers=_auth()).json()
    assert len(summary["portfolios_detail"]) == 2
    assert summary["overview"]["grand_total"]["total_eval"] == 120000000.0

    # Unknown portfolio -> 404
    assert client.get("/api/readonly/portfolios/존재하지않는포트", headers=_auth()).status_code == 404
