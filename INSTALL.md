# INSTALL.md — AI Agent 설치 및 운영 가이드

이 문서는 **AI 코딩 에이전트(Claude Code, Codex, Cursor, Antigravity 등)**가 이 저장소를 자동으로 설치·실행·검증·운영할 수 있도록 작성된 실행 가이드입니다.

> **에이전트 실행 규칙**
> 1. 사용자의 별도 지시가 없으면 **모드 A(로컬 개발 · SQLite)**로 먼저 설치하고 검증한다.
> 2. 비밀번호·토큰·키 파일(`.env`, `backend.env`, `supabase.json`, `*.pem`)은 절대 커밋하거나 로그에 출력하지 않는다.
> 3. 각 단계가 끝나면 아래 **검증 체크리스트**를 실행해 실제 동작을 확인한 뒤 완료를 보고한다.

---

## 1. 사전 요구사항 확인 (Pre-flight)

아래 명령으로 필수 런타임이 설치되어 있는지 확인한다.

```sh
python3 --version   # Python 3.12+ 필요
node --version      # Node.js 20+ 필요
npm --version
uv --version        # 선택 (없으면 python3 -m venv 사용)
```

- 기본 포트:
  - 로컬 개발: 백엔드 `127.0.0.1:8000`, 프런트엔드 `127.0.0.1:3000`
  - 운영 배포: 백엔드 `127.0.0.1:18101`, 프런트엔드 `127.0.0.1:18100`
- 포트가 이미 사용 중이면 충돌 프로세스를 확인하거나 다른 포트를 지정한다(`BACKEND_URL`과 백엔드 `--port`를 함께 맞춘다).

---

## 2. 모드 A — 로컬 개발 환경 설치 (SQLite, 외부 계정 불필요)

별도의 외부 DB나 Supabase 설정 없이 즉시 실행할 수 있는 표준 개발 모드입니다.

### 2.1 백엔드 의존성 설치

```sh
cd backend
if command -v uv >/dev/null 2>&1; then
  uv venv --python 3.12 .venv
  uv pip install --python .venv/bin/python -r requirements.txt
else
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi
```

### 2.2 프런트엔드 의존성 설치

```sh
cd frontend
npm ci
```

### 2.3 서버 실행 (터미널 2개 또는 백그라운드)

```sh
# 1) 백엔드 (http://127.0.0.1:8000)
cd backend
.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# 2) 프런트엔드 (http://localhost:3000)
cd frontend
BACKEND_URL=http://127.0.0.1:8000 npm run dev
```

- 기본 관리자 계정: `admin` / `admin1234` (`/account`에서 로그인 후 `/admin` 접근 가능)
- 로컬 DB 파일은 `backend/data/escrow.sqlite3`, `backend/data/customer.sqlite3`에 자동 생성된다.

---

## 3. 모드 B — 운영 환경 설치 및 배포 (PostgreSQL · Supabase Auth · HTTPS)

공개 서버에서 영구 데이터·인증·HTTPS로 운영할 때 사용한다.

### 3.1 환경변수 설정

백엔드 환경 파일(예: `backend.env`, 권한 `chmod 600`)을 작성한다.

| 변수명 | 필수 여부 | 기본값 | 설명 |
| --- | --- | --- | --- |
| `CUSTOMER_ALLOWED_ORIGINS` | 운영 필수 | `http://localhost:3000,http://127.0.0.1:3000` | 허용할 공개 Origin 목록 (쉼표 구분, 예: `https://example.com`) |
| `CUSTOMER_COOKIE_SECURE` | HTTPS 필수 | `false` | HTTPS 배포 시 `true` 설정 |
| `ADMIN_USERNAME` | 권장 | `admin` | 관리자 대시보드 로그인 아이디 |
| `ADMIN_PASSWORD` | 운영 필수 | `admin1234` | 관리자 비밀번호 (운영 전 반드시 변경) |
| `CUSTOMER_POSTGRES_CONFIG` | PG 사용 시 | (없음, SQLite 사용) | Supabase PostgreSQL 접속 JSON 파일 경로 (`chmod 600`) |
| `CUSTOMER_POSTGRES_SCHEMA` | PG 사용 시 | `escrow_customer` | PostgreSQL 스키마 이름 |
| `SUPABASE_URL` | Auth 사용 시 | (없음) | Supabase 프로젝트 URL (`https://<ref>.supabase.co`) |
| `SUPABASE_ANON_KEY` | Auth 사용 시 | (없음) | Supabase Publishable / Anon 키 |
| `SUPABASE_JWKS_URL` | 선택 | `${SUPABASE_URL}/auth/v1/.well-known/jwks.json` | JWT 검증용 JWKS 주소 |
| `SUPABASE_OAUTH_PROVIDERS` | 선택 | (없음) | 활성화할 소셜 로그인 공급자 (쉼표 구분) |
| `ESCROW_DB_PATH` | 선택 | `backend/data/escrow.sqlite3` | QAS 시나리오용 SQLite 경로 |
| `CUSTOMER_DB_PATH` | 선택 | `backend/data/customer.sqlite3` | SQLite 사용 시 고객 DB 경로 |

> **Supabase Auth 사용 시 추가 설정**: Supabase 대시보드 → `Authentication > URL Configuration`에서 **Site URL**을 공개 도메인(`https://<도메인>`)으로, **Redirect URLs**에 `https://<도메인>/auth/callback`을 등록한다.

### 3.2 프로덕션 빌드 및 실행

프런트엔드는 `PUBLIC_DEMO=true`와 실제 백엔드 주소를 지정해 빌드해야 리라이트와 리다이렉트가 반영된다.

