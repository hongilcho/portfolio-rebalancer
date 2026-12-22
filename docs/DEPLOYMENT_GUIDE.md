# 🚀 Portfolio Rebalancer — 운영 배포 아키텍처 및 관리 가이드 (Deployment Guide)

> **최종 확인 기준**: `2026-12-20` (실운영 AWS Lightsail 서버 읽기 전용 점검 완료)
> 본 문서는 **AWS Lightsail (주운영 백엔드)**, **Vercel (프런트엔드)**, **Supabase (5개 스키마 PostgreSQL DB)**, **Render (비상 복구용 대기 백엔드)**의 실제 운영 설정, 안전 배포 절차 및 롤백 가이드를 정의합니다.

---

## 1. 운영 인프라 한눈에 보기

| 구성 요소 | 플랫폼 / 위치 | 실제 운영 주소 / 스펙 | 비고 |
| :--- | :--- | :--- | :--- |
| **프런트엔드** | Vercel (Edge SPA) | `https://portfolio-rebalancer-lemon.vercel.app` | `main` push 시 자동 배포 (`frontend/` 루트) |
| **백엔드 (주운영)** | AWS Lightsail (`ap-southeast-2`) | `https://portfolio-rebalancer-api.duckdns.org` | 인스턴스 `portfolio-rebalancer`, 고정 IP `16.178.67.107`, `micro_3_2` (2vCPU / 1GB RAM / 40GB SSD / Swap 없음) |
| **데이터베이스** | Supabase PostgreSQL 17.6 | `aws-1-ap-northeast-2.pooler.supabase.com` | 앱 런타임: Transaction Pooler `6543`, 백업/DDL: Session Pooler `5432` (`sslmode=require`) |
| **대기 백엔드** | Render (Fallback) | `https://portfolio-rebalancer-b9bl.onrender.com` | 비상 복구용 대기 (`PERFORMANCE_CLOSE_SCHEDULER_ENABLED=0`) |

> **중요**: `git push origin main`은 **Vercel 프런트엔드만 배포**하며 AWS Lightsail 백엔드는 자동 배포되지 않습니다. API 스펙이 변경되는 릴리즈는 반드시 **백엔드 배포·검증 → 프런트엔드 배포** 순서를 지켜야 합니다.

---

## 2. 주운영 백엔드: AWS Lightsail (`portfolio-rebalancer`)

2026년 10월 11일 Render에서 AWS Lightsail로 프로덕션 이전(Cutover)을 완료했습니다.

### 2.1 서버 런타임 및 디렉터리 구조
- **OS / 런타임**: Ubuntu 24.04 LTS, Python `3.12.3`, Caddy `2.11.7`
- **릴리즈 디렉터리**: `/opt/portfolio-rebalancer/releases/<sha>` (공유 가상환경 `.venv`)
- **활성 심볼릭 링크**: `/opt/portfolio-rebalancer/current` → 현재 활성 릴리즈 디렉터리 (내부 `RELEASE_SHA` 파일로 배포 커밋 기록)
- **비공개 환경변수**: `/etc/portfolio-rebalancer/api.env` (`root:root`, `0600` 권한)
- **영속 상태/캐시**: `/var/lib/portfolio-rebalancer`
- **서버 측 릴리즈 백업**: `/var/backups/portfolio-rebalancer/<release-name>/` (DB 덤프, `before.json`, `rollback.py` 포함)

### 2.2 `systemd` 서비스 구성 (`/etc/systemd/system/portfolio-api.service`)
- **실행 계정**: 전용 비권한 계정 `portfolio:portfolio`
- **실행 명령**:
  ```bash
  /opt/portfolio-rebalancer/current/.venv/bin/python -m uvicorn backend.main:app \
    --host 127.0.0.1 --port 8100 --workers 1 \
    --proxy-headers --forwarded-allow-ips 127.0.0.1
  ```
- **하드닝 설정**: `ProtectSystem=strict`, `ProtectHome=true`, `NoNewPrivileges=true`, `PrivateTmp=true`, `UMask=0077`, `ReadWritePaths=/var/lib/portfolio-rebalancer`, `Restart=on-failure`
- **드롭인 설정** (`/etc/systemd/system/portfolio-api.service.d/cma-interest.conf`):
  ```ini
  [Service]
  Environment="CMA_INTEREST_ENABLED=1" "CMA_INTEREST_WRITES_ENABLED=1" "CMA_DIAGNOSTICS_ENABLED=0"
  ```
- **단일 워커 제약 (`--workers 1`)**: 인메모리 시세 캐시, 로그인 시도 제한(Rate Limit), 16시 종가 스케줄러 및 1GB RAM(Swap 없음) 환경을 고려해 단일 워커를 유지합니다.

