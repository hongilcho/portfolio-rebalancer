# 🏛️ 자산 배분 포트폴리오 리밸런서 (Portfolio Rebalancer)
## 시스템 구조 및 아키텍처 명세서 (System Architecture & Structure)

> **최종 동기화 기준**: `2026-12-20` (커밋 `321c4b9`, 백엔드 912 tests / 프런트엔드 308 tests 검증 완료)
> 본 문서는 **다계좌·다중 포트폴리오 기반 자산 배분·장부 관리·성과 분석·투자 실행 시스템**의 최신 코드 구조, 모듈별 역할, 5개 PostgreSQL 스키마, AWS Lightsail 운영 아키텍처 및 상세 설계 문서 인덱스를 정리합니다.

---

## 1. 프로젝트 개요 (Overview)

- **목적**: 일반 위탁, ISA, 연금저축, IRP, CMA, 금현물, 정기예금 및 가상자산(업비트)을 다중 포트폴리오로 통합 관리하고, **증권사 MTS 원가 일치성**과 **감사 가능한 원자적 장부(Bookkeeping)**를 유지하면서 자산 배분·리밸런싱·성과 분석·투자 실행을 수행하는 개인 자산관리 플랫폼입니다.
- **핵심 기능 영역**:
  1. **포트폴리오 현황 & 통합 개요**: 단일 번들 API(`/api/dashboard/bundle`), 예금 포함/제외 토글, 원화/달러 통화 전환, 전체 포트폴리오·가상자산 합산 뷰
  2. **자산군 배분 & 리밸런싱**: 개별 종목 및 **자산군(Asset Group) 목표 비중**, 보호 종목(매수/매도 잠금), IRP 위험자산 70% 규제 검증, 계좌별 우선순위·납입한도 반영, 리밸런싱 계획 저장 및 진행률 추적
  3. **투자 실행 워크플로우 (`Tab8Execution`)**: 저장된 리밸런싱 계획을 기반으로 자금 버퍼·CMA 회수·입금·환전·체결 기록을 회차별로 연결 추적
  4. **원자적 장부 & NH 알림톡 임포트 (`Tab4History`)**: NH 카카오톡 국내 매수/매도·해외 매수·배당금·해외 배당(세금 포함)·출금/이체 알림 파싱, 달러 취득원가 원장(`USD Cost Ledger`), CMA 이자 회계, 거래 수수료 추정·정산, 감사 가능한 장부 정정, 예금 장부, 로컬 자동 임시저장
  5. **종가 기준 성과 분석 (`Tab6Analysis`)**: 매일 16:00 KRX 마감 종가 자동 스냅샷, 일별/월별/연별 기간 수익률 및 시간가중수익률(TWR), 실현손익 리포트, 종목별 수익률 히스토리, 가상자산 16시 기준 복원, 정기예금 만기 일정, 계좌별 배당 상세
  6. **보안 & 격리 검증**: HMAC-SHA256 12시간 Bearer 세션 인증, 명시적 CORS, Supabase 5개 스키마 RLS/권한 보호, 로컬 리허설 복사본 환경(`scripts/local_rehearsal.py`)

---

## 2. 전체 시스템 아키텍처

