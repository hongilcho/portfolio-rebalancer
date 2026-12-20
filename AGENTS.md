# Portfolio Rebalancer — Antigravity Workspace Rules & Operating Guide

이 파일은 `portfolio-rebalancer` 저장소에서 Antigravity가 유지·보수·개발·배포를 수행할 때 **항상 준수해야 하는 프로젝트 규칙**입니다.

---

## 1. 로컬 개발 환경 (Windows)

- **Shell**: Windows PowerShell 5.1 (`&&` 대신 `;` 및 `$LASTEXITCODE` 사용)
- **Git 실행 경로**: `C:\Program Files\Git\cmd\git.exe` (PATH에 없을 수 있음)
- **Node/npm 실행**: PowerShell 실행 정책 회피를 위해 `npm.cmd` 사용 (`npm.cmd --prefix frontend test`)
- **Python**: `3.12.x`, 한글 출력 시 `$env:PYTHONIOENCODING='utf-8'`
- **PostgreSQL 17 로컬 바이너리**: `backups/local_validation/pgsql/bin/` (`pg_dump.exe`, `pg_restore.exe` 포함)
- **Git 제외 비공개 파일**: `.env`, `.streamlit/secrets.toml`, `backups/`, `.local-auto-buy/`, SSH 키 등은 절대 Git에 커밋하거나 로그/채팅에 비밀값을 출력하지 않습니다.

---

## 2. 필수 검증 명령어 (코드 변경 시)

코드 수정 후 커밋 전 아래 검증을 반드시 통과해야 합니다.

```powershell
# 백엔드 격리 회귀 테스트 (실제 운영 DB·외부 HTTP 차단, 912+ tests)
python -m pytest -q -p no:cacheprovider

# 프런트엔드 테스트·린트·프로덕션 빌드 (308+ tests, 0 lint warnings/errors)
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run lint
npm.cmd --prefix frontend run build
```

- `tests/conftest.py`는 운영 DB 연결과 외부 소켓/HTTP 호출을 차단합니다. 기본 `pytest`를 운영 DB에 연결해 통과시키지 않습니다.
- PostgreSQL 행 잠금·DDL·보안 권한 검증이 필요할 때는 운영 DB가 아닌 **격리 로컬 PostgreSQL** 또는 `scripts/local_rehearsal.py`를 사용합니다.

---

## 3. 운영 인프라 & 배포 규칙 (AWS Lightsail + Vercel + Supabase)

> 상세 배포·롤백 절차는 `docs/DEPLOYMENT_GUIDE.md`를 참조합니다.

- **백엔드 (AWS Lightsail 주운영)**:
  - 인스턴스: `portfolio-rebalancer` (`ap-southeast-2`, `micro_3_2`, 1GB RAM / Swap 없음, 고정 IP `16.178.67.107`)
  - 도메인: `https://portfolio-rebalancer-api.duckdns.org` (Caddy 2.11.7 HTTPS 리버스 프록시 → `127.0.0.1:8100`)
  - 서비스: `systemd` `portfolio-api.service` (`User=portfolio`, `--workers 1`, 환경파일 `/etc/portfolio-rebalancer/api.env`, 드롭인 `/etc/systemd/system/portfolio-api.service.d/cma-interest.conf`)
  - 릴리즈 구조: `/opt/portfolio-rebalancer/releases/<sha>` + `/opt/portfolio-rebalancer/current` 심볼릭 링크 원자 교체 후 `systemctl restart portfolio-api.service`
  - 서버 백업: `/var/backups/portfolio-rebalancer/<release-name>/` (`rollback.py`, DB 덤프, 검증 스냅샷)
- **프런트엔드 (Vercel)**: `https://portfolio-rebalancer-lemon.vercel.app` (`main` push 시 자동 배포, Root: `frontend`)
- **복구용 대기 백엔드 (Render)**: `https://portfolio-rebalancer-b9bl.onrender.com` (`PERFORMANCE_CLOSE_SCHEDULER_ENABLED=0` 유지)
- **핵심 배포 주의사항**:
  1. **`git push origin main`은 Vercel 프런트엔드만 배포하며 AWS 백엔드는 자동 배포되지 않습니다.** API 계약 변경 시 반드시 AWS 백엔드 배포·검증과 Vercel 배포 순서를 맞춥니다.
  2. **16시 종가 스케줄러 단일 실행 원칙**: 운영 환경에서는 AWS Lightsail 1곳만 `PERFORMANCE_CLOSE_SCHEDULER_ENABLED=1`이어야 합니다. 로컬 개발 서버나 대기 Render 인스턴스가 운영 DB에 붙을 때는 **반드시 `0`**으로 설정합니다.
  3. **배포 전 백업 필수**: 운영 배포 또는 스키마 변경 전 `python scripts/backup_database.py --pg-bin backups/local_validation/pgsql/bin`으로 읽기 전용 DB 덤프를 생성합니다.
  4. **단일 워커 & 메모리 제약**: 운영 서버는 1GB RAM / Swap 없음 / `--workers 1` 환경이므로 메모리 급증이나 블로킹 작업을 유발하지 않도록 주의합니다.