### 2.3 리버스 프록시 (`/etc/caddy/Caddyfile`)
```caddyfile
portfolio-rebalancer-api.duckdns.org {
    encode zstd gzip
    header X-Content-Type-Options nosniff
    header Referrer-Policy no-referrer
    reverse_proxy 127.0.0.1:8100
}
```
- 외부 공개 포트는 `80`/`443`(Caddy) 및 관리 IP 제한 `22`(SSH)뿐이며, FastAPI(`127.0.0.1:8100`)와 Caddy Admin(`127.0.0.1:2019`)은 루프백으로 격리됩니다.

### 2.4 운영 백엔드 환경변수 키 목록 (`/etc/portfolio-rebalancer/api.env`)

| 변수명 | 필수 | 설명 |
| :--- | :---: | :--- |
| `SUPABASE_URL` | **필수** | Supabase PostgreSQL 연결 문자열 (트랜잭션 풀러 `6543`, `sslmode=require`) |
| `APP_PASSWORD` | **필수** | 대시보드 로그인 비밀번호 (미설정 시 서버 기동 중단) |
| `APP_SESSION_SECRET` | **필수** | 32자 이상 무작위 HMAC-SHA256 세션 서명 키 (`APP_PASSWORD`와 별개) |
| `APP_ALLOWED_ORIGINS` | **필수** | 허용 프런트엔드 출처 (`https://portfolio-rebalancer-lemon.vercel.app`, 와일드카드 금지) |
| `PORTFOLIO_LOAD_CONFIG_FILES` | **필수** | 운영 서버는 `0` (로컬 `.env` / `secrets.toml` 로딩 차단) |
| `PORTFOLIO_DB_SECURITY_ENABLED` | **필수** | 운영 서버는 `1` (시작 시 RLS/권한 보안 검증 활성화) |
| `PERFORMANCE_CLOSE_SCHEDULER_ENABLED` | **필수** | AWS 주운영 서버만 `1` (로컬·Render 대기는 반드시 `0`) |
| `PORTFOLIO_MCP_READONLY_TOKEN` | 선택 | 원격 MCP(`/mcp`, Streamable HTTP) 및 `/api/readonly/*` 전용 32자+ 읽기 전용 Bearer 토큰 (`APP_PASSWORD`/`APP_SESSION_SECRET`와 분리) |
| `NAMUH_APP_KEY` / `NAMUH_APP_SECRET` | 선택 | NH투자증권 Namuh PLUG Open API 키/시크릿 |

### 2.5 SSH 접속 관리
- 호스트: `ubuntu@16.178.67.107`
- 접속 헬퍼 및 고정 호스트 키: `backups/aws_migration/remote.py`, `backups/aws_migration/known_hosts` (Git 제외 영역)
- 개인키 경로와 `StrictHostKeyChecking=yes` 검증을 생략하지 않습니다.

---

## 3. 프런트엔드 배포: Vercel (Edge SPA)

- **GitHub 연결**: `https://github.com/hongilcho/portfolio-rebalancer` (`main` 브랜치)
- **Root Directory**: `frontend`
- **Framework / Build**: Vite 8.2 + React 19.2 / `npm run build` / Output: `dist`
- **SPA 리라이트**: `frontend/vercel.json`에서 모든 경로를 `/index.html`로 라우팅
- **필수 환경변수** (Config 유형, Production & Preview):
  - `VITE_API_BASE_URL` = `https://portfolio-rebalancer-api.duckdns.org`
  - *(비밀값 `APP_SESSION_SECRET`, `SUPABASE_URL` 등은 절대 Vercel에 등록하지 않습니다.)*

---

## 4. 데이터베이스: Supabase PostgreSQL 17.6

- **호스트**: `aws-1-ap-northeast-2.pooler.supabase.com` (프로젝트 Ref: `skeihahzseeyglvlprbe`)
- **운영 스키마 (5개)**:
  1. `public`: 핵심 포트폴리오·계좌·자산·보유·거래·배당·성과·알림톡·예금·수수료 테이블
  2. `portfolio_cma`: CMA 이자 회계 및 정산 상태
  3. `portfolio_execution`: 투자 실행 회차 및 계획 연동
  4. `portfolio_security`: 보안 마이그레이션 메타데이터 및 롤백 스냅샷 (`migrations/security/`)
  5. `portfolio_analytics`: 종목별 수익률 히스토리 및 분석 스냅샷
- **보안 정책**: Supabase Data API 비활성 유지, 앱 전체 테이블 RLS 활성화 및 `PUBLIC`/`anon`/`authenticated`/`service_role` 권한 회수 (`docs/security-hardening.md` 참조).