```mermaid
flowchart TB
    subgraph Client ["🖥️ 프론트엔드 (Vercel: portfolio-rebalancer-lemon.vercel.app)"]
        UI["React 19 + Vite 8 SPA"]
        Auth["Bearer Session (sessionStorage) & SWR Cache"]
        UI <--> Auth
    end

    subgraph AWS ["☁️ 백엔드 주운영 (AWS Lightsail: 16.178.67.107)"]
        Caddy["Caddy 2.11.7 (HTTPS / zstd / gzip)\nportfolio-rebalancer-api.duckdns.org"]
        FastAPI["FastAPI + Uvicorn (127.0.0.1:8100, --workers 1)\nportfolio-api.service (systemd)"]
        Security["ApiAuthenticationMiddleware & CORS"]
        Routers["22개 도메인 라우터 (backend/routers/)"]
        Schedulers["백그라운드 스케줄러\n- 16:00 KRX 종가 수집\n- CMA 이자 일일 정산"]
        Logic["35개 순수 금융·회계 로직 (logic/)"]
        Repos["30개 저장소 계층 (data/repositories/)"]

        Caddy --> FastAPI --> Security --> Routers
        FastAPI --> Schedulers
        Routers --> Logic
        Routers --> Repos
        Schedulers --> Logic
        Schedulers --> Repos
    end

    subgraph Storage ["🗄️ 데이터베이스 (Supabase PostgreSQL 17.6)"]
        Postgres[("5개 스키마 (RLS 활성)\n- public\n- portfolio_cma\n- portfolio_execution\n- portfolio_security\n- portfolio_analytics")]
        ConnPool["ThreadedConnectionPool\n(Supavisor 6543 / DDL·백업 5432)"]
        Repos <--> ConnPool <--> Postgres
    end

    subgraph External ["🌐 외부 시세 & 증권 API"]
        Naver["네이버 금융 JSON API (1순위)"]
        Namuh["NH투자증권 Namuh PLUG API (2순위 / 금현물 1순위)"]
        Yahoo["Yahoo Finance / yfinance (3순위 / 일봉)"]
        Upbit["Upbit Open API (가상자산)"]

        Logic <--> Naver
        Logic <--> Namuh
        Logic <--> Yahoo
        Logic <--> Upbit
    end

    Client <== "HTTPS + Bearer Token" ==> Caddy
```

---

## 3. 디렉토리 및 모듈 상세 구조

### 3.1 백엔드 (`backend/`)
- **엔트리포인트 & 코어 서비스**:
  - `main.py`: FastAPI 앱, lifespan(DB 초기화·보안 검증·시세/배당 워밍업·종가/CMA 스케줄러), Server-Timing·인증·CORS 미들웨어
  - `config.py`: 환경변수 및 로컬 설정 파일 로더 (`PORTFOLIO_LOAD_CONFIG_FILES=0` 지원)
  - `security.py`: `ItsDangerous` 기반 12시간 Bearer 세션, 로그인 시도 제한(Rate Limit), `ApiAuthenticationMiddleware`, 명시적 CORS
  - `services.py`: `MarketStateService` (인메모리 + `market_cache` 백그라운드 갱신 캐시)
  - `valuation_service.py`, `performance_valuation.py`, `holding_history_capture.py`, `execution_models.py`: 평가·성과·종목 히스토리·투자 실행 오케스트레이션
  - `close_performance.py`, `cma_interest.py`: 16:00 KRX 종가 수집 및 CMA 이자 정산 스케줄러
- **22개 REST API 라우터 (`backend/routers/`)**:
  - 핵심 현황: `auth.py`, `dashboard.py`, `portfolios.py`, `accounts.py`, `assets.py`, `holdings.py`, `market.py`, `system.py`
  - 리밸런싱·실행: `rebalance.py`, `plans.py`, `investments.py`
  - 장부·거래·알림: `trades.py`, `forex.py`, `nh_notices.py`, `activity.py`, `ledger_adjustments.py`, `deposits.py`, `sync.py`
  - CMA·성과·가상자산: `cma.py`, `cma_diagnostics.py`, `performance.py`, `crypto.py`

### 3.2 데이터 계층 (`data/`)
- **연결 & 스키마 관리**:
  - `connection.py`, `data_manager.py`, `repository_context.py`, `enums.py`, `normalization.py`, `nh_api.py`, `cma_nh.py`
  - 스키마 모듈 (5개 영역): `schema.py` (`public`), `usd_schema.py`, `workflow_schema.py`, `cma_schema.py` (`portfolio_cma`), `investment_schema.py` (`portfolio_execution`), `security_schema.py` (`portfolio_security`), `analytics_schema.py` (`portfolio_analytics`)
- **30개 도메인 Repository (`data/repositories/`)**:
  - 기본 엔티티: `portfolios.py`, `accounts.py`, `assets.py`, `holdings.py`, `market_cache.py`, `snapshots.py`
  - 거래·장부·정정: `trades.py`, `trade_costs.py`, `bookkeeping.py`, `forex.py`, `nh_notices.py`, `dividend_receipts.py`, `foreign_dividends.py`, `activity.py`, `ledger_adjustments.py`, `deposits.py`, `cash_return.py`
  - 성과·실현손익·이력: `performance.py`, `close_jobs.py`, `realized.py`, `realized_openings.py`, `holding_history.py`, `holding_history_batch.py`
  - CMA·배분·실행·가상자산: `cma.py`, `allocations.py`, `plans.py`, `investments.py`, `execution_confirmations.py`, `crypto.py`, `crypto_history.py`