---

## 4. 회계·장부·보안 불변 원칙

1. **운영 DB 임의 변경 금지**: 테스트용 가짜 거래·입출금·잔고 정정을 운영 DB에 생성하지 않으며, 과거 거래/원가/배당을 추정치로 자동 덮어쓰기하지 않습니다.
2. **증권사 MTS 원가 일치성**: 보유자산 매입원가(평단가)는 원본을 보존하며, 배당금은 손익(`dividend_profit`, `total_profit`)에만 반영하고 총자산·예수금에 중복 가산하지 않습니다.
3. **원자성 & 멱등성**: 장부 쓰기(`trades`, `forex`, `nh_notices`, `ledger_adjustments`, `deposits`, `investments`, `cma`)는 단일 트랜잭션, 행 잠금, `bookkeeping_requests` 요청 ID 기반 멱등성을 유지해야 합니다.
4. **인증 & DB 보안**:
   - `ApiAuthenticationMiddleware`가 `/api/health`, `/api/auth/verify` 외 모든 엔드포인트를 보호합니다. 공개 `/docs`, `/openapi.json`을 켜지 않습니다.
   - CORS는 `APP_ALLOWED_ORIGINS` 명시 목록만 허용하며 와일드카드(`*`)를 사용하지 않습니다.
   - 운영 DB는 5개 스키마(`public`, `portfolio_cma`, `portfolio_execution`, `portfolio_security`, `portfolio_analytics`)와 `PORTFOLIO_DB_SECURITY_ENABLED=1`(RLS/권한 회수)을 유지합니다. 신규 테이블 추가 시 보안 보호 대상(`data/security_schema.py` 및 마이그레이션)을 함께 갱신합니다.
5. **로컬 작업 규칙**: 사용자 승인 없이 운영 서버(SSH)나 운영 DB에 쓰기 작업을 수행하지 않습니다.

---

## 5. 핵심 참고 문서 인덱스

작업 주제에 해당하는 문서를 먼저 읽고 기존 설계와 계약을 확인하세요.

| 주제 | 문서 경로 |
| :--- | :--- |
| 전체 구조·모듈 맵 | `PROJECT_STRUCTURE.md` |
| AWS Lightsail·Vercel 배포 & 롤백 | `docs/DEPLOYMENT_GUIDE.md` |
| 수익률·총자산·거래 취소 기준 | `docs/ACCOUNTING_CHANGES.md` |
| 장부 입력·정정·멱등성 보호 | `docs/bookkeeping-integrity.md` |
| 16시 종가 기준 기간 성과 & 스케줄러 | `docs/closing-performance.md` |
| 달러 취득원가 원장 & 환전 | `docs/USD_COST_LEDGER.md` |
| FastAPI 인증 & Supabase RLS 보안 | `docs/security-hardening.md` |
| 자산군 배분 & 리밸런싱 보호 정책 | `docs/asset-group-allocation-ko.md` |
| 실현손익 & 거래 수수료 | `docs/realized-gains-history-ko.md`, `docs/account-trading-fees-ko.md` |
| CMA 이자 회계 & 잔고 검토 | `docs/cma-account-profit-20261017-ko.md`, `docs/cma-balance-review-ko.md` |
| NH 알림톡 임포트 (매매·배당·출금) | `docs/NAMUH_MESSAGE_IMPORT.md`, `docs/nh-dividend-receipts-ko.md`, `docs/foreign-dividend-receipts-ko.md`, `docs/nh-cash-transfers.md` |
| 종목별 수익률 & 가상자산 16시 이력 | `docs/holding-history-ko.md`, `docs/crypto-1600-history-ko.md` |
| 투자 실행 워크플로우 & 로컬 리허설 | `docs/investment-execution-plan-ko.md`, `docs/local-rehearsal-ko.md` |
