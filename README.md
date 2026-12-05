# Escrow · 안전거래 서비스

개인 간 중고·안전거래의 핵심 흐름(거래 등록 → 초대 참여 → 입금 확인 → 운송장 등록 → 구매확정/취소)과 **3대 품질 속성 시나리오(QAS-01 신뢰성 · QAS-02 정합성 · QAS-03 가용성·복구)**를 구현하고, 실시간 서버·성능 모니터링 및 브라우저 주도 E2E 네트워크 검증 대시보드까지 통합한 에스크로 시스템입니다.

---

## 공개 라이브 데모

- **고정 HTTPS 주소**: **https://tml-lab-rtx5090.ison-krait.ts.net** (Tailscale Funnel 고정 HTTPS)
- **운영 · 배포 문서**: [공개 데모 운영 안내](docs/PUBLIC-DEMO.md) · [배포 검증](docs/test-results/public-demo-20261203/REPORT.md) · [Supabase DB 이전 검증](docs/test-results/supabase-20261203/REPORT.md)
- **주의**: 은행·택배는 모의(테스트) 시스템이며 실제 결제·송금·배송은 발생하지 않습니다.

---

## 시스템 아키텍처

```text
Browser (Next.js App · @supabase/supabase-js)
   │  HTTPS (Tailscale Funnel)
   ▼
Next.js 16 Frontend (127.0.0.1:18100, /api/* reverse proxy)
   │
   ▼
FastAPI Backend (127.0.0.1:18101, app.public_demo:app / app.main:app)
   ├── Supabase Auth JWKS (ES256/RS256) JWT 검증 + 로컬 HttpOnly 쿠키/CSRF 폴백
   ├── Supabase PostgreSQL 17 (escrow_customer 전용 스키마, TLS verify-full) / 로컬 SQLite
   └── Admin Telemetry (CPU · RAM · GPU · Disk · API 지연) + QAS-01/02/03 격리 샌드박스
```

---

## 화면 및 라우트 구성

| 경로 | 설명 |
| --- | --- |
| `/` | 서비스 소개, 구매자·판매자 이용 흐름 안내, FAQ |
| `/account` | **Supabase Auth** 이메일/비밀번호 회원가입·로그인, 소셜 OAuth(설정 시), 관리자 로그인 |
| `/auth/callback` | Supabase Auth PKCE(이메일 인증 / OAuth) 콜백 처리 |
| `/transactions` | 내 거래 등록·목록 조회, 초대 링크 생성, 테스트 입금, 운송장 등록, 구매확정·취소 |
| `/join?token=…` | 초대받은 상품·금액 확인, 로그인 후 배송지 입력 및 거래 참여 |
| `/admin` | **관리자 전용 대시보드** (관리자 로그인 시 우상단 헤더 `관리자 대시보드` 버튼 표시) |
| `/demo/qas-01`, `/qas-03` | 로컬 개발용 개별 QAS 기술 시연 페이지 *(공개 데모 모드에서는 홈으로 리디렉션)* |

---

## 주요 기능

### 1. 사용자 안전거래 흐름
1. 판매자가 회원가입·로그인 후 `/transactions`에서 상품명·설명·금액을 등록하고 초대 링크를 생성합니다.
2. 구매자가 초대 링크(`/join?token=…`)로 접속해 로그인 및 배송지 정보를 입력하고 거래에 참여합니다.
3. 구매자가 **테스트 입금하기**를 실행하면 테스트 은행 입금을 확인하고 `DEPOSIT_CONFIRMED` 상태로 전환합니다.
4. 판매자가 택배사와 8–20자리 테스트 운송장 번호를 등록합니다 (`WAYBILL_REGISTERED`).
5. 구매자가 **구매확정**하면 테스트 은행에 대금 지급을 정확히 1회 요청하고 거래를 완료합니다 (`COMPLETED`). 중복 요청에도 이중 지급은 발생하지 않습니다.
6. 운송장 등록 전에는 참여자가 거래를 취소할 수 있으며, 입금 확인 후 취소 시 테스트 환불이 1회 실행됩니다.

