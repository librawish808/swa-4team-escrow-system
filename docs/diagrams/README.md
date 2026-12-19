# 거래 설계 다이어그램

통합 고객 API(`/api/customer`)의 실제 처리 흐름을 정리했다. 은행·택배 연동은 고객 데모에서 사용하는 Mock 기준이다.

## 파일

- `sequence.puml`: UC1~UC7 개별 시퀀스
- `concurrency.puml`: UC4 운송장 등록과 UC6 취소의 동시 요청 요약
- `usecase.puml`: 대표 기능 UC3~UC6의 참여 관계

## 구현 기준

[고객 API](../../backend/app/customer/api.py), [거래 서비스](../../backend/app/transaction/service.py), [정책](../../backend/app/reliability/policy.py), [중복 방지](../../backend/app/reliability/request_guard.py)를 기준으로 작성했다. 인증·CSRF·입력 검증과 화면 데이터의 세부 필드는 생략했다. 예외로 종료하면 최외곽 트랜잭션이 롤백되며, 그림의 커밋과 성공 응답은 정상 종료 경로를 나타낸다.

- 고객 API는 `customer.atomic()`으로 요청 전체를 감싼다. SQLite는 `BEGIN IMMEDIATE`와 연결 잠금, PostgreSQL은 트랜잭션과 스키마 단위 advisory lock으로 요청을 직렬화한다.
- UC4는 택배 조회 성공 후 `WAYBILL_REGISTERED`를 저장한다. `WAYBILL_PROCESSING` 선점 단계는 없다.
- UC5·UC6은 `claim_once(id, operation)`과 처리 중 상태를 같은 트랜잭션에 저장한다. 중첩 저장 직후에는 커밋하지 않고, 은행 Mock 호출 및 후속 저장을 거쳐 고객 API의 최외곽 트랜잭션 종료 시 커밋한다.
- 요청에 `expectedVersion`을 받지 않는다. 저장소가 서버에서 읽은 `tx.version`을 조건으로 갱신한다.
- UC7 고객 조회는 서비스의 `get_transaction_status()`를 호출하지 않고, 참여자 확인 후 처리 중 이체 복구와 화면 조회를 수행한다.

[QAS-02 개별 설계](../QAS-02.md)는 별도 서비스의 조건부 UPDATE 선점 구조를 설명한다. 개별 검증 결과를 통합 고객 API의 동일한 구현으로 해석하지 않는다. 반품·자동 마감의 상세 흐름은 이 다이어그램 범위에 포함하지 않는다.

보고서·발표 자료와의 차이 및 교체 문구는 [구현 대조 기록](IMPLEMENTATION-ALIGNMENT.md)에 정리했다.

## 렌더링

VS Code PlantUML 확장에서 미리보기 또는 내보내기를 사용할 수 있다.

```sh
java -Djava.awt.headless=true -jar plantuml.jar -charset UTF-8 -tsvg docs/diagrams/sequence.puml docs/diagrams/concurrency.puml docs/diagrams/usecase.puml
```

## 다이어그램 보기

- [대표 유즈케이스](EscrowUseCase.svg)
- [UC1 거래 등록](UC1_TransactionCreation.svg)
- [UC2 구매자 참여](UC2_JoinTransaction.svg)
- [UC3 테스트 입금 확인](UC3_DepositConfirmation.svg)
- [UC4 운송장 등록](UC4_WaybillRegistration.svg)
- [UC5 구매확정 및 지급](UC5_PurchaseConfirmation.svg)
- [UC6 취소 및 환불](UC6_CancellationRefund.svg)
- [UC7 상태 조회 및 복구](UC7_TransactionStatus.svg)
- [UC4·UC6 동시 요청 요약](UC4_UC6_ConcurrentRequests.svg)
