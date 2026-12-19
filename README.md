# Escrow · 안전거래 서비스

개인 간 거래의 안전결제(에스크로) 흐름과 품질 속성 시나리오(QAS-01 · 02 · 03)를 구현한 웹 서비스입니다.

- **라이브 서비스**: https://tml-lab-rtx5090.ison-krait.ts.net

---

## 주요 기능

- **안전거래**: 거래 등록 → 초대 링크로 구매자 참여 → 입금 확인 → 운송장 등록 → 구매확정 및 취소/환불
- **회원 인증**: Supabase Auth 기반 이메일 회원가입·로그인 및 소셜 로그인 지원
- **관리자 대시보드 (`/admin`)**:
  - 실시간 서버 리소스 모니터 (CPU · RAM · GPU · Disk)
  - 서비스 현황 및 API/거래 응답 지연 지표
  - **QAS-01 (신뢰성)** · **QAS-02 (정합성)** · **QAS-03 (가용성·복구)** 테스트 및 브라우저 E2E 네트워크 부하 검증

---

## 화면 구성

| 경로 | 설명 |
| --- | --- |
| `/` | 서비스 소개 및 이용 안내 |
| `/account` | 회원가입 · 로그인 |
| `/transactions` | 내 거래 등록 · 조회 및 진행 관리 |
| `/join?token=…` | 초대 링크를 통한 거래 참여 |
| `/admin` | 관리자 전용 모니터링 및 QAS 검증 대시보드 |

---

## 기술 스택

- **Frontend**: Next.js 16 · React 19 · TypeScript · Tailwind CSS
- **Backend**: FastAPI · Python 3.12
- **Database & Auth**: Supabase (PostgreSQL · Auth) / SQLite (로컬 개발)

---

## AI Agent로 설치하기

AI 코딩 에이전트(Claude Code, Codex, Cursor, Antigravity 등)를 사용 중이라면 아래 프롬프트를 그대로 입력해 설치와 검증을 자동 진행할 수 있습니다. 상세 절차는 [INSTALL.md](INSTALL.md)에 정리되어 있습니다.

```text
이 저장소의 INSTALL.md를 읽고 순서대로 설치해 줘.
기본은 로컬 개발 모드(모드 A)로 진행하고, 백엔드와 프런트엔드를 실행한 뒤
INSTALL.md의 검증 체크리스트(헬스체크 및 테스트)까지 통과하는지 확인해 보고해 줘.
```

> 운영 서버 배포(PostgreSQL · Supabase Auth · HTTPS · systemd)가 필요하면 프롬프트의 `로컬 개발 모드(모드 A)`를 `운영 배포 모드(모드 B)`로 바꿔 입력하세요.

---

## 시스템 설치 및 운영 매뉴얼

### 1. 사전 요구사항

- **Python 3.12+** (`uv` 권장, 미설치 시 `venv` 사용 가능)
- **Node.js 20+** 및 `npm`

### 2. 로컬 개발 환경 설치 및 실행

별도의 외부 DB 없이 로컬 SQLite로 바로 실행할 수 있습니다.

```sh
# 1) 백엔드 설치 및 실행 (http://127.0.0.1:8000)
cd backend
uv venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

```sh
# 2) 프런트엔드 설치 및 실행 (http://localhost:3000)
cd frontend
npm ci
npm run dev
```

실행 후 http://localhost:3000 에서 확인할 수 있습니다. (기본 관리자 로그인: `admin` / `admin1234`)

### 3. 운영 환경 배포 및 관리

공개 서버에서 운영할 때는 백엔드를 공개 전용 엔트리포인트(`app.public_demo:app`)로 실행하고, 프런트엔드는 백엔드 주소를 지정해 프로덕션 빌드합니다.

```sh
# 백엔드 실행 (환경변수 파일 로드 후 loopback 바인딩)
cd backend
set -a; source ../backend.env; set +a
.venv/bin/uvicorn app.public_demo:app --host 127.0.0.1 --port 18101 --workers 1 --no-access-log

# 프런트엔드 프로덕션 빌드 및 실행
cd frontend
npm ci
PUBLIC_DEMO=true BACKEND_URL=http://127.0.0.1:18101 NEXT_TELEMETRY_DISABLED=1 npm run build
npx next start --hostname 127.0.0.1 --port 18100
```

- **필수 운영 설정**: `CUSTOMER_ALLOWED_ORIGINS`(공개 도메인), `CUSTOMER_COOKIE_SECURE=true`(HTTPS), `ADMIN_PASSWORD`(기본값 변경)를 `backend.env`(`chmod 600`)에 설정합니다. PostgreSQL·Supabase Auth 연동 시 관련 환경변수를 추가합니다.
- **외부 HTTPS 노출**: 애플리케이션은 `127.0.0.1`에만 바인딩하고, 리버스 프록시(Nginx, Caddy, Tailscale Funnel, Cloudflare Tunnel 등)로 `127.0.0.1:18100`에 연결합니다.
- **서비스 관리 및 백업·복구**: Linux `systemd --user` 유닛 등록, 코드 업데이트 후 재배포, 로그 점검, 일일 백업 및 복구 절차는 [INSTALL.md](INSTALL.md)와 [운영 안내](docs/PUBLIC-DEMO.md)를 참고합니다.

### 4. 검증 및 테스트

```sh
# 백엔드
cd backend
.venv/bin/python -m unittest discover -s tests -v

# 프런트엔드
cd frontend
npm run lint && npx tsc --noEmit && npm run build
```

---

## 문서

- [AI Agent 설치·운영 가이드 (INSTALL.md)](INSTALL.md) · [QAS-01 설계](docs/QAS-01.md) · [QAS-02 설계](docs/QAS-02.md) · [QAS-03 설계](docs/QAS-03.md) · [운영 안내](docs/PUBLIC-DEMO.md) · [오케스트레이션 워크플로](docs/orchestration-workflow.md)
