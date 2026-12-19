# QAS-02 거래 충돌 처리

`app/database.py`는 `.env`의 개별 연결 파라미터로 Supabase PostgreSQL에 연결합니다.
비밀번호를 저장한 `.env`는 커밋하지 않습니다.

## 처음 실행하기

backend 디렉터리에서 다음을 실행합니다.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

`.env`에 Supabase Connect 화면의 Session pooler host, user, DB 비밀번호를 입력합니다.
따옴표·특수문자가 있는 비밀번호는 python-dotenv 형식에 맞게 작성합니다.
비밀번호를 URL에 조합하지 않고 개별 연결 파라미터로 전달합니다.

새 DB에서만 `migrations/001_transactions.sql`을 SQL Editor로 실행합니다.
공유 Supabase에는 이미 같은 테이블을 만들었으므로 다시 실행하지 않습니다.
이 SQL은 입금 완료부터 시작하는 최소 초안이며, 입금 전 상태와 실제 사용자 테이블은 후속 합의가 필요합니다.
RLS 정책은 아직 없으며 백엔드의 권한 있는 DB 연결을 사용합니다.

검증 결과와 남은 연동 범위는 [QAS-02 검증 기록](docs/qas02-validation.md)에 정리했습니다.

## 서비스 호출

```python
from app.external_ports import MockExternalPort
from app.transaction_service import register_waybill, cancel_transaction

port = MockExternalPort()  # 실제 은행/택배 호출 없음
result = register_waybill(transaction_id, expected_version, seller_id, "TEST123", port)
# 또는 cancel_transaction(transaction_id, expected_version, buyer_id, port)
```

호출자의 ID는 인증된 서버 정보여야 합니다. `app.main:app`은 인증 및 외부 Port를
의존성으로 연결하기 전까지 거래 요청에 503을 반환합니다. 충돌은 409로 매핑합니다.

## 로컬 API 데모

위의 설치와 `.env` 설정을 마친 뒤 backend 디렉터리에서 실행합니다.
은행·택배는 Mock이지만 DB에는 실제 가상 거래가 저장됩니다.

```bash
.venv/bin/python -m uvicorn app.demo:app --host 127.0.0.1 --port 8000
```