---

## 5. 표준 안전 배포 및 롤백 절차

### 5.1 배포 전 필수 체크리스트
1. **로컬 회귀 검증 통과**:
   ```powershell
   python -m pytest -q -p no:cacheprovider
   npm.cmd --prefix frontend test
   npm.cmd --prefix frontend run lint
   npm.cmd --prefix frontend run build
   ```
2. **운영 DB 읽기 전용 백업 생성** (PostgreSQL 17 `pg_dump` 사용):
   ```powershell
   python scripts/backup_database.py --pg-bin backups/local_validation/pgsql/bin
   ```
   생성 위치: `backups/predeploy_<UTC타임스탬프>/database.dump` + `metadata.json`
3. **스키마/보안 변경 포함 시**: 격리 로컬 PostgreSQL에서 DDL 재실행·행 잠금·롤백 검증 선행.

### 5.2 AWS Lightsail 백엔드 Atomic 릴리즈 절차
기존 릴리즈 스크립트(`backups/asset-group-release-20261128/run_release.py` 패턴)를 기준으로 수행합니다:
1. **Preflight & 서버 백업**: `/var/backups/portfolio-rebalancer/<release>/`에 현재 DB 스냅샷 해시, 환경파일 해시, `rollback.py` 생성.
2. **새 릴리즈 디렉터리 준비**: `/opt/portfolio-rebalancer/releases/<sha>` 생성, `.venv` 심볼릭 링크 연결 (`requirements.txt` 변경 시 새 `.venv` 구성), `RELEASE_SHA` 기록 및 문법 컴파일 검증.
3. **원자적 심볼릭 링크 교체 및 재시작**:
   ```bash
   ln -sfn /opt/portfolio-rebalancer/releases/<sha> /opt/portfolio-rebalancer/current.next
   mv -Tf /opt/portfolio-rebalancer/current.next /opt/portfolio-rebalancer/current
   sudo systemctl restart portfolio-api.service
   ```
4. **배포 후 검증**:
   - `GET /api/health` (로컬 `127.0.0.1:8100` 및 공개 `https://portfolio-rebalancer-api.duckdns.org/api/health`) `200 OK`
   - 비인가 요청 `401 Unauthorized` 차단 확인 및 로그인 후 주요 조회 검증
   - `systemctl show portfolio-api.service -p ActiveState -p SubState -p NRestarts` (`active`/`running`/`0`)
   - 보호 대상 테이블 행 해시·보안 설정·시퀀스 불변 확인

### 5.3 장애 시 롤백 절차
- **AWS 백엔드 즉시 롤백**: 해당 릴리즈 백업 폴더의 `rollback.py` 실행 (이전 릴리즈 디렉터리로 `/opt/portfolio-rebalancer/current` 원복 후 `portfolio-api.service` 재시작).
- **Vercel 프런트엔드 롤백**: Vercel 대시보드 `Deployments`에서 직전 정상 배포를 **Promote to Production** 실행.
- **비상 시 Render 대기 서버 전환**:
  1. AWS에서 `PERFORMANCE_CLOSE_SCHEDULER_ENABLED=0` 설정 후 `portfolio-api.service` 중지 (중복 종가 수집 방지).
  2. Render(`srv-da1emte1egvs73akoong`)에서 `PERFORMANCE_CLOSE_SCHEDULER_ENABLED=1` 설정 후 재배포 및 `/api/health` 확인.
  3. Vercel `VITE_API_BASE_URL`을 `https://portfolio-rebalancer-b9bl.onrender.com`으로 전환 후 재배포.
- **주의**: 이미 반영된 실제 거래를 코드 롤백이나 과거 DB 덮어쓰기로 되돌리지 않습니다. DB 복원은 데이터 손상 사고에 한해 명시적 승인 후 진행합니다.

---

## 6. NH투자증권 API 및 외부 시세 연동 정책

- **3단계 시세 폴백**: 네이버 금융 JSON API(1순위) → NH투자증권 Namuh API(2순위, KRX 금현물 1순위) → Yahoo Finance(3순위).
- **고정 IP 이점**: AWS Lightsail은 고정 공인 IP(`16.178.67.107`)를 사용하며, NH API 토큰 발급이나 계좌 동기화가 실패하더라도 시세/배당/대시보드는 네이버·Yahoo 폴백으로 정상 동작합니다.
- **오류 로그 확인**:
  - AWS 백엔드: `sudo journalctl -u portfolio-api.service -n 100 --no-pager`
  - Caddy: `sudo journalctl -u caddy.service -n 50 --no-pager`
  - Vercel: Vercel 대시보드 `Logs` 탭