### 3.3 순수 도메인·금융공학 로직 (`logic/`)
- **시세·프로바이더 (`logic/market_providers/` 포함)**: `price_fetcher.py`, `refreshing_cache.py`, `crypto_price_fetcher.py`, `crypto_numbers.py`, `closing_prices.py`, `close_calendar.py` (`exchange-calendars` + KRX 임시휴장/수능일 지연)
- **평가·배당·실현손익**: `portfolio_valuation.py`, `holding_valuation.py`, `overview_valuation.py`, `dividend_calculator.py`, `dividend_fetcher.py`, `dividend_quantity.py`, `dividend_receipts.py`, `realized_gains.py`, `realized_opening.py`, `realized_presentation.py`
- **배분·리밸런싱·투자 실행**: `asset_allocation.py`, `rebalance_calculator.py`, `rebalance_steps.py`, `group_rebalance.py`, `investment_execution.py`
- **회계·원장·수수료·CMA**: `trade_accounting.py`, `trade_entry.py`, `trading_fees.py`, `usd_cost.py`, `ledger_reconciliation.py`, `cma_interest.py`, `cma_policy.py`, `cma_reconciliation.py`, `cma_statement.py`, `cma_diagnostics.py`
- **성과·종목/가상자산 이력**: `period_performance.py`, `holding_history.py`, `holding_history_evidence.py`, `crypto_history.py`

### 3.4 프런트엔드 (`frontend/src/`)
- **코어**: `App.jsx`, `main.jsx`, `index.css`, `utils/api.js` 등 30+ 유틸·훅
- **11개 컴포넌트 영역 (`frontend/src/components/`)**:
  - `Portfolios/`: 전체 포트폴리오 통합 요약·비교·차트
  - `Tab1Dashboard/`: 포트폴리오 현황, KPI 카드, 도넛 차트, 자산군/종목별 표, 계좌 상세
  - `Tab2Accounts/`: 계좌별 독립 개요 및 모바일 최적화 뷰
  - `Tab2Weights/`: 목표 비중 및 자산군 배분·보호 정책 설정
  - `Tab3Rebalance/`: 리밸런싱 플랜 산출, 저장 계획(`SavedPlans`), 이체 가이드
  - `Tab4History/`: NH 알림톡 임포트, 수동 매매 묶음, 달러 원장, 외부 입출금, 장부 정정, 예금 장부, 활동 내역
  - `Tab5Crypto/`: 업비트 가상자산 대시보드 및 16시 기준 성과 차트
  - `Tab5Settings/`: 계좌/종목 관리, 수수료 설정, 백업(인증 ZIP), 시스템 진단
  - `Tab6Analysis/`: 기간 성과(일/월/연 TWR), 실현손익 리포트, 종목별 수익률 그래프, 배당 상세, 정기예금 만기
  - `Tab8Execution/`: 투자 실행 워크플로우(자금 준비·CMA 회수·체결 연결)
  - `common/`: 차트, 모달, 상태 배지, 공용 입력 컴포넌트

### 3.5 보안 마이그레이션 & 검증 스크립트
- `migrations/security/`: Supabase 테이블 RLS·권한 적용/조회/롤백 SQL
- `scripts/`: 읽기 전용 DB 백업(`backup_database.py`), 로컬 리허설 복사/실행/초기화(`clone_local_rehearsal.py`, `local_rehearsal.py`, `reset_local_rehearsal.py`), 주제별 PostgreSQL 정합성 검증 스크립트(`verify_*.py`)

---

## 4. 테스트 및 품질 보증 (QA)

