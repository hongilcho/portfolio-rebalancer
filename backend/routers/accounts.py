"""
계좌 관리 API 라우터 (Accounts Router)
=====================================
증권/은행 계좌 마스터의 CRUD, 우선순위(Priority) 일괄 변경,
납입한도 소진(Limit Exhausted) 토글 기능을 제공합니다.
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, Dict
from data.data_manager import (
    get_all_accounts, add_account, update_account, delete_account,
    update_account_priorities, update_account_limit_exhausted, ACCOUNT_TYPES
)

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

class ToggleLimitExhaustedRequest(BaseModel):
    """납입한도 소진 여부 변경 요청 스키마"""
    is_exhausted: bool

class CreateAccountRequest(BaseModel):
    """새 계좌 등록 요청 스키마"""
    account_no: str
    account_alias: str
    account_type: str
    deposit_krw: float = 0.0
    deposit_usd: float = 0.0
    annual_limit: float = 0.0
    tax_limit: float = 0.0
    notes: Optional[str] = ""
    priority: int = 99
    limit_preference: str = "ANNUAL"
    current_year_deposit: float = 0.0
    portfolio_id: Optional[str] = "default"
    fee_schedule: Optional[dict] = None

class UpdateAccountRequest(BaseModel):
    account_no: str
    account_alias: str
    account_type: str
    deposit_krw: Optional[float] = None
    deposit_usd: Optional[float] = None
    annual_limit: float = 0.0
    tax_limit: float = 0.0
    notes: Optional[str] = ""
    priority: int = 99
    limit_preference: str = "ANNUAL"
    current_year_deposit: Optional[float] = None
    fee_schedule: Optional[dict] = None

class UpdatePrioritiesRequest(BaseModel):
    priority_map: Dict[str, int]

@router.get("/")
def list_accounts(portfolio_id: Optional[str] = None):
    accounts = get_all_accounts(portfolio_id=portfolio_id)
    return {
        "accounts": accounts,
        "account_types": list(ACCOUNT_TYPES.keys())
    }

@router.post("/")
def create_account(req: CreateAccountRequest):
    if req.deposit_krw or req.deposit_usd:
        raise HTTPException(status_code=400,detail="계좌는 예수금 0으로 등록하고 초기 잔고는 5번 탭에서 등록해주세요.")
    success, msg = add_account(
        account_no=req.account_no,
        account_alias=req.account_alias,
        account_type=req.account_type,
        deposit_krw=req.deposit_krw,
        deposit_usd=req.deposit_usd,
        annual_limit=req.annual_limit,
        tax_limit=req.tax_limit,
        notes=req.notes or "",
        priority=req.priority,
        limit_preference=req.limit_preference,
        current_year_deposit=req.current_year_deposit,
        portfolio_id=req.portfolio_id or "default",
        fee_schedule=req.fee_schedule
    )
    if not success:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}

@router.put("/{account_id}")
def edit_account(account_id: str, req: UpdateAccountRequest):
    success, msg = update_account(
        account_id=account_id,
        account_no=req.account_no,
        account_alias=req.account_alias,
        account_type=req.account_type,
        deposit_krw=req.deposit_krw,
        deposit_usd=req.deposit_usd,
        annual_limit=req.annual_limit,
        tax_limit=req.tax_limit,
        notes=req.notes or "",
        priority=req.priority,
        limit_preference=req.limit_preference,
        current_year_deposit=req.current_year_deposit,
        fee_schedule=req.fee_schedule
    )
    if not success:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}

@router.put("/{account_id}/toggle-exhaust")
def toggle_account_limit_exhausted(account_id: str, req: ToggleLimitExhaustedRequest):
    success, msg = update_account_limit_exhausted(account_id, req.is_exhausted)
    if not success:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}

@router.put("/priorities/batch")
def edit_priorities(req: UpdatePrioritiesRequest):
    success = update_account_priorities(req.priority_map)
    if not success:
        raise HTTPException(status_code=400, detail="우선순위 업데이트에 실패했습니다.")
    return {"success": True, "message": "우선순위가 성공적으로 업데이트되었습니다."}

@router.delete("/{account_id}")
def remove_account(account_id: str):
    success, msg = delete_account(account_id)
    if not success:
        raise HTTPException(status_code=400, detail=msg)
    return {"success": True, "message": msg}
