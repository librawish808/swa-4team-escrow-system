# 거래 설계 다이어그램

- `sequence.puml`: UC1~UC7 개별 시퀀스 원본 (한 파일에 7개 PlantUML 블록).
- `usecase.puml`: 대표 기능 UC3~UC6의 참여 관계. 전체 기능 목록은 보고서 참고.

## 범위

거래 생성부터 참여, 입금 확인, 운송장 등록, 구매 확정, 취소·환불, 상태 조회까지 UC1~UC7의 기본 흐름을 정리했다.
반품·자동 마감·복구의 전체 세부 흐름은 포함하지 않는다. 외부 은행 및 택배 연동은 검증 환경에서 Mock을 사용한다.

클래스와 메서드는 설계 수준으로 표기했다. 현재 다이어그램에는 QAS-02 개별 구현과 통합 거래 서비스의 흐름이 혼재하므로, 최종 구현과 일치하는 자료로 사용하기 전에 아래 차이를 반영해야 한다.

- UC4의 `WAYBILL_PROCESSING` 선점 후 외부 호출 흐름은 `backend/app/transaction_service.py`의 QAS-02 구현에 해당한다. 통합 서비스인 `backend/app/transaction/service.py`는 택배 조회 후 운송장 등록 상태를 저장한다.
- UC5·UC6의 `expectedVersion` 인자는 통합 서비스와 RequestGuard의 실제 호출 형식과 다르다.
- UC5·UC6은 은행 호출 전 처리 중 상태를 저장하지만, 고객 API의 바깥 트랜잭션 때문에 실제 커밋 시점은 서비스 내부 저장 시점과 다를 수 있다.

## 렌더링

VS Code의 PlantUML 확장에서 다이어그램 미리보기 또는 내보내기를 사용한다.
PlantUML CLI 사용 시:

```sh
java -jar plantuml.jar -charset UTF-8 -tsvg docs/diagrams/sequence.puml docs/diagrams/usecase.puml
```

## 다이어그램 보기

- [EscrowUseCase](EscrowUseCase.svg)
- [UC1_TransactionCreation](UC1_TransactionCreation.svg)
- [UC2_JoinTransaction](UC2_JoinTransaction.svg)
- [UC3_DepositConfirmation](UC3_DepositConfirmation.svg)
- [UC4_WaybillRegistration](UC4_WaybillRegistration.svg)
- [UC5_PurchaseConfirmation](UC5_PurchaseConfirmation.svg)
- [UC6_CancellationRefund](UC6_CancellationRefund.svg)
- [UC7_TransactionStatus](UC7_TransactionStatus.svg)
