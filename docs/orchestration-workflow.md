# Orca 병렬 오케스트레이션 워크플로 가이드

이 문서는 `escrow-system` 저장소(FastAPI/SQLite 백엔드 + Next.js 프런트엔드 + 설계 문서)에서 여러 독립 작업을 **Orca 병렬 Worktree Worker**로 분할 구현하고, 통합 및 독립 검수까지 수행하는 재사용 가능한 표준 워크플로입니다.

---

## 1. 역할 및 모델 구성

| 역할 | 실행 환경 | Agent / Model / Effort | Worktree | 책임 |
| --- | --- | --- | --- | --- |
| **Coordinator** | 현재 Antigravity CLI 세션 | Gemini 4 Neon · Medium | 현재 작업 브랜치 (`<BASE_BRANCH>`, 예: `feature/qas-01-reliability`) | 조사·계획 수립, 파일 소유권 분리, Worker 병렬 실행, 브랜치 머지·계층/크로스-모듈 배선, 리뷰 이슈 최종 반영 |
| **구현 Worker** (최대 3개 동시) | Orca Supervised Worker | `antigravity` · `gemini-4-hydrogen-high` · `high` | `--worktree new-child --base-branch <BASE_BRANCH> --name <track>` | 배정된 파일 소유권 범위 내 구현, 단위/통합/Chaos 테스트 작성, 백엔드(`unittest`·`benchmark`)/프런트엔드(`lint`·`tsc`) 검증 후 브랜치 커밋 |
| **검수 Worker** (1개) | Orca Supervised Worker | `antigravity` · `gemini-4-neon-medium` · `medium` | `--worktree current` | 통합된 전체 diff 감사, QAS 요구사항·계층 경계·엣지케이스·회귀 검증, 테스트·벤치마크·정적 검증 독립 실행 (코드 수정 없이 리포트) |

> 모델 ID 확인: `agy models`
> Orca CLI 경로 (macOS): `/Applications/Orca.app/Contents/Resources/bin/orca` (또는 `$ORCA_CLI_COMMAND`)

---

## 2. 저장소 구조 및 파일 소유권 분할 기준

```text
escrow-system/
├── backend/
│   ├── app/
│   │   ├── domain.py        # 도메인 모델 · VO · DTO
│   │   ├── policy.py        # 순수 정책 계층 (PolicyController 및 6개 정책)
│   │   ├── repository.py    # SQLite 영속화 (SqlTransactionRepository)
│   │   ├── adapters.py      # 외부 포트 · 모의 은행/택배 어댑터
│   │   ├── service.py       # 거래 조정 (TransactionService)
│   │   ├── runner.py        # 백그라운드 자동 실행기
│   │   ├── main.py          # FastAPI API 진입점
│   │   ├── invariants.py    # 관계적 정합성 검증기 (InvariantChecker)
│   │   └── benchmark.py     # QAS-01 100건 · 1,000건 벤치마크
│   └── tests/               # unittest 기반 단위 · 통합 · API · Chaos 테스트
├── frontend/
│   └── app/                 # Next.js 16 · React 19 · TypeScript · Tailwind CSS 데모 UI
└── docs/                    # QAS 설계 · DCD(.puml) · 검수 기록 (docs/artifacts/는 참조용, gitignore)
```

- **권장 트랙 분할 예시** (작업 성격에 따라 최대 3개로 조정):
  - **Track A (도메인·정책)**: `backend/app/domain.py`, `backend/app/policy.py`, `backend/tests/test_policy.py`
  - **Track B (영속화·서비스·검증)**: `backend/app/repository.py`, `backend/app/adapters.py`, `backend/app/service.py`, `backend/app/invariants.py`, `backend/app/benchmark.py`, `backend/tests/test_reliability.py`, `backend/tests/test_chaos_and_invariants.py`
  - **Track C (API·프런트엔드·문서)**: `backend/app/main.py`, `backend/tests/test_api.py`, `frontend/app/**`, `docs/**`

---

## 3. 전체 진행 순서 (4단계)

### Phase 1. 조사 · 계획 및 트랙 분할 (Coordinator)
1. 현재 작업 브랜치(`<BASE_BRANCH>`, 예: `feature/qas-01-reliability` 또는 `main`)에서 `git status`가 깨끗한지 확인하고 기준 커밋 해시(`<BASE_SHA>`)를 기록합니다.
2. 기존 테스트가 통과하는지 확인합니다:
   ```sh
   cd backend && .venv/bin/python -m unittest discover -s tests -v
   ```
3. 요구사항을 **최대 3개의 독립 트랙**으로 분할합니다.
   - **핵심 원칙**: 트랙 간 **파일 소유권이 겹치지 않도록** 분리합니다.
   - 각 Worker가 자신의 Worktree에서 담당 영역 검증(백엔드 `unittest`·`app.benchmark`, 프런트엔드 `npm run lint`·`npx tsc --noEmit`)을 단독으로 통과할 수 있어야 합니다.
   - 계층 간 인터페이스가 필요한 경우(`domain.py`/`policy.py` 시그니처, `main.py` API 스키마 ↔ `frontend/app/page.tsx` 등) spec에 계약만 합의해 두고, 실제 배선은 Phase 3(통합)에서 Coordinator가 수행합니다.
4. 각 트랙의 작업 지시서를 별도 Markdown 파일(`--spec-file`)로 작성합니다.
   - 필수 포함 항목: 담당 파일 목록(수정 금지 파일 명시), 상세 요구사항, Worktree 환경 실행 경로(아래 주의사항 참고), 검증 명령, 커밋 지시, 마지막 줄 `Placement: this machine (local), the user named it.`