### 2. 인증 구조 (Supabase Auth + 관리자 + 로컬 폴백)
- **Supabase Auth (공개 데모 기본)**:
  - 프런트엔드는 `@supabase/supabase-js`(PKCE)로 인증하며, `NEXT_PUBLIC_SUPABASE_URL`/`NEXT_PUBLIC_SUPABASE_ANON_KEY` 또는 런타임 `GET /api/customer/auth/config`에서 설정을 로드합니다.
  - 백엔드는 `Authorization: Bearer <JWT>`를 Supabase JWKS(`ES256`/`RS256`)로 검증하고(`iss`, `aud`, `exp`, `sub` 강제), `customer_auth_identities` 테이블로 기존 계정·거래와 안전하게 연결합니다(`email_verified === true`일 때만 기존 이메일 계정 연동 허용).
- **로컬 쿠키/CSRF 인증 (로컬 개발 폴백)**:
  - Supabase 키가 미설정된 로컬 환경에서는 scrypt 해시 비밀번호 + `HttpOnly` 세션 쿠키 + `X-CSRF-Token` 및 `Origin` 검증으로 동작합니다.
- **관리자 전용 인증**:
  - `/account` 로그인 화면에서 관리자 계정(기본 `admin` / `admin1234`, `ADMIN_USERNAME`·`ADMIN_PASSWORD`로 변경 가능)으로 로그인하면 `HttpOnly` 관리자 세션이 발급되며, 우상단에 **관리자 대시보드** 진입 버튼이 나타납니다.
  - 내부 예약 이메일(`admin@escrow.local`)은 일반 회원가입 및 Supabase Bearer 연동에서 차단됩니다.

### 3. 관리자 대시보드 (`/admin`) & QAS-01/02/03 검증
- **실시간 서버 모니터** (3초 자동 갱신 · 일시정지 토글): 호스트 OS/업타임/Load Average, **CPU**(모델·코어/스레드·사용률), **RAM**, **GPU**(`nvidia-smi` 모델·VRAM·사용률·온도), **Disk**, DB 엔진
- **서비스 · 성능 지표**: 누적 사용자, 활성 세션, 거래 현황 및 상태별 분포, 누적 거래액, 최근 API/거래 평균·p50·p95·최대 지연 및 오류율
- **QAS-01 / QAS-02 / QAS-03 통합 테스트 러너** *(모든 테스트는 운영 DB와 완전히 격리된 임시 샌드박스에서 실행)*:

| 시나리오 | 검증 목표 | 서버 내부 검증 | 브라우저 주도 E2E 네트워크 테스트 |
| --- | --- | --- | --- |
| **QAS-01 (신뢰성)** | 반품 마감 직전 운송장 접수와 자동 지급 경합 시 전건 보류(`HOLD`), 이중 지급 0건, 200ms 이내 판정 | 100건 표준 / 1,000건 스트레스 | 브라우저가 실제 HTTPS 요청 **30건** 병렬 발사 |
| **QAS-02 (정합성)** | 판매자 운송장 등록 vs 구매자 취소 동시 경합 시 단일 승자 보장, 이중 실행 0건 | 50건 동시 경합 | 브라우저가 `waybill`+`cancel` **20건(40요청)** 동시 `Promise.all` 경합 발사 |
| **QAS-03 (가용성·복구)** | 외부 은행 타임아웃·응답 유실·크래시 후 중복 지급 없이 전건 자동 복구 | 100건 장애·복구 | 브라우저가 장애 주입 결제확정 **20건** 병렬 발사 후 복구 검증 |

- E2E 네트워크 테스트는 **브라우저 체감 RTT (`avg/p50/p95/max`)**, **서버 처리 시간 (`avg/p95`)**, **네트워크·프록시 오버헤드**, **처리량 (`req/s`)**, **도메인 불변식 결과**를 함께 표시합니다.

---

## 로컬 실행 방법

Python 3.12+ (`uv` 권장)와 Node.js 20+가 필요합니다.