서버를 켠 상태에서 [Swagger UI](http://127.0.0.1:8000/docs)를 엽니다.
이 주소는 공용 배포 주소가 아니라 각자 컴퓨터의 로컬 주소입니다.
팀원도 자신의 컴퓨터에서 서버를 실행해야 접속할 수 있습니다. 종료는 터미널에서 `Ctrl+C`입니다.

### 1. 새 테스트 거래 생성

1. `POST /demo/transactions`를 펼칩니다.
2. **Try it out → Execute**를 누릅니다.
3. 아래 **Server response**에서 Code `201`과 Response body의 `id`를 확인합니다.
   이 거래는 구매자 `20`, 판매자 `10`, 입금액 `100000`, version `1`로 생성됩니다.

거래 ID는 자동 생성되므로 화면에서 받은 값을 사용합니다. 아래 각 시나리오는 새 거래로 시작합니다.

### 2. 운송장 등록 성공 후 취소 차단

`POST /transactions/{transaction_id}/waybill`을 펼치고 **Try it out**을 누릅니다.

- `transaction_id`: 방금 생성한 거래의 `id`
- `X-Demo-Actor-Id`: `10` (판매자)
- Request body:

```json
{
  "version": 1,
  "waybill_no": "TEST123"
}
```

**Execute**를 누르면 Code `200`, status `WAYBILL_REGISTERED`, version `3`이 나와야 합니다.

이어서 `POST /transactions/{transaction_id}/cancel`을 펼치고 **Try it out**을 누릅니다.

- `transaction_id`: 운송장 등록에 사용한 **같은 거래 ID**
- `X-Demo-Actor-Id`: `20` (구매자)
- Request body:

```json
{
  "version": 1
}
```

**Execute**를 누르면 Code `409`가 나와야 합니다. 운송장 등록이 먼저 완료되어 취소가 차단된 것입니다.

### 3. 취소 성공 후 운송장 등록 차단

1. `POST /demo/transactions`로 **새 거래를 생성**하고 새 `id`를 확인합니다.
2. cancel API에 새 거래 ID, 역할 `20`, 본문 `{"version": 1}`을 입력합니다.
3. **Execute** 후 Code `200`, status `CANCELLED`, version `3`을 확인합니다.
4. waybill API에 **취소한 같은 거래 ID**, 역할 `10`,
   본문 `{"version": 1, "waybill_no": "TEST123"}`을 입력합니다.
5. **Execute** 후 Code `409`를 확인합니다. 취소가 먼저 완료되어 운송장 등록이 차단된 것입니다.

### 응답 확인과 입력 오류

| Code | 의미 |
| --- | --- |
| `201` | 새 데모 거래 생성 성공 |
| `200` | 운송장 등록 또는 취소 완료 |
| `202` | 외부 처리 결과 확인 및 복구 필요 |
| `409` | 거래 상태·버전 또는 요청 권한이 맞지 않아 거부 |
| `422` | 필수 입력 누락 또는 형식 오류 |
| `503` | DB 오류 또는 운영 앱의 인증/외부 Port 미설정 |

성공 여부는 **Server response → Code / Response body**로 확인합니다.
위쪽 **Curl**은 요청을 명령어로 표현한 것이며 성공 결과가 아닙니다.

`422`이면 Response body의 `detail`을 확인합니다. 역할 헤더를 반드시 선택하고,
취소 본문에는 `version`만 넣습니다. `buyer_id`, `seller_id`, `waybill_no`를 추가하지 않습니다.
운송장 번호는 waybill API 본문에만 입력합니다. 역할 선택 칸이 안 보이면 페이지를 새로고침합니다.

수동 데모 거래는 DB에 남습니다. 순서대로 보내는 수동 확인과 별개로,
실제 동시 요청 검증은 아래 자동 테스트에서 실행합니다.

외부 실패/불명확은 202와 `recovery_required=true`, DB 오류는 상세 정보를 숨긴 503입니다.
로컬 데모의 역할 선택 헤더는 인증 기능이 아닙니다. 팀 인증은 `current_actor` 의존성에
연결합니다. 데모 앱은 localhost에서만 실행하며 원격 클라이언트의 거래 요청을 차단합니다.

## 처리 흐름

1. 현재 상태, 버전, 소유자를 단일 UPDATE로 검사하고 처리 상태를 커밋합니다.
2. 성공한 호출만 외부 Port를 실행합니다. Port에는 거래 금액과 멱등키를 전달합니다.
3. 외부 성공이면 선점한 상태와 버전이 그대로일 때만 최종 상태를 저장합니다.
4. 실패/불명확/예외이면 처리 중 상태를 유지하고 `recovery_required=True`를 반환합니다.
   일반 요청 재시도로 외부 호출을 반복하지 않습니다.

택배 성공은 `WAYBILL_REGISTERED`, 환불 성공은 `CANCELLED`입니다.
초기 version=1이면 선점 후 2, 최종 완료 후 3이 됩니다.

## QAS-03 연결 필요 사항

현재 단계는 자동 복구를 구현하지 않습니다. 프로세스 종료, 외부 성공 후 DB 저장 실패,
외부 실패/불명확 거래는 처리 중으로 남습니다. 외부 결과 조회 및 운영 복구가 필요합니다.
복구 담당자는 작업 기록(운송장 입력 포함)의 영속화와 동일 멱등키 사용 정책을 연결해야 합니다.
실제 Port도 멱등키를 지원해야 하며, 메모리 Mock의 중복 방지는 프로세스 재시작을 넘지 않습니다.

## 검증

backend 디렉터리에서:

```bash
.venv/bin/python -m app.check_db
.venv/bin/python -m unittest discover -s tests -v
```

테스트는 설정된 DB에 새 가상 거래를 만들고 해당 행만 삭제합니다. 기존 거래는 사용하지 않습니다.
기본적으로 전체 처리 동시 경쟁을 100회 실행합니다. `QAS02_ROUNDS=1`로 빠른 확인이 가능합니다.
각 경쟁에서 성공 1건, 충돌 1건, 외부 Mock 호출 1건과 DB 최종 결과 일치를 검사합니다.
권한/버전, 외부 실패/불명확/타임아웃 시 재실행 차단도 확인합니다.

## 고객 거래와 QAS-01·02·03 연결

고객 API의 기본 거래는 `app/transaction/service.py`를 사용한다. 운송장 등록은 `WAYBILL_PROCESSING`, 지급·환불은 `PAYOUT_PROCESSING`·`REFUND_PROCESSING`을 저장·커밋한 후 외부 Port를 호출한다. 저장소는 기존 상태·버전·소유자 조건을 하나의 UPDATE로 검사한다. 선점 기록과 상태 저장은 같은 트랜잭션이며 외부 호출 동안 선점 잠금을 유지하지 않는다.

반품은 기존 QAS-01의 `app/service.py`, `PolicyController`, `ReturnPolicy`, `DeadlineRecoveryRunner`를 재사용한다. `app/customer/returns.py`는 고객 거래의 DB와 기존 반품 서비스 사이의 저장소 어댑터다. 별도의 데모 거래를 복제하지 않고 같은 고객 거래 ID·버전·은행 원장과 QAS-03 요청 키를 사용한다. 정책 클래스는 서비스가 준비한 사실만 읽어 판단하고, DB 저장은 저장소가 수행한다.

흐름은 고객 거래의 운송장 등록 → 구매자 반품 요청으로 지급 보류 → 판매자 승인 안내와 72시간 기한 시작 → 서버 시각으로 반품 운송장 접수·커밋 → 별도 작업에서 택배 확인 → 반품 도착 시 환불 또는 기한 내 접수 없이 마감되면 지급이다. 지급·환불 결정은 같은 거래 서비스에서 선점하며, 이체 결과 미확인 시 같은 요청 키로 조회·복구한다. 고객 거래의 복구 실행 주기는 2초다.

인증·CSRF 검사를 적용한 고객 경로는 다음과 같다. 기존 기술 검증용 `/api/transactions/{id}/return-waybills` 경로도 유지한다.

- 구매자 `POST /api/customer/transactions/{id}/return-requests`
- 판매자 `POST /api/customer/transactions/{id}/return-approve`
- 구매자 `POST /api/customer/transactions/{id}/return-waybills`: `request_id`, `waybill_no`
- 판매자 `POST /api/customer/transactions/{id}/return-arrived`: 모의 택배의 도착 확인

기존 Mock 택배 규칙을 사용한다. `VALID`로 시작하는 반품 운송장은 유효, `WRONG`은 수취인 불일치, `TIMEOUT`은 결과 미확인이다. 실제 은행·택배 연동은 아니며 반품 입력 화면은 이번 수정에 포함하지 않았다. 거래 조회 응답의 `return` 필드에서 반품·보류 상태를 확인한다.

```sh
.venv/bin/python -m unittest tests.test_customer_return_integration tests.test_customer_qas_integration tests.test_customer_api tests.test_availability -v
```

검증 범위는 기본 거래·반품·마감·미확정 이체 복구의 연결이다. 기존 QAS-01 성능 수치와 QAS-02 PostgreSQL 100회 결과는 각각의 원래 시험 결과이며, 새 고객 경로의 동일한 성능 수치로 해석하지 않는다. PostgreSQL 고객 통합 검증은 `ESCROW_POSTGRES_TEST_CONFIG`를 지정한 격리 테스트 스키마에서 수행한다. 보고서의 자금 4단계 모델 전체와 고객 원장의 테이블 구성을 일대일로 확장한 변경은 아니다.
