"""
NH투자증권 Namuh PLUG Open API 연동 클라이언트 모듈
===================================================
NH투자증권(나무증권)의 Open API와 통신하여 실시간 국내/해외 주식 시세,
KRX 금현물 시세, 계좌별 예수금 및 잔고를 안전하게 조회합니다.

주요 특징:
1. OAuth 2.0 Access Token 관리 (24시간 유효기간 캐싱 및 스레드 안전성 보장)
2. API 요청 쓰로틀링(_throttle): 초당 요청 제한(429)을 방지하기 위한 최소 250ms 호출 간격 보장
3. 장애 시 60초 쿨다운(cooldown) 적용으로 시스템 블로킹 방지 및 대체 수집기 즉시 전환 유도
"""

import os
import time
import requests
import urllib3
import threading
from backend.config import NAMUH_APP_KEY, NAMUH_APP_SECRET

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

class NamuhAPIClient:
    """
    NH투자증권 Namuh PLUG 오픈 API 클라이언트
    
    인증 토큰 발급, 시세 조회, 계좌 잔고 동기화 기능을 제공합니다.
    """
    def __init__(self):
        self.app_key = os.getenv("NAMUH_APP_KEY") or NAMUH_APP_KEY
        self.app_secret = os.getenv("NAMUH_APP_SECRET") or NAMUH_APP_SECRET
            
        self.base_url = "https://api.nhplug.com:8443" 
        self.access_token = None
        self.token_expiry = 0
        self.token_cooldown = 0
        self._lock = threading.Lock()
        self._call_lock = threading.Lock()
        self._last_call_time = 0.0
        self._min_call_interval = 0.25  # NH API 429(거래건수 초과) 방지용 250ms 페이싱

    _INVALID_TOKEN_CODES = frozenset({"IGW40043", "IGW40001"})

    def _throttle(self):
        """
        API 호출 간 최소 대기 시간(250ms)을 보장하여 초당 거래건수 초과(HTTP 429)를 원천 차단합니다.
        """
        with self._call_lock:
            now = time.time()
            elapsed = now - self._last_call_time
            if elapsed < self._min_call_interval:
                time.sleep(self._min_call_interval - elapsed)
            self._last_call_time = time.time()

    @classmethod
    def _is_invalid_token_response(cls, res, data=None) -> bool:
        status = getattr(res, "status_code", None)
        if status == 429:
            return False
        if status == 401:
            return True
        if status == 400:
            payload = data
            if payload is None:
                try:
                    payload = res.json()
                except Exception:
                    payload = {}
            if isinstance(payload, dict):
                rsp_cd = str(payload.get("rsp_cd") or "").strip().upper()
                return rsp_cd in cls._INVALID_TOKEN_CODES
        return False

    def _invalidate_token(self, failed_token: str | None) -> None:
        with self._lock:
            if not failed_token or self.access_token == failed_token:
                self.access_token = None
                self.token_expiry = 0

    def _post_with_token_retry(
        self,
        url: str,
        body: dict,
        *,
        timeout: int = 5,
        extra_headers: dict | None = None,
    ):
        token = self.get_access_token()
        if not token:
            return None, None, "토큰 발급 실패"

        retried = False
        while True:
            headers = {
                "content-type": "application/json;charset=utf-8",
                "Authorization": f"Bearer {token}",
            }
            if extra_headers:
                headers.update(extra_headers)

            self._throttle()
            res = requests.post(url, headers=headers, json=body, timeout=timeout, verify=False)
            data = None
            if res.status_code != 200:
                try:
                    data = res.json()
                except Exception:
                    data = {}

            if not retried and self._is_invalid_token_response(res, data):
                retried = True
                self._invalidate_token(token)
                token = self.get_access_token()
                if not token:
                    return None, None, "토큰 재발급 실패"
                continue

            return res, data, None

    def get_access_token(self) -> str | None:
        """
        OAuth 2.0 접근 토큰(Access Token)을 발급받거나 기존 유효 토큰을 반환합니다.
        
        - 토큰 유효 시간(약 24시간) 동안 메모리에 캐싱됩니다.
        - 토큰 발급 실패 또는 API 호출 제한 시 60초간 쿨다운을 적용하여
          지연 없이 대체 소스(네이버 금융 등)로 폴백할 수 있도록 합니다.
          
        Returns:
            str | None: 발급된 Bearer 토큰 문자열, 실패 시 None
        """
        with self._lock:
            now = time.time()
            if now < self.token_expiry and self.access_token:
                return self.access_token
            if now < self.token_cooldown:
                return None
                
            url = f"{self.base_url}/oauth2/token"
            headers = {"content-type": "application/x-www-form-urlencoded"}
            body = {
                "grant_type": "client_credentials",
                "appkey": self.app_key,
                "appsecretkey": self.app_secret,
                "scope": "oob"
            }
            
            try:
                res = requests.post(url, headers=headers, data=body, timeout=10, verify=False)
                if res.status_code != 200:
                    print(f"Namuh API Token Error Details: {res.text}")
                    # 호출 제한(429/403 등) 시 60초간 재요청 방지하여 대체 경로(Naver/yfinance) 즉시 진행
                    self.token_cooldown = now + 60.0
                    return None
                res.raise_for_status()
                data = res.json()
                self.access_token = data.get("access_token")
                self.token_expiry = now + int(data.get("expires_in", 86400)) - 60
                self.token_cooldown = 0
                return self.access_token
            except Exception as e:
                print(f"Namuh API Token Error: {e}")
                self.token_cooldown = now + 60.0
                return None

    def fetch_current_price(self, ticker: str, market: str = "KR") -> float | None:
        """
        국내 또는 미국 주식/ETF의 실시간 현재가를 조회합니다.

        Args:
            ticker (str): 종목 코드 (국내 6자리 또는 미국 티커 심볼)
            market (str): 시장 구분 ("KR" 또는 "US", 기본값 "KR")

        Returns:
            float | None: 조회된 현재가(원화 또는 달러), 실패 시 None
        """
        try:
            if market == "KR":
                url = f"{self.base_url}/krstock/quote/v1/currentPrice"
                body = {
                    "Input_0": {
                        "market_cd": "KRX",
                        "iem_cd": ticker
                    }
                }
                res, _err_data, token_err = self._post_with_token_retry(url, body, timeout=5)
                if token_err or res is None:
                    return None
                if res.status_code != 200:
                    print(f"Namuh API KR Price Fetch Error for {ticker}: {getattr(res, 'text', '')}")
                res.raise_for_status()
                data = res.json()
                price_str = data.get("Output_0", {}).get("stck_prpr", 0)
                return float(price_str)

            else: # US
                url = f"{self.base_url}/gbstock/quote/v1/current"
                body = {
                    "Input_0": {
                        "iem_cd": ticker
                    }
                }
                res, _err_data, token_err = self._post_with_token_retry(url, body, timeout=5)
                if token_err or res is None:
                    return None
                if res.status_code != 200:
                    print(f"Namuh API US Price Fetch Error for {ticker}: {getattr(res, 'text', '')}")
                res.raise_for_status()
                data = res.json()
                out_0 = data.get("Output_0", {})
                trdprc = float(out_0.get("trdprc", 0))
                return trdprc if trdprc > 0 else None

        except Exception as e:
            print(f"Namuh API Price Fetch Error for {ticker}: {e}")
            return None

    def fetch_gold_price(self, ticker: str = "M04020000") -> float | None:
        """
        KRX 금현물 종목의 실시간 현재가(1g 기준 원화)를 조회합니다.

        Args:
            ticker (str): 금현물 종목 코드 (기본값: 'M04020000', 금 99.99_1Kg)

        Returns:
            float | None: 1g당 현재가(원화), 실패 시 None
        """
        url = f"{self.base_url}/krgold/quote/v1/goldCurrent"
        body = {
            "Input_0": {
                "iem_cd": ticker
            }
        }

        try:
            res, _err_data, token_err = self._post_with_token_retry(url, body, timeout=5)
            if token_err or res is None:
                return None
            if res.status_code != 200:
                print(f"Namuh API Gold Price Fetch Error for {ticker}: {getattr(res, 'text', '')}")
            res.raise_for_status()
            data = res.json()

            price_str = data.get("Output_0", {}).get("stck_prpr", 0)
            return float(price_str)
        except Exception as e:
            print(f"Namuh API Gold Price Fetch Error for {ticker}: {e}")
            return None

    def fetch_gold_account_balance(self, account_no: str):
        """
        NH 금현물 전용 계좌의 예수금 및 금 보유 잔고를 조회합니다.

        Args:
            account_no (str): NH증권 금현물 계좌번호

        Returns:
            Tuple[dict | None, str | None]: (예수금 및 보유현황 딕셔너리, 에러메시지)
        """
        url = f"{self.base_url}/krgold/inquiry/v1/goldDepositAndBalance"
        body = {
            "Input_0": {
                "act_no": str(account_no).replace("-", "")
            }
        }
        masked = self._mask_account_no(account_no)
        res = None

        try:
            res, _err_data, token_err = self._post_with_token_retry(url, body, timeout=5)
            if token_err or res is None:
                return None, token_err or "토큰 발급 실패"
            if res.status_code != 200:
                print(f"Namuh API Gold Account Balance Fetch Error for {masked}: {getattr(res, 'text', '')}")
            res.raise_for_status()
            data = res.json()

            # 예수금 (D+2 추정예수금 nxt2_dd_dca 우선 반영)
            out_0 = data.get("Output_0", {})
            deposit = float(out_0.get("nxt2_dd_dca") if out_0.get("nxt2_dd_dca") is not None else out_0.get("dca", 0))

            # 금 잔고
            out_1 = data.get("Output_1", [])
            holdings = []
            for item in out_1:
                # 종목명, 종목코드, 수량(rsdl_qty: 체결기준 잔고수량 우선), 평단가(phs_pr), 현재가(now_pr)
                qty = float(item.get("rsdl_qty") if item.get("rsdl_qty") is not None else item.get("itg_bnc_qty", 0))
                if qty > 0:
                    holdings.append({
                        "ticker": item.get("iem_cd", ""),
                        "name": item.get("iem_nm", ""),
                        "quantity": qty,
                        "avg_price": float(item.get("phs_pr", 0)),
                        "current_price": float(item.get("now_pr", 0))
                    })

            return {
                "deposit_krw": deposit,
                "holdings": holdings
            }, None

        except Exception as e:
            err_msg = str(e)
            if res is not None and res.status_code != 200:
                err_msg = getattr(res, "text", err_msg)
            print(f"Namuh API Gold Account Balance Fetch Error for {masked}: {err_msg}")
            return None, err_msg

    def fetch_exchange_rate(self, currency="USD"):
        """
        실시간 환율 조회 (API 미제공으로 인한 fallback 유도)
        """
        return None

    def fetch_account_balance(self, account_no: str):
        """
        국내주식 위탁 계좌의 체결 기준 잔고 및 원화 예수금을 조회합니다.

        Args:
            account_no (str): 조회할 계좌번호 (하이픈 포함/제외 무관)

        Returns:
            Tuple[dict | None, str | None]: (원화예수금 및 보유종목 리스트, 에러메시지)
        """
        url = f"{self.base_url}/krstock/inquiry/v1/balance"
        body = {
            "Input_0": {
                "act_no": str(account_no).replace("-", ""),
                "bnc_bse_cd": "1", # 1: 체결기준
                "ltg_aot_dit_cd": "9", # 9: 전체
                "aet_bse": "2", # 2: 총자산
                "qut_dit_cd": "UNT" # 통합시세
            }
        }
        masked = self._mask_account_no(account_no)
        res = None

        try:
            res, _err_data, token_err = self._post_with_token_retry(url, body, timeout=5)
            if token_err or res is None:
                return None, token_err or "토큰 발급 실패"
            if res.status_code != 200:
                print(f"Namuh API Account Balance Fetch Error for {masked}: {getattr(res, 'text', '')}")
            res.raise_for_status()
            data = res.json()

            # 예수금 (D+2 추정예수금 nxt2_dd_dca 우선 반영)
            out_0 = data.get("Output_0", {})
            deposit = float(out_0.get("nxt2_dd_dca") if out_0.get("nxt2_dd_dca") is not None else out_0.get("dca", 0))

            # 주식 잔고 및 CMA 오토스윕(발행어음/RP) 현금성 자산 처리
            out_1 = data.get("Output_1", [])
            holdings = []
            cma_sweep_cash = 0.0
            for item in out_1:
                ticker = item.get("iem_cd", "")
                name = item.get("iem_nm", "")

                # CMA 발행어음/RP 등 야간 자동스윕 현금성 자산 감지 (예: NHKRCMA030, "CMA 어음", "CMA RP")
                if ticker.startswith("NHKRCMA") or ticker.startswith("RP") or "CMA" in name:
                    # 평가금액(eal_amt) 또는 잔고수량(rsdl_qty)을 현금 예수금으로 합산
                    cma_amt = float(item.get("eal_amt") or item.get("rsdl_qty") or 0.0)
                    cma_sweep_cash += cma_amt
                    continue

                # 일반 주식: 종목명, 종목코드, 수량(rsdl_qty: 체결기준 잔고수량 우선), 평단가(phs_pr), 현재가(now_pr)
                qty = float(item.get("rsdl_qty") if item.get("rsdl_qty") is not None else item.get("itg_bnc_qty", 0))
                if qty > 0:
                    holdings.append({
                        "ticker": ticker,
                        "name": name,
                        "quantity": qty,
                        "avg_price": float(item.get("phs_pr", 0)),
                        "current_price": float(item.get("now_pr", 0))
                    })

            deposit += cma_sweep_cash

            # Fallback: 일반 주식 보유가 없는 경우 인출가능금액(drn_pbl_amt)을 최소 보장
            # (야간 오토스윕 시점 차이 등으로 인한 CMA/수시입출금 잔액 증발 방지)
            if not holdings:
                drn_pbl = float(out_0.get("drn_pbl_amt", 0.0))
                if drn_pbl > deposit:
                    deposit = drn_pbl

            return {
                "deposit_krw": deposit,
                "holdings": holdings,
                # Preserve legacy totals; interest uses verified cash-return evidence.
                "cma_evidence": self._cma_evidence(data),
                "cma_diagnostics": self._cma_diagnostics(data)
            }, None

        except Exception as e:
            err_msg = str(e)
            if res is not None and res.status_code != 200:
                err_msg = getattr(res, "text", err_msg)
            print(f"Namuh API Account Balance Fetch Error for {masked}: {err_msg}")
            return None, err_msg

    @staticmethod
    def _cma_diagnostics(data):
        from logic.cma_diagnostics import balance_diagnostics
        return balance_diagnostics(data)

    @staticmethod
    def _cma_evidence(data):
        from datetime import datetime, timezone
        from logic.cma_interest import observe_balance
        return observe_balance(data, datetime.now(timezone.utc))

    def fetch_overseas_account_balance(self, account_no: str):
        """
        해외(미국) 주식 위탁 계좌의 잔고 및 외화(USD)/원화 예수금을 조회합니다.

        Args:
            account_no (str): 조회할 계좌번호 (하이픈 포함/제외 무관)

        Returns:
            Tuple[dict | None, str | None]: (원화/외화 예수금 및 보유종목 리스트, 에러메시지)
        """
        url = f"{self.base_url}/gbstock/inquiry/v1/balance"
        body = {
            "Input_0": {
                "act_no": str(account_no).replace("-", ""),
                "qut_iqr_dit_cd": "9",
                "fc_sec_trd_nat_cd": "200", # 200: 미국
                "cur_cd": "USD",
                "xns_dit_cd": "0"
            }
        }
        masked = self._mask_account_no(account_no)
        res = None

        try:
            res, _err_data, token_err = self._post_with_token_retry(url, body, timeout=5)
            if token_err or res is None:
                return None, token_err or "토큰 발급 실패"
            if res.status_code != 200:
                print(f"Namuh API Overseas Balance Error for {masked}: {getattr(res, 'text', '')}")
            res.raise_for_status()
            data = res.json()

            # 예수금 (외화 예수금 fc_dca + 미결제정산금액 fc_ny_stl_xcl_amt로 체결기준 반영)
            # 주의: Output_0의 krw_dca는 별도 원화가 아니라 외화예수금(fc_dca)의 환율 환산 평가액이므로 원화예수금으로 취급하지 않음
            out_0 = data.get("Output_0", {})
            deposit_usd = float(out_0.get("fc_dca", 0)) + float(out_0.get("fc_ny_stl_xcl_amt", 0))

            # 해외주식 잔고 (체결기준 cns_bse_bnc_qty, 원화/외화 평단가 및 매입환율)
            out_1 = data.get("Output_1", [])
            holdings = []
            for item in out_1:
                qty = float(item.get("cns_bse_bnc_qty", 0))
                if qty > 0:
                    holdings.append({
                        "ticker": item.get("iem_cd", ""),
                        "name": item.get("iem_nm", ""),
                        "quantity": qty,
                        "avg_price": float(item.get("phs_uit_pr", 0)),
                        "current_price": float(item.get("end_pr", 0)),
                        "avg_price_usd": float(item.get("fc_phs_uit_pr", 0)),
                        "current_price_usd": float(item.get("fc_sec_end_pr", 0)),
                        "buy_fx_rate": float(item.get("phs_xcg_rt", 0)),
                        "currency": item.get("cur_cd", "USD")
                    })

            return {
                "deposit_usd": deposit_usd,
                "holdings": holdings
            }, None

        except Exception as e:
            err_msg = str(e)
            if res is not None and res.status_code != 200:
                err_msg = getattr(res, "text", err_msg)
            print(f"Namuh API Overseas Balance Error for {masked}: {err_msg}")
            return None, err_msg
            
    def fetch_full_account_balance(self, account_no: str):
        """
        국내주식 잔고와 해외(미국)주식 잔고를 동시에 조회하여 통합 병합된 잔고 데이터를 반환합니다.

        Args:
            account_no (str): 조회할 계좌번호

        Returns:
            Tuple[dict | None, str | None]: (통합 예수금 및 보유종목 리스트, 에러메시지)
        """
        dom_data, err_msg = self.fetch_account_balance(account_no)
        if not dom_data:
            return None, err_msg
            
        ov_data, ov_err = self.fetch_overseas_account_balance(account_no)
        if ov_data:
            # 병합: 원화 예수금은 국내 잔고 API(dom_data)의 순수 원화 예수금(D+2 추정예수금)만 유지하여
            # 해외 API의 외화 환산액(krw_dca)으로 인한 원화/외화 예수금 이중 합산 방지
            dom_data["deposit_usd"] = ov_data.get("deposit_usd", 0.0)
            dom_data["holdings"].extend(ov_data.get("holdings", []))
        else:
            dom_data["deposit_usd"] = 0.0
            
        return dom_data, None

    @staticmethod
    def _clean_account_no(account_no: str) -> str:
        return "".join(ch for ch in str(account_no or "") if ch.isdigit())

    @classmethod
    def _mask_account_no(cls, account_no: str) -> str:
        digits = cls._clean_account_no(account_no)
        if len(digits) < 6:
            return "***"
        return f"{digits[:3]}****{digits[-3:]}"

    def _post_inquiry(
        self,
        path: str,
        input_0: dict,
        *,
        paginate: bool = False,
        list_key: str = "Output_0",
        max_pages: int = 10,
    ):
        """
        공통 읽기 전용 계좌/거래내역 조회 헬퍼.
        - 250ms 쓰로틀링(_throttle) 준수
        - 401 응답 시에만 토큰 1회 재발급 (429에서는 재발급 금지)
        - cts / cts_flag 응답 헤더 기반 연속조회 및 동일 cts 무한루프 차단
        - 데이터 0건 응답(Output 블록 부재, 13578/11512 등)은 빈 배열로 정상 반환
        """
        token = self.get_access_token()
        if not token:
            return None, "토큰 발급 실패"

        rows = []
        meta = {}
        prev_cts = ""
        next_cts = ""
        last_rsp_cd = ""
        last_rsp_msg = ""
        retried_auth = False

        page = 0
        while page < max(1, max_pages if paginate else 1):
            headers = {
                "content-type": "application/json;charset=utf-8",
                "Authorization": f"Bearer {token}",
            }
            if paginate and next_cts:
                headers["cts"] = next_cts

            try:
                self._throttle()
                res = requests.post(
                    f"{self.base_url}{path}",
                    headers=headers,
                    json={"Input_0": input_0},
                    timeout=10,
                    verify=False,
                )
            except Exception as exc:
                return None, f"네트워크 오류: {exc}"

            try:
                data = res.json()
            except Exception:
                data = {}

            if not retried_auth and self._is_invalid_token_response(res, data):
                retried_auth = True
                self._invalidate_token(token)
                token = self.get_access_token()
                if not token:
                    return None, "토큰 재발급 실패"
                continue

            last_rsp_cd = str(data.get("rsp_cd") or "")
            last_rsp_msg = str(data.get("rsp_msg") or "").strip()

            if res.status_code != 200:
                if last_rsp_cd in ("IGW40018", "IGW40011"):
                    return None, f"UNSUPPORTED_ACCOUNT:{last_rsp_cd}:{last_rsp_msg}"
                masked = self._mask_account_no(input_0.get("act_no", ""))
                print(f"Namuh Inquiry Error on {path} ({masked}): HTTP {res.status_code} {last_rsp_cd} {last_rsp_msg}")
                return None, f"{last_rsp_cd or res.status_code}: {last_rsp_msg or '나무 API 조회 실패'}"

            if page == 0 and isinstance(data.get("Output_0"), dict):
                meta = data["Output_0"]

            block = data.get(list_key)
            if isinstance(block, list):
                rows.extend(block)

            page += 1
            if not paginate:
                break
            cts_flag = str(res.headers.get("cts_flag") or "").strip().upper()
            candidate_cts = str(res.headers.get("cts") or "").strip()
            if cts_flag != "Y" or not candidate_cts or candidate_cts == prev_cts or candidate_cts == next_cts:
                break
            prev_cts = next_cts
            next_cts = candidate_cts

        return {
            "rows": rows,
            "meta": meta,
            "rsp_cd": last_rsp_cd,
            "rsp_msg": last_rsp_msg,
        }, None

    def fetch_account_list(self):
        """운영 토큰에 연결된 나무 API 허용 계좌 목록(/n2/acctinfo)을 조회합니다."""
        data, err = self._post_inquiry("/n2/acctinfo", {}, paginate=False, list_key="Output_0")
        if data is None:
            return None, err
        accounts = []
        for row in data["rows"]:
            acct_type = str(row.get("acct_type") or "")
            digits = self._clean_account_no(row.get("acct_no"))
            if digits and acct_type in ("01", "02", ""):
                accounts.append({"account_no": digits, "acct_type": acct_type})
        return accounts, None

    def fetch_total_transactions(self, account_no: str, start_dt: str, end_dt: str):
        """계좌 종합거래내역(HTS 8203)을 연속조회로 수집합니다 (CMA 오토스윕 미포함 iqr_rge_cd=1)."""
        payload = {
            "iqr_tp_cd": "1",
            "iqr_rge_cd": "1",
            "act_no": self._clean_account_no(account_no),
            "iqr_sta_dt": str(start_dt).replace("-", ""),
            "iqr_end_dt": str(end_dt).replace("-", ""),
            "iem_llf_cd": "00",
            "act_trd_dtl_cd": "00",
        }
        return self._post_inquiry("/common/inquiry/v1/totalTransaction", payload, paginate=True, list_key="Output_0")

    def fetch_deposit_withdrawals(self, account_no: str, start_dt: str, end_dt: str):
        """계좌 입출금·이체 내역(HTS 8207)을 연속조회로 수집합니다."""
        payload = {
            "iqr_tp_cd": "1",
            "act_no": self._clean_account_no(account_no),
            "iqr_sta_dt": str(start_dt).replace("-", ""),
            "iqr_end_dt": str(end_dt).replace("-", ""),
            "act_trd_dtl_cd": "01",
        }
        return self._post_inquiry("/common/inquiry/v1/depositWithdrawal", payload, paginate=True, list_key="Output_0")

    def fetch_kr_order_executions(self, account_no: str, orr_dt: str):
        """국내주식·ETF 일별 주문 체결내역(HTS 8110, 체결일 기준)을 조회합니다."""
        payload = {
            "orr_dt": str(orr_dt).replace("-", ""),
            "act_no": self._clean_account_no(account_no),
            "orr_mkt_cd": "00",
            "ost_cns_dit": "1",
        }
        return self._post_inquiry("/krstock/inquiry/v1/dailyOrderExecution", payload, paginate=True, list_key="Output_0")

    def fetch_gold_order_executions(self, account_no: str, orr_dt: str):
        """KRX 금현물 일별 주문 체결내역(체결일 기준)을 조회합니다."""
        payload = {
            "orr_dt": str(orr_dt).replace("-", ""),
            "act_no": self._clean_account_no(account_no),
            "orr_mkt_cd": "08",
            "ost_cns_dit": "1",
        }
        return self._post_inquiry("/krgold/inquiry/v1/goldExecution", payload, paginate=True, list_key="Output_0")

    def fetch_us_order_executions(self, account_no: str, orr_dt: str):
        """해외(미국) 주식·ETF 일별 체결 주문내역(미국 현지 주문일 기준)을 조회합니다."""
        payload = {
            "orr_dt": str(orr_dt).replace("-", ""),
            "act_no": self._clean_account_no(account_no),
            "sby_dit_cd": "0",
            "sot_dit": "0",
            "ost_cns_dit": "1",
        }
        return self._post_inquiry("/gbstock/inquiry/v1/unexecuted", payload, paginate=True, list_key="Output_0")

    def fetch_us_daily_transactions(self, account_no: str, start_dt: str, end_dt: str):
        """해외주식 일별거래내역(외화배당 세액·적용환율·결제 수수료 확인용)을 조회합니다."""
        payload = {
            "act_no": self._clean_account_no(account_no),
            "iqr_sta_dt": str(start_dt).replace("-", ""),
            "iqr_end_dt": str(end_dt).replace("-", ""),
            "act_trd_cfc_cd": "00",
            "iem_mlf_cd": "00001",
        }
        return self._post_inquiry("/gbstock/inquiry/v1/dailyTransaction", payload, paginate=True, list_key="Output_0")

nh_api_client = NamuhAPIClient()