> **Worktree 환경 주의사항 (`backend/.venv` · `frontend/node_modules` · `docs/artifacts/`)**
> - `.venv/`, `node_modules/`, `backend/data/`, `docs/artifacts/`는 `.gitignore` 대상이므로 새 Worktree(`--worktree new-child`)에 자동 복사되지 않습니다.
> - **백엔드 Worker**: 스펙에 메인 워크스페이스의 Python 인터프리터 절대 경로(`<MAIN_REPO>/backend/.venv/bin/python`)를 명시하거나, Worktree 내에서 `uv venv --python 3.12 && uv pip install --python .venv/bin/python -r requirements.txt`로 환경을 구성하게 합니다. 로컬 DB 충돌을 막기 위해 테스트·벤치마크 외 별도 실행 시 `ESCROW_DB_PATH`를 임시 경로로 지정합니다.
> - **프런트엔드 Worker**: `frontend/`를 수정하는 트랙은 Worktree 내 `frontend/`에서 `npm ci` 후 `npm run lint && npx tsc --noEmit`을 실행합니다.
> - **참조 문서**: `docs/artifacts/`를 읽어야 하는 Worker에는 메인 워크스페이스의 절대 경로를 스펙에 안내합니다.

### Phase 2. 병렬 구현 (구현 Workers — Gemini 4 Hydrogen · High)
- 한 번의 셸 명령에서 백그라운드(`&`)로 최대 3개 Worker를 동시에 시작하고 `wait`로 receipt를 수집합니다.
- 모든 `worker-start`에는 `--environment local`을 명시합니다.

```sh
d=$(mktemp -d)
ORCA=/Applications/Orca.app/Contents/Resources/bin/orca
SDIR=/path/to/specs
BASE_BRANCH=$(git branch --show-current)

"$ORCA" orchestration worker-start \
  --environment local \
  --spec-file "$SDIR/w1-spec.md" \
  --task-title "W1: <short title>" \
  --worktree new-child --base-branch "$BASE_BRANCH" --name w1-track-name \
  --agent antigravity --model gemini-4-hydrogen-high --effort high \
  >"$d/w1.out" 2>"$d/w1.err" & p1=$!

"$ORCA" orchestration worker-start \
  --environment local \
  --spec-file "$SDIR/w2-spec.md" \
  --task-title "W2: <short title>" \
  --worktree new-child --base-branch "$BASE_BRANCH" --name w2-track-name \
  --agent antigravity --model gemini-4-hydrogen-high --effort high \
  >"$d/w2.out" 2>"$d/w2.err" & p2=$!

# 필요 시 최대 w3까지 동일 패턴 추가
s=0; wait "$p1" || s=$?; echo "w1 exit $s"
s=0; wait "$p2" || s=$?; echo "w2 exit $s"
for f in "$d"/*; do echo "== $f"; cat "$f"; done
```

- Worker 시작이 완료되면 Coordinator는 **턴을 종료**하고 Orca의 `worker_done` 알림을 기다립니다 (폴링/watch 스크립트 금지).

### Phase 3. 통합 · 계층 간 배선 (Coordinator)
1. 모든 구현 Worker가 `outcome: "succeeded"`로 보고하면, 각 Worktree 브랜치(`orca/<name>`)를 `<BASE_BRANCH>`에 순차 머지합니다:
   ```sh
   git merge --no-edit orca/w1-track-name
   git merge --no-edit orca/w2-track-name
   ```
2. 트랙 간 배선(`domain.py`/`policy.py` ↔ `repository.py`/`service.py`, `main.py` API ↔ `frontend/app/page.tsx`, `invariants.py` ↔ `benchmark.py`/테스트, `docs/QAS-01.md`·`docs/qas-01-dcd.puml` 동기화 등)과 중복 헬퍼 정리를 수행합니다.
3. 전체 검증을 실행하고 통합 커밋을 생성합니다:
   ```sh
   # 백엔드 테스트 및 QAS-01 벤치마크
   (cd backend && .venv/bin/python -m unittest discover -s tests -v && .venv/bin/python -m app.benchmark)

   # 프런트엔드 변경이 포함된 경우 정적 검증 및 빌드
   (cd frontend && npm run lint && npx tsc --noEmit && npm run build)
   ```

### Phase 4. 독립 검수 · 테스트 및 최종 수정 (Review Worker — Gemini 4 Neon · Medium)
1. 검수 전용 `--spec-file`에 기준 커밋(`<BASE_SHA>..HEAD`), 요구사항·계층 경계 체크리스트, 읽기 전용 감사 원칙, 검증 명령을 명시합니다.
2. 검수 Worker를 `--worktree current`로 실행합니다:
   ```sh
   /Applications/Orca.app/Contents/Resources/bin/orca orchestration worker-start \
     --environment local \
     --spec-file "$SDIR/review-spec.md" \
     --task-title "Review: Independent audit & tests" \
     --worktree current \
     --agent antigravity --model gemini-4-neon-medium --effort medium
   ```
3. 검수 완료(`worker_done`) 후 발견된 Critical / Medium / Minor 이슈를 수정하고 회귀 테스트를 추가합니다.
4. 최종 검증(백엔드 `unittest`·`app.benchmark`, 프런트엔드 변경 시 `npm run lint`·`npx tsc --noEmit`·`npm run build`) 통과 후 커밋하고 사용자에게 보고합니다.

---

## 4. 운영 규칙 요약
- **Heredoc(`<<`) / Here-string(`<<<`) 금지**: 멀티라인 텍스트는 항상 파일로 작성해 `--spec-file`로 전달합니다.
- **폴링 금지**: `worker-start` 이후에는 턴을 마치고 Orca의 자동 깨우기(wakeup)를 기다립니다.
- **작업 후 정리**: 머지와 검수가 끝난 Worktree는 필요 시 `orca worktree` / `orca orchestration worker-release`로 정리할 수 있습니다.
