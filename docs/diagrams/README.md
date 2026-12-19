# 거래 설계 다이어그램

최종 보고서 4~5장과 발표 자료의 거래 설계를 나타낸다. 구현 코드의 호출 명세가 아니라 객체의 책임, 상태 전이, 저장 순서와 외부 호출 경계를 설명하는 설계 문서다.

## 설계 원칙

- 상태·버전·요청자 권한을 검증해 처리 권한을 확보한다. 운송장 등록과 환불은 같은 거래의 상태·버전을 조건으로 갱신하므로 둘 다 선점할 수 없다.
- 운송장 등록은 `WAYBILL_PROCESSING`, 지급은 `PAYOUT_PROCESSING`, 환불은 `REFUND_PROCESSING`을 거친다. 처리 중 상태는 외부 처리가 완료됐다는 뜻이 아니다.
- 지급·환불의 선점 기록과 처리 중 상태는 같은 DB 트랜잭션에 저장한다. 선점 기록만 따로 커밋하지 않는다. 상태·버전 충돌 시 함께 롤백하고 외부 시스템을 호출하지 않는다.
- 선점 트랜잭션을 커밋한 후 외부 은행·택배를 호출한다. 외부 응답을 기다리는 동안 선점 트랜잭션의 DB 잠금을 유지하지 않는다.
- 외부 성공 확인 후에만 완료 상태를 저장한다. 결과 미확인 시 처리 중 상태를 유지하고 후속 확인·복구 정책으로 처리한다. 은행의 명시적 거절은 완료로 표시하지 않고 담당자 확인 대상으로 남긴다.
- 입금 전 취소는 환불 없이 완료한다. 운송장 처리 중이거나 등록된 거래는 일반 취소를 허용하지 않는다. 반품은 별도 흐름이다.

## 파일과 범위

- `sequence.puml`: UC1~UC7의 기본 설계 흐름. 클래스·메서드는 설계 수준 표기다.
- `concurrency.puml`: 보고서 5.3절과 발표의 UC4·UC6 동시 처리 요약. 그림은 운송장 선점 성공 예이며 취소 선점 성공 시 반대로 처리한다.
- `usecase.puml`: 대표 기능 UC3~UC6의 참여 관계. 연결선은 실행 순서가 아니다.

반품·자동 마감·장애 복구의 전체 상세 흐름과 세부 입금 정책은 기본 시퀀스에 모두 펼치지 않았다. 예시의 버전 1→2→3은 한 거래의 선점과 완료 저장에 따른 증가를 설명하기 위한 값이다.

[QAS-02 설계](../QAS-02.md)의 선점 원칙과 [검증 기록](../../backend/docs/qas02-validation.md)을 함께 참고한다. 이 다이어그램은 보고서·발표의 설계를 설명하며, 통합 고객 API 전체와 구현이 일치함을 보증하는 자료는 아니다.

## 렌더링

VS Code PlantUML 확장 또는 다음 CLI 명령으로 내보낼 수 있다.

```sh
java -Djava.awt.headless=true -jar plantuml.jar -charset UTF-8 -tsvg docs/diagrams/sequence.puml docs/diagrams/concurrency.puml docs/diagrams/usecase.puml
```

## 다이어그램 보기

- [대표 유즈케이스](EscrowUseCase.svg)
- [UC1 거래 등록](UC1_TransactionCreation.svg)
- [UC2 구매자 참여](UC2_JoinTransaction.svg)
- [UC3 입금 확인](UC3_DepositConfirmation.svg)
- [UC4 운송장 등록](UC4_WaybillRegistration.svg)
- [UC5 구매확정 및 지급](UC5_PurchaseConfirmation.svg)
- [UC6 취소 및 환불](UC6_CancellationRefund.svg)
- [UC7 상태 조회](UC7_TransactionStatus.svg)
- [UC4·UC6 동시 처리 요약](UC4_UC6_ConcurrentRequests.svg)
