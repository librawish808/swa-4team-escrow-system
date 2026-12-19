# 거래 설계 다이어그램

- `sequence.puml`: UC1~UC7 개별 시퀀스 원본 (한 파일에 7개 PlantUML 블록).
- `usecase.puml`: 대표 기능 UC3~UC6의 참여 관계. 전체 기능 목록은 보고서 참고.

## 원본 및 보완

최지민의 로컬 `swa/sequence.puml`, `swa/usecase.puml`에서 가져왔다.
로컬 원본은 변경하지 않았다. 저장소 사본에는 최종 설계와의 일치를 위해 다음을 반영했다.

- UC4: 상태·버전·판매자 권한을 원자적으로 검사해 WAYBILL_PROCESSING을 저장·커밋한 다음 택배를 호출한다.
- UC4: 성공 후 선점 상태·버전을 검사해 완료를 저장한다. 외부 실패·미확인 시 처리 중 상태를 유지한다.
- UC5·UC6: 선점 기록과 처리 중 상태를 같은 DB 트랜잭션으로 커밋한 후 은행을 호출한다는 경계를 명시한다.
- 유즈케이스 별칭은 보고서의 UC3 입금 확인, UC4 운송장 등록, UC5 구매확정 및 지급, UC6 취소·환불과 맞춘다.

클래스·메서드명은 설계 수준 표기이며 현재 Python 구현의 함수명과 일대일로 같다는 뜻은 아니다.
UC1~UC7은 기본 흐름이며 반품·자동 마감·복구의 전체 세부 흐름을 포함하지 않는다.
외부 연동은 프로젝트 검증 환경에서 Mock을 사용한다.

## 렌더링

VS Code의 PlantUML 확장에서 다이어그램 미리보기 또는 내보내기를 사용한다.
PlantUML CLI 사용 시:

```sh
java -jar plantuml.jar -charset UTF-8 -tsvg docs/diagrams/sequence.puml docs/diagrams/usecase.puml
```

Collaboration Diagram과 팀 공통 DCD 원본은 이번 업로드에 포함하지 않았다.

## 다이어그램 보기

- [EscrowUseCase](EscrowUseCase.svg)
- [UC1_TransactionCreation](UC1_TransactionCreation.svg)
- [UC2_JoinTransaction](UC2_JoinTransaction.svg)
- [UC3_DepositConfirmation](UC3_DepositConfirmation.svg)
- [UC4_WaybillRegistration](UC4_WaybillRegistration.svg)
- [UC5_PurchaseConfirmation](UC5_PurchaseConfirmation.svg)
- [UC6_CancellationRefund](UC6_CancellationRefund.svg)
- [UC7_TransactionStatus](UC7_TransactionStatus.svg)
