# 공개 데모 배포 검증

배포일: 2026-12-03. 주소: **https://ace-marked-tigers-appears.trycloudflare.com**

`tml-server`에 별도 고객 데모를 배포하고 Mac의 실제 Chrome에서 HTTPS 거래 흐름을 검증했다. 도메인 구매 없이 Cloudflare Quick Tunnel을 사용한다. 기존 부하 테스트 서비스·데이터는 유지하고 신규 고객 DB를 사용했다. 실제 결제·송금·배송은 발생하지 않는다.

| 확인 항목 | 결과 | 증거 |
| --- | --- | --- |
| 일반 DNS와 인증서 검증을 통한 공개 HTTPS 접속 | 홈 200, 고객 세션 200 | [HTTPS 검사](https-checks.json) |
| 판매자 가입·거래 등록·공개 주소의 초대 링크 | 성공 | [브라우저 검증](browser-verification.json) |
| 별도 구매자 모바일 세션의 가입·배송지 입력·참여 | 성공 | [브라우저 검증](browser-verification.json) |
| 테스트 입금·판매자 운송장·구매자 확정 | COMPLETED, 반복 확정에도 완료 기록·지급 각 1건 | [브라우저 검증](browser-verification.json), [복원 DB 검사](backup-verification.json) |
| 비로그인 거래 접근·잘못된 역할·CSRF 누락·외부 출처 | 각각 거부 | [브라우저 검증](browser-verification.json) |
| QAS·벤치마크·초기화·문서 경로 차단 | API 404, 기술 화면 홈 이동 | [HTTPS 검사](https-checks.json), [서버 테스트](backend-tests.txt) |
| 데모 안내·모바일 화면·가로 넘침·JS 예외 | 안내 표시, 가로 넘침과 예외 없음 | [홈 모바일](home-mobile-dark.png), [거래 완료 모바일](completed-mobile-dark.png), [홈 데스크톱](home-desktop.png) |
| API 서비스 재시작 후 인증과 거래 유지 | 세션 유효, COMPLETED 유지 | [재시작 검증](restart-persistence.json) |
| 고객·QAS DB 백업을 임시 위치에 복원 | SHA-256 일치, 두 DB 무결성 ok | [백업 복원 검증](backup-verification.json) |
| 서버 프로세스·부팅 설정·접속 포트·권한 | 3개 서비스와 백업 타이머 active/enabled, Linger yes, loopback 전용 | [서비스 검사](service-verification.json) |
| 고객·공개 경로 회귀 테스트 | 15개 통과 | [테스트 로그](backend-tests.txt) |
| Python lint·정적 타입 | 통과 | [Ruff](python-lint.txt), [ty](python-types.txt) |
| Next.js 프로덕션 빌드·TypeScript·변경 파일 ESLint | 통과 | [빌드](build.log), [TypeScript](frontend-types.txt), [ESLint](frontend-lint.txt) |

검증 시 가상 계정 2개와 거래 1개를 생성했다. 운영 중인 DB를 덮어쓰는 복구나 실제 호스트 재부팅은 수행하지 않았다. 백업은 같은 서버에 보관한다. 공개 터널은 임시 주소이며 가용성·고정 주소·1,000건 동시 요청을 보장하지 않는다. 이번 배포 검증은 부하 성능 검증이 아니다.

공개 진입점을 `backend/app/public_demo.py`로 추가했고 `frontend/app/layout.tsx`의 공개 데모 안내, `frontend/next.config.ts`의 기술 화면 리디렉션을 추가했다. 로컬 개발은 기존 진입점을 계속 사용한다. 운영 스크립트와 테스트는 `tools/public_demo/`, `backend/tests/test_public_demo.py`에 있다. 서비스 정의·바이너리 체크섬은 [ops](ops/)에 기록했다.

[운영 안내](../../PUBLIC-DEMO.md)
