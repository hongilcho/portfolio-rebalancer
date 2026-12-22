"""Read-only remote MCP server over Streamable HTTP (/mcp).

Implements the MCP Streamable HTTP transport (2025-03-26 / 2025-06-18) in stateless mode:
- Single endpoint: /mcp (POST JSON-RPC 2.0, GET -> 405, DELETE -> 204)
- Zero write tools; all responses sanitized via backend.readonly_service
- Authenticated exclusively via PORTFOLIO_MCP_READONLY_TOKEN in ApiAuthenticationMiddleware
- Lightweight (zero extra runtime dependencies, no long-lived SSE sockets on 1GB RAM / 1 worker)
"""
import json
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from backend import readonly_service as svc

router = APIRouter(tags=["MCP Read-Only"])

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
MAX_MCP_BODY_BYTES = 64 * 1024

READONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_portfolios",
        "title": "포트폴리오 목록 조회",
        "description": "등록된 모든 포트폴리오의 ID, 이름(예: 미래 성장포트, 일반투자), 설명 및 배분 모드를 조회합니다. 읽기 전용이며 계좌번호 등 민감 정보는 제외됩니다.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": READONLY_ANNOTATIONS,
    },
    {
        "name": "get_family_overview",
        "title": "가문 통합 자산 요약",
        "description": "모든 금융 포트폴리오와 가상화폐(업비트)를 통합한 가문 전체 순자산, 투자원금, 평가손익, 배당 포함 총수익률, 자산군 비중, 포트폴리오별 비교 요약을 조회합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_crypto": {
                    "type": "boolean",
                    "description": "가상화폐(업비트) 자산 포함 여부 (기본값: true)",
                    "default": True,
                },
                "force_refresh": {
                    "type": "boolean",
                    "description": "캐시 대신 최신 시세 강제 갱신 여부 (기본값: false)",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
        "annotations": READONLY_ANNOTATIONS,
    },
    {
        "name": "get_portfolio_detail",
        "title": "포트폴리오 상세 (종목·리밸런싱 괴리·예금 만기·절세 한도)",
        "description": "지정한 포트폴리오(이름 또는 ID, 예: '미래 성장포트', '일반투자', '유동성창고')의 보유 종목 현황, 자산군/종목 리밸런싱 괴리, 정기예금 만기·예상 수령액, 계좌별 절세·납입 한도를 조회합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "portfolio": {
                    "type": "string",
                    "description": "포트폴리오 이름 또는 ID (예: '미래 성장포트', '일반투자', '유동성창고', 'default'). 생략 시 기본 포트폴리오를 조회합니다.",
                },
                "force_refresh": {
                    "type": "boolean",
                    "description": "최신 시세 강제 갱신 여부 (기본값: false)",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
        "annotations": READONLY_ANNOTATIONS,
    },
    {
        "name": "get_crypto_summary",
        "title": "가상화폐(업비트) 현황 조회",
        "description": "업비트 실시간 시세 기준 비트코인(BTC)·이더리움(ETH) 통합 평가액, 수익률 및 소유자별 보유 지분 요약을 조회합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force_refresh": {
                    "type": "boolean",
                    "description": "업비트 최신 시세 강제 갱신 여부 (기본값: false)",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
        "annotations": READONLY_ANNOTATIONS,
    },
    {
        "name": "get_performance_and_income",
        "title": "기간 성과·배당·실현손익 조회",
        "description": "지정한 포트폴리오의 종가 기준 기간 성과(일/월/연 수익률 및 시간가중수익률 TWR), 계좌별 누적 배당 상세, 기간별 실현손익 요약을 조회합니다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "portfolio": {
                    "type": "string",
                    "description": "포트폴리오 이름 또는 ID (예: '미래 성장포트', '일반투자'). 생략 시 기본 포트폴리오를 조회합니다.",
                },
                "start_date": {
                    "type": "string",
                    "description": "실현손익 조회 시작일 (YYYY-MM-DD, 선택)",
                },
                "end_date": {
                    "type": "string",
                    "description": "실현손익 조회 종료일 (YYYY-MM-DD, 선택)",
                },
                "daily_limit": {
                    "type": "integer",
                    "description": "최근 일별 성과 건수 (1~120, 기본값: 30)",
                    "default": 30,
                    "minimum": 1,
                    "maximum": 120,
                },
            },
            "additionalProperties": False,
        },
        "annotations": READONLY_ANNOTATIONS,
    },
]

SERVER_INFO = {
    "name": "portfolio-rebalancer-readonly",
    "version": "1.0.0",
}

