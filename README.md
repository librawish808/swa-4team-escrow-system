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

## 로컬 실행

Python 3.12+ (`uv`)와 Node.js 20+가 필요합니다.

### 백엔드
```sh
cd backend
uv venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 프런트엔드
```sh
cd frontend
npm ci
npm run dev
```

실행 후 http://localhost:3000 에서 확인할 수 있습니다.

---

## 테스트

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

- [QAS-01 설계](docs/QAS-01.md) · [QAS-03 설계](docs/QAS-03.md) · [운영 안내](docs/PUBLIC-DEMO.md) · [오케스트레이션 워크플로](docs/orchestration-workflow.md)