- **백엔드 (`tests/`)**: `python -m pytest -q -p no:cacheprovider` — **912 passed, 5 skipped** (외부 HTTP 및 운영 DB 접근을 원천 차단한 격리 회귀 테스트)
- **프런트엔드 (`frontend/tests/`)**: `npm.cmd --prefix frontend test` — **308 passed, 0 failed** (Node native test runner)
- **린트 & 빌드**: `oxlint` 0 warnings / 0 errors (188 files), `vite build` 1초 미만 번들링

---

## 5. 상세 설계 문서 인덱스 (`docs/`)

각 도메인별 상세 정책, 수식, 마이그레이션 기준은 아래 문서를 참조합니다.

- **배포·보안·운영**:
  - [DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md): AWS Lightsail·Vercel·Supabase·Render 운영 및 롤백 가이드
  - [security-hardening.md](docs/security-hardening.md): Bearer 세션 인증 및 Supabase RLS/권한 보호 명세
  - [local-rehearsal-ko.md](docs/local-rehearsal-ko.md): 운영 DB 복사본 기반 격리 로컬 리허설 환경 사용법
  - [PREDEPLOY_VERIFICATION.md](docs/PREDEPLOY_VERIFICATION.md), [BRANCH_MANAGEMENT_STRATEGY.md](docs/BRANCH_MANAGEMENT_STRATEGY.md)
- **회계·장부·세금**:
  - [ACCOUNTING_CHANGES.md](docs/ACCOUNTING_CHANGES.md): 수익률·총자산 정의 및 거래 삭제 현금 역반영
  - [bookkeeping-integrity.md](docs/bookkeeping-integrity.md): 장부 입력·정정·멱등성(`bookkeeping_requests`) 보호 규칙
  - [ledger-corrections.md](docs/ledger-corrections.md): 감사 가능한 잔고 대조 및 장부 정정
  - [USD_COST_LEDGER.md](docs/USD_COST_LEDGER.md): 계좌별 달러 취득원가 및 환전 원장
  - [account-trading-fees-ko.md](docs/account-trading-fees-ko.md): 계좌별 거래 수수료 추정 및 정산
  - [cma-account-profit-20261017-ko.md](docs/cma-account-profit-20261017-ko.md), [cma-balance-review-ko.md](docs/cma-balance-review-ko.md): CMA 이자 회계 및 잔고 검토
- **알림톡 임포트 & 배당**:
  - [NAMUH_MESSAGE_IMPORT.md](docs/NAMUH_MESSAGE_IMPORT.md): NH 카카오톡 체결 알림 파싱 규칙
  - [nh-dividend-receipts-ko.md](docs/nh-dividend-receipts-ko.md), [foreign-dividend-receipts-ko.md](docs/foreign-dividend-receipts-ko.md): 국내/해외 배당금 알림 임포트 및 세금·원가 처리
  - [nh-cash-transfers.md](docs/nh-cash-transfers.md): 출금 및 포트폴리오 간 원화 이체
- **성과·차트·자산 배분·투자 실행**:
  - [closing-performance.md](docs/closing-performance.md): 16:00 KRX 종가 수집 스케줄러 및 기간 성과/TWR
  - [realized-gains-history-ko.md](docs/realized-gains-history-ko.md), [realized-report-improvement-ko.md](docs/realized-report-improvement-ko.md): 실현손익 및 청산 이력
  - [holding-history-ko.md](docs/holding-history-ko.md), [crypto-1600-history-ko.md](docs/crypto-1600-history-ko.md): 종목별 수익률 그래프 및 가상자산 16시 이력
  - [asset-group-allocation-ko.md](docs/asset-group-allocation-ko.md): 자산군 목표 비중 및 리밸런싱 보호 정책
  - [investment-execution-plan-ko.md](docs/investment-execution-plan-ko.md), [PORTFOLIO_WORKFLOW.md](docs/PORTFOLIO_WORKFLOW.md): 투자 실행 워크플로우 및 포트폴리오 운용 흐름
  - [LOADING_IMPROVEMENTS.md](docs/LOADING_IMPROVEMENTS.md), [batched-loading-ko.md](docs/batched-loading-ko.md), [maintenance-refactor-2-6-ko.md](docs/maintenance-refactor-2-6-ko.md): 성능·로딩 최적화 및 유지보수 리팩토링 이력
