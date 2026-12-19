# Supabase 고객 DB 이전 검증

2026-12-03 19:01 KST, `tml-server` 공개 데모의 고객 저장소를 SQLite에서 Supabase PostgreSQL 17.12로 전환했다. 기존 공개 주소와 자체 회원 인증을 유지한다. 실제 결제·송금·배송은 발생하지 않는다.

- 공개 주소: https://ace-marked-tigers-appears.trycloudflare.com
- 대상: 서울 session pooler, 전용 `escrow_customer` 스키마. 인증서·호스트 검증 TLS 적용.
- API 중단: 중지 명령부터 새 PostgreSQL readiness 성공까지 **1.975초**. 프런트엔드·터널은 유지했다.
- 원본: 고객 SQLite 파일과 전환 전 설정·백업을 서버에 보존했다. 이후 신규 고객 데이터는 PostgreSQL에 기록된다.

## 데이터 일치

복사 직전에 API 쓰기를 중단하고 SQLite 일관된 백업을 생성했다. 전용 스키마의 10개 테이블을 한 트랜잭션으로 복사하고 모든 컬럼·값의 SHA-256을 원본과 비교했다. 커밋 후 별도 스냅샷도 전부 일치했다. 비밀번호 해시·로그인 세션·만료 시각·배송지·테스트 입금/지급 기록을 포함한다. 결과 파일에는 민감한 행 데이터를 남기지 않았다.

| 테이블 | 복사 건수 | 일치 |
| --- | ---: | --- |
| transactions | 3 | 전체 |
| operation_claims | 2 | 전체 |
| customer_users | 5 | 전체 |
| customer_sessions | 8 | 전체 |
| customer_auth_attempts | 7 | 전체 |
| customer_details | 3 | 전체 |
| customer_events | 11 | 전체 |
| customer_deposits | 2 | 전체 |
| customer_transfers | 2 | 전체 |
| customer_shipments | 2 | 전체 |

계정·거래 건수에는 검증용 가상 데이터도 포함된다. [전체 대조 결과](migration-report.json), [서비스 전환 결과](cutover-report.json).

Supabase pooler의 텍스트 결과가 부동소수점 만료 시각을 반올림하는 현상을 실제 통합 테스트에서 발견했다. 만료 시각 컬럼은 DOUBLE PRECISION을 사용하고, 고객 조회·스냅샷은 바이너리 결과로 읽어 원본 값을 정확히 보존했다. 수정 후 전체 테스트와 실제 이전이 통과했다.

## 실제 공개 서비스 검증

1. 이전 전 실제 Chrome에서 판매자·구매자 가입과 가상 거래를 완료했다.
2. 이전 전 발급된 판매자 세션을 그대로 사용해 이전 후 인증에 성공했다. 완료 거래 API의 전체 JSON을 이전 전과 깊은 비교해 일치를 확인했다. API 재시작 후에도 세션과 거래가 유지됐다.
3. 이전 후 Chrome의 데스크톱·모바일 화면에서 새 계정 2개와 새 거래 1개를 만들고 초대·참여·입금·운송장·구매확정까지 완료했다. 반복 구매확정에도 지급 기록은 한 건이었다. 화면 새로고침 후 상태가 유지되고 브라우저 예외가 없었다.
4. PostgreSQL 직접 조회로 신규 거래 COMPLETED와 지급 1건을 확인했다. 계정은 7개, 거래는 4개가 됐다. 이전 SQLite 파일의 SHA-256은 신규 거래 처리 전후 동일했다.
5. Secure·HttpOnly·SameSite 쿠키, 비회원 거부, CSRF·허용 출처 검사와 기술 API 차단을 재검증했다. 데스크톱 홈과 모바일 완료 화면을 렌더링해 확인했다.

증거: [기존 세션·거래 유지](preserved-session-and-transaction.json), [기존 거래 화면](existing-transaction-after-migration.png), [이전 전 브라우저](before-migration-browser/browser-verification.json), [이전 후 브라우저](after-migration-browser/browser-verification.json), [모바일 완료 화면](after-migration-browser/completed-mobile-dark.png), [최종 DB 확인](final-database-verification.json).

고객 스키마에 `anon`, `authenticated`, `service_role`의 USAGE 권한이 없는 것을 확인했다. DB 비밀번호와 CA·환경 설정은 서버의 비공개 파일로 유지한다. 실제 고객 데이터와 브라우저 쿠키는 결과에 저장하지 않았고 검증용 임시 세션 파일도 삭제했다. 회원 정보는 기존 자체 인증 테이블이며 Supabase Auth의 Users로 옮기지 않았다.

## 테스트와 백업

- 실제 Supabase 통합 테스트 **16개 통과**: 기존 고객 흐름, 두 앱 인스턴스의 참여 경합·동시 구매확정, 단일 지급, 연결 재수립, 매개변수 바인딩, API 역할 차단, SQLite 이전 후 세션 유지, 기존 대상 덮어쓰기 거부. 각 테스트의 임시 스키마는 정리했다. [로그](postgres-integration-tests.txt)
- SQLite 회귀 **15개 통과**, readiness 변경 후 공개 데모 **2개 통과**. [회귀 로그](sqlite-regression-tests.txt), [readiness 회귀](health-regression-tests.txt)
- 변경 Python 파일 Ruff·ty 통과. Ruff는 FastAPI Depends의 불변 기본 인자를 허용하는 설정을 사용했다. [Ruff](python-lint.txt), [ty](python-types.txt)
- 백업 서비스를 PostgreSQL 설정에 연결했다. 고객 10개 테이블은 REPEATABLE READ·READ ONLY 스냅샷 gzip, QAS는 SQLite backup API gzip으로 저장한다. 파일별 SHA-256을 기록한다.
- 실제 고객 백업을 새 임시 PostgreSQL 스키마에 복원해 10개 테이블 전체 값이 일치함을 확인했다. 복원 스키마의 API 역할 접근도 차단됐고 검증 후 해당 임시 스키마만 삭제했다. QAS gzip을 풀어 SQLite 무결성도 확인했다. [백업 복원 증거](backup-restore-verification.json)
- 신규 브라우저 거래 완료 후 백업을 한 차례 더 생성했다. API·화면·터널·일일 백업 타이머가 active/enabled이고 마지막 백업 성공을 확인했다. [서비스 상태](services.txt)

## 구현과 운영 범위

`customer/postgres.py`는 기존 고객 트랜잭션 경계를 PostgreSQL에 연결한다. `customer/migration.py`는 복사·백업 복원과 전체 데이터 대조를 담당한다. 고객 SQL과 요청 중복 방지는 SQLite·PostgreSQL에서 공유하며, 기본 로컬 SQLite 실행은 유지한다. 새 패키지 의존성은 추가하지 않았다.

고객 작업은 기존 직렬 처리 계약을 유지하며 PostgreSQL advisory transaction lock을 사용한다. 이번 작업은 데이터 이전·정합성·공개 기능 검증이며 **1,000건 동시 부하 성능을 재검증하지 않았다**. 기존 QAS 부하 테스트 서버·포트는 변경하지 않았다. Quick Tunnel은 임시 체험용 주소이고 백업은 같은 서버에 저장된다. 전환 후 새 데이터가 있으므로 오래된 SQLite로 단순 복귀하면 신규 데이터가 누락된다.

현재 설정·백업·복구 명령은 [운영 안내](../../PUBLIC-DEMO.md)를 참조한다.