SERVER_INSTRUCTIONS = (
    "Portfolio Rebalancer 읽기 전용 MCP 서버입니다. "
    "가문 통합 자산(get_family_overview), 미래 성장포트·일반투자/유동성창고 상세(get_portfolio_detail), "
    "가상화폐(get_crypto_summary), 기간 성과·배당·실현손익(get_performance_and_income)을 실시간 조회할 수 있습니다. "
    "쓰기 도구는 제공되지 않으며 계좌번호 등 민감 식별자는 마스킹·제외됩니다."
)


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        return {
            "content": [{"type": "text", "text": "도구 인자는 JSON 객체여야 합니다."}],
            "isError": True,
        }
    try:
        if name == "list_portfolios":
            data = svc.list_portfolios_readonly()
        elif name == "get_family_overview":
            data = svc.get_family_overview_readonly(
                include_crypto=bool(arguments.get("include_crypto", True)),
                force_refresh=bool(arguments.get("force_refresh", False)),
            )
        elif name == "get_portfolio_detail":
            data = svc.get_portfolio_detail_readonly(
                portfolio_ref=arguments.get("portfolio"),
                force_refresh=bool(arguments.get("force_refresh", False)),
            )
        elif name == "get_crypto_summary":
            data = svc.get_crypto_readonly(
                force_refresh=bool(arguments.get("force_refresh", False)),
            )
        elif name == "get_performance_and_income":
            data = svc.get_performance_and_income_readonly(
                portfolio_ref=arguments.get("portfolio"),
                start_date=arguments.get("start_date"),
                end_date=arguments.get("end_date"),
                daily_limit=int(arguments.get("daily_limit", 30)),
            )
        else:
            return {
                "content": [{"type": "text", "text": f"알 수 없는 도구입니다: {name}"}],
                "isError": True,
            }
    except (LookupError, ValueError) as exc:
        return {
            "content": [{"type": "text", "text": str(exc)}],
            "isError": True,
        }
    except Exception:
        return {
            "content": [{"type": "text", "text": "포트폴리오 조회 중 일시적인 오류가 발생했습니다."}],
            "isError": True,
        }

    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
        "structuredContent": data,
        "isError": False,
    }


def _handle_message(msg: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        req_id = msg.get("id") if isinstance(msg, dict) else None
        return _jsonrpc_error(req_id, -32600, "Invalid JSON-RPC 2.0 request"), None

    method = msg["method"]
    params = msg.get("params") or {}
    has_id = "id" in msg and msg["id"] is not None
    req_id = msg.get("id")

    # Notifications have no id and expect no JSON-RPC response body (HTTP 202).
    if not has_id or method.startswith("notifications/"):
        return None, None

    if method == "initialize":
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        negotiated = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _jsonrpc_result(req_id, {
            "protocolVersion": negotiated,
            "capabilities": {
                "tools": {"listChanged": False},
            },
            "serverInfo": SERVER_INFO,
            "instructions": SERVER_INSTRUCTIONS,
        }), negotiated

    if method == "ping":
        return _jsonrpc_result(req_id, {}), None

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": TOOLS}), None

    if method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _jsonrpc_error(req_id, -32602, "tools/call requires a string 'name' parameter"), None
        tool_result = _call_tool(params["name"], params.get("arguments") or {})
        return _jsonrpc_result(req_id, tool_result), None

    if method == "resources/list":
        return _jsonrpc_result(req_id, {"resources": []}), None

    if method == "prompts/list":
        return _jsonrpc_result(req_id, {"prompts": []}), None

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}"), None


def _wants_sse_only(accept_header: str) -> bool:
    lowered = (accept_header or "").lower()
    if "text/event-stream" not in lowered:
        return False
    return "application/json" not in lowered and "*/*" not in lowered


@router.post("/mcp")
async def mcp_post(request: Request):
    raw_body = await request.body()
    if len(raw_body) > MAX_MCP_BODY_BYTES:
        return JSONResponse(
            _jsonrpc_error(None, -32600, "Request payload too large"),
            status_code=413,
        )
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JSONResponse(_jsonrpc_error(None, -32700, "Parse error"), status_code=400)

    negotiated_version = request.headers.get("mcp-protocol-version") or DEFAULT_PROTOCOL_VERSION
    if negotiated_version not in SUPPORTED_PROTOCOL_VERSIONS:
        negotiated_version = DEFAULT_PROTOCOL_VERSION

    if isinstance(payload, list):
        if not payload:
            return JSONResponse(_jsonrpc_error(None, -32600, "Empty JSON-RPC batch"), status_code=400)
        responses = []
        for item in payload:
            resp, ver = _handle_message(item)
            if ver:
                negotiated_version = ver
            if resp is not None:
                responses.append(resp)
        if not responses:
            return Response(status_code=202, headers={"MCP-Protocol-Version": negotiated_version})
        body_obj: Any = responses
    else:
        resp, ver = _handle_message(payload)
        if ver:
            negotiated_version = ver
        if resp is None:
            return Response(status_code=202, headers={"MCP-Protocol-Version": negotiated_version})
        body_obj = resp

    headers = {"MCP-Protocol-Version": negotiated_version}
    if _wants_sse_only(request.headers.get("accept", "")):
        sse_body = f"event: message\ndata: {json.dumps(body_obj, ensure_ascii=False)}\n\n"
        return Response(content=sse_body, media_type="text/event-stream", headers=headers)
    return JSONResponse(content=body_obj, headers=headers)


@router.get("/mcp")
def mcp_get():
    # Per MCP Streamable HTTP spec, stateless servers without unsolicited SSE streams return 405.
    return Response(status_code=405, headers={"Allow": "POST, DELETE"})


@router.delete("/mcp")
def mcp_delete():
    # Acknowledge stateless session teardown cleanly.
    return Response(status_code=204)