### 1. 백엔드 실행
```sh
cd backend
uv venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 2. 프런트엔드 실행 (별도 터미널)
```sh
cd frontend
npm ci
npm run dev
```

- 사용자 화면: http://localhost:3000
- 관리자 대시보드: http://localhost:3000/admin (`admin` / `admin1234`)
- 로컬 기술 시연: http://localhost:3000/demo/qas-01 · http://localhost:3000/qas-03
- OpenAPI 문서: http://127.0.0.1:8000/docs

### 주요 환경변수

| 변수명 | 기본값 | 설명 |
| --- | --- | --- |
| `CUSTOMER_DB_PATH` | `backend/data/customer.sqlite3` | 로컬 SQLite 고객 DB 경로 |
| `CUSTOMER_POSTGRES_CONFIG` | *(미설정)* | 설정 시 Supabase PostgreSQL(`sslmode=verify-full`)로 전환 |
| `CUSTOMER_POSTGRES_SCHEMA` | `escrow_customer` | PostgreSQL 전용 스키마명 |
| `SUPABASE_URL` | *(미설정)* | Supabase 프로젝트 URL (JWKS 검증 활성화) |
| `SUPABASE_ANON_KEY` | *(미설정)* | Supabase Publishable / Anon 키 (`/api/customer/auth/config` 제공) |
| `SUPABASE_OAUTH_PROVIDERS` | `google,github` | 노출할 OAuth 제공자 목록 (빈 값이면 소셜 버튼 숨김) |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | `admin` / `admin1234` | 관리자 대시보드 로그인 자격 증명 |
| `CUSTOMER_ALLOWED_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | 허용 출처 목록 (쉼표 구분) |
| `CUSTOMER_COOKIE_SECURE` | `false` | HTTPS 운영 시 `true` |
| `PUBLIC_DEMO` / `BACKEND_URL` | `false` / `http://127.0.0.1:8000` | 프런트엔드 빌드·프록시 설정 |

---

## 테스트 및 검증

### 백엔드 핵심 스위트 (고객 · Supabase Auth · 관리자 · E2E · 공개 데모)
```sh
cd backend
.venv/bin/python -m unittest \
  tests/test_customer_api.py \
  tests/test_customer_headers.py \
  tests/test_customer_auth_limits.py \
  tests/test_supabase_auth.py \
  tests/test_admin_dashboard.py \
  tests/test_admin_e2e.py \
  tests/test_public_demo.py -v
```

### QAS-01 / QAS-03 도메인 테스트 및 벤치마크
```sh
cd backend
.venv/bin/python -m unittest tests/test_policy.py tests/test_reliability.py tests/test_chaos_and_invariants.py tests/test_availability.py tests/test_qas03_api.py -v
.venv/bin/python -m app.benchmark
```
*(참고: `tests/test_api.py`, `tests/test_qas02.py`는 별도 `backend/.env` PostgreSQL 설정이, `tests/test_customer_postgres.py`는 `CUSTOMER_POSTGRES_CONFIG`가 필요합니다.)*

### 프런트엔드 정적 검증 및 빌드
```sh
cd frontend
npm run lint
npx tsc --noEmit
PUBLIC_DEMO=true BACKEND_URL=http://127.0.0.1:18101 npm run build
```

---

## 설계 문서 및 검증 기록

- [QAS-01 신뢰성 설계 및 동시성 규칙](docs/QAS-01.md) · [QAS-01 DCD](docs/qas-01-dcd.puml) · [C 정렬 검수 기록](docs/c-alignment-audit.md)
- [QAS-03 가용성·장애 복구 설계](docs/QAS-03.md)
- [공개 데모 운영·백업·복구 안내](docs/PUBLIC-DEMO.md)
- [Orca 병렬 오케스트레이션 워크플로 가이드](docs/orchestration-workflow.md)
- [QAS-01 1,000건 HTTP/2 부하 검증 결과](docs/test-results/qas01-tml-http2-20261202/summary.json) · [Supabase PostgreSQL 이전 검증](docs/test-results/supabase-20261203/REPORT.md)