```sh
# 1) 백엔드 실행 (공개 전용 엔트리포인트: app.public_demo:app)
cd backend
set -a; source ../backend.env; set +a
.venv/bin/uvicorn app.public_demo:app --host 127.0.0.1 --port 18101 --workers 1 --no-access-log

# 2) 프런트엔드 프로덕션 빌드 및 실행
cd frontend
npm ci
PUBLIC_DEMO=true BACKEND_URL=http://127.0.0.1:18101 NEXT_TELEMETRY_DISABLED=1 npm run build
npx next start --hostname 127.0.0.1 --port 18100
```

- 애플리케이션 포트는 `127.0.0.1`(loopback)에만 바인딩하고, 외부 HTTPS 트래픽은 리버스 프록시(Nginx, Caddy, Cloudflare Tunnel, Tailscale Funnel 등)로 `127.0.0.1:18100`에 전달한다.

### 3.3 systemd 사용자 서비스 등록 (Linux 운영 서버)

서버 재부팅·SSH 종료 후에도 프로세스를 유지하려면 `~/.config/systemd/user/`에 유닛을 등록한다.

1. `loginctl enable-linger "$USER"` 실행
2. 백엔드(`escrow-backend.service`)와 프런트엔드(`escrow-frontend.service`) 유닛 생성:
   - 백엔드: `WorkingDirectory=<REPO>/backend`, `EnvironmentFile=<PATH>/backend.env`, `ExecStart=<REPO>/backend/.venv/bin/uvicorn app.public_demo:app --host 127.0.0.1 --port 18101 --workers 1 --no-access-log`
   - 프런트엔드: `WorkingDirectory=<REPO>/frontend`, `ExecStart=<NODE_BIN> <REPO>/frontend/node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port 18100`
3. 등록 및 시작:
```sh
systemctl --user daemon-reload
systemctl --user enable --now escrow-backend.service escrow-frontend.service
```

---

## 4. 검증 체크리스트 (설치 완료 전 필수 실행)

### 4.1 서비스 헬스체크

```sh
# 백엔드 응답 확인 (로컬 모드: 8000, 운영 모드: 18101)
curl -sf http://127.0.0.1:8000/api/customer/auth/config

# 운영 모드(app.public_demo:app) 전용 헬스체크
curl -sf http://127.0.0.1:18101/healthz

# 프런트엔드 페이지 응답 확인 (로컬: 3000, 운영: 18100)
curl -sf -o /dev/null -w "%{http_code}\n" http://127.0.0.1:3000/
curl -sf -o /dev/null -w "%{http_code}\n" http://127.0.0.1:3000/account
```

### 4.2 자동화 테스트 및 정적 검사

```sh
# 백엔드 단위·통합 테스트
cd backend
.venv/bin/python -m unittest discover -s tests -v

# 프런트엔드 린트 · 타입체크 · 빌드
cd frontend
npm run lint
npx tsc --noEmit
npm run build
```

---

## 5. 운영 및 유지보수 매뉴얼

### 5.1 코드 업데이트 및 재배포

```sh
git pull origin main

# 백엔드 변경 시
cd backend
.venv/bin/pip install -r requirements.txt
systemctl --user restart escrow-backend.service

# 프런트엔드 변경 시 (환경변수 포함 재빌드 필수)
cd frontend
npm ci
PUBLIC_DEMO=true BACKEND_URL=http://127.0.0.1:18101 NEXT_TELEMETRY_DISABLED=1 npm run build
systemctl --user restart escrow-frontend.service
```

### 5.2 상태 점검 및 로그 확인

```sh
systemctl --user status escrow-backend.service escrow-frontend.service --no-pager
journalctl --user -u escrow-backend.service -u escrow-frontend.service -n 100 --no-pager
```

### 5.3 백업 및 복구

- **백업 실행** (PostgreSQL + QAS SQLite 일관 스냅샷 생성):
  ```sh
  set -a; source <PATH>/backend.env; set +a
  PYTHONPATH=<REPO>/backend <PYTHON> <REPO>/tools/public_demo/backup.py --base <BASE_DIR>
  ```
- **백업 복구** (빈 대상 스키마로 안전 복원 및 무결성 해시 검증):
  ```sh
  PYTHONPATH=<REPO>/backend <PYTHON> -m app.customer.migration \
    --restore-backup <BACKUP_DIR>/customer-postgres.json.gz \
    --config <PATH>/supabase.json \
    --schema <NEW_SCHEMA_NAME> \
    --report restore-report.json
  ```

---

## 6. 자주 발생하는 문제 해결 (Troubleshooting)

| 증상 | 원인 | 해결 방법 |
| --- | --- | --- |
| 로그인/요청 시 `403` (Origin/CSRF 오류) | `CUSTOMER_ALLOWED_ORIGINS`에 접속 도메인 누락 | 접속 중인 정확한 `https://<도메인>`을 `CUSTOMER_ALLOWED_ORIGINS`에 추가 후 백엔드 재시작 |
| HTTPS 접속 시 로그인 세션이 유지되지 않음 | `CUSTOMER_COOKIE_SECURE` 설정 불일치 | HTTPS 환경에서는 `true`, 로컬 HTTP(`localhost`)에서는 `false`로 설정 |
| 프런트엔드에서 `/api/*` 호출이 `502` / 연결 거부 | `BACKEND_URL` 포트 불일치 또는 백엔드 미실행 | 백엔드 포트 확인 후 `BACKEND_URL`을 맞춰 프런트엔드 재빌드·재시작 |
| Supabase 이메일 인증 후 콜백 실패 | Redirect URL 미등록 | Supabase 대시보드에 `https://<도메인>/auth/callback` 등록 |
| `next build` 시 포트/폰트 네트워크 오류 | 프록시·오프라인 환경 | 네트워크 연결 확인 또는 `npx next build --webpack`으로 빌드 |
