# 공개 HTTPS 데모

2026-12-03 배포 주소: **https://ace-marked-tigers-appears.trycloudflare.com**

판매자와 구매자는 각각 회원가입한다. 판매자가 거래를 등록하고 초대 링크를 공유하면 구매자가 참여한다. 테스트 입금·운송장·구매확정까지 사용할 수 있다. 실제 금융·배송 연동은 없으며 가상의 계정과 배송지만 사용한다. 기존 부하 테스트와 별도 DB를 사용한다.

## 실행 구성

```text
인터넷 → Cloudflare HTTPS → 서버의 cloudflared
       → 127.0.0.1:18100 Next.js → 127.0.0.1:18101 고객 API → Supabase PostgreSQL
```

- SSH: `ssh tml-server`, 사용자 `tmluser2`.
- 배포 경로: `/home/tmluser2/escrow-public-demo-20261203`.
- 코드: `source/backend`, `source/frontend`, `source/tools/public_demo`.
- 고객 데이터: Supabase PostgreSQL 17.12, 서울 session pooler, `escrow_customer` 스키마의 10개 테이블. 계정·세션·거래·테스트 지급 기록을 보존한다. 기존 자체 회원 인증을 유지한다.
- 연결 설정: 서버의 `supabase.json`과 CA 파일은 600 권한이며 `backend.env`의 `CUSTOMER_POSTGRES_CONFIG`, `CUSTOMER_POSTGRES_SCHEMA`가 지정한다. 인증서·호스트를 검증하는 `sslmode=verify-full`을 사용한다. 비밀번호를 저장소에 넣지 않는다.
- QAS 데이터: 기존 `data/qas.sqlite3`. 이전한 `data/customer.sqlite3`는 복사 당시 원본으로 보존하며 신규 고객 거래는 PostgreSQL에만 저장한다.
- 런타임: 배포 경로 안의 Node.js 24.23.0, Python 3.12.16, cloudflared 2026.11.2. 기존 부하 테스트 디렉터리에 의존하지 않는다.
- 프런트엔드는 `PUBLIC_DEMO=true`, `BACKEND_URL=http://127.0.0.1:18101`로 빌드한다. API는 `app.public_demo:app`로 실행한다.
- HTTPS 세션 쿠키는 Secure·HttpOnly·SameSite=Lax를 사용한다. 변경 요청은 세션별 CSRF 토큰과 현재 공개 출처를 검사한다.
- 고객 API 외 QAS·벤치마크·초기화·API 문서 경로는 서버에서 404로 차단한다. 기술 시연 페이지는 홈으로 이동한다.
- 애플리케이션 포트는 loopback에서만 수신한다. 서버의 80/443 포트를 열지 않는다.

사용자 systemd 서비스가 실행하며 `Linger=yes`다. 맥북이나 SSH 세션을 종료해도 실행된다. 서비스 자동 재시작과 부팅 시 시작을 설정했다. 실제 호스트 재부팅은 수행하지 않았다.

## 상태와 현재 주소 확인

```sh
ssh tml-server 'cat /home/tmluser2/escrow-public-demo-20261203/public-url.txt'
ssh tml-server 'systemctl --user status escrow-public-demo-backend.service escrow-public-demo-frontend.service escrow-public-demo-tunnel.service --no-pager'
ssh tml-server 'journalctl --user -u escrow-public-demo-backend.service -u escrow-public-demo-frontend.service -u escrow-public-demo-tunnel.service -n 60 --no-pager'
```

API나 화면만 다시 시작할 때는 해당 서비스만 재시작한다. **터널을 재시작하면 주소가 바뀔 수 있다.** 새 주소는 `public-url.txt`에 기록되며 `run_tunnel.py`가 허용 출처를 갱신하고 API를 재시작한다. 주소 파일은 마지막 발급 주소이므로 서비스 상태와 실제 HTTPS 접속도 확인한다. 이전 주소로 공유한 초대 링크는 새 주소로 다시 공유한다.

```sh
ssh tml-server 'systemctl --user restart escrow-public-demo-backend.service'
ssh tml-server 'systemctl --user restart escrow-public-demo-frontend.service'
```

화면을 변경할 때는 서버의 `source/frontend`에서 전용 Node.js를 PATH에 넣고 `PUBLIC_DEMO=true BACKEND_URL=http://127.0.0.1:18101 NEXT_TELEMETRY_DISABLED=1 npm run build`를 실행한 뒤 프런트엔드 서비스를 재시작한다. systemd의 환경변수만 바꿔서는 이미 빌드한 안내문·리디렉션 설정이 바뀌지 않는다.

## 백업과 복구

`escrow-public-demo-backup.timer`가 매일 서버 시간 자정 이후 5분 이내 백업한다. 놓친 실행은 다음 시작 시 수행한다. 고객 PostgreSQL의 10개 테이블은 REPEATABLE READ·READ ONLY 트랜잭션으로 일관된 스냅샷을 만들어 `customer-postgres.json.gz`에 저장한다. QAS DB는 SQLite backup API로 복사·검사해 `qas.sqlite3.gz`에 저장한다. `backups/<UTC 시각>/manifest.json`에는 파일별 SHA-256과 고객 테이블별 건수를 기록한다. 백업 서비스는 `backend.env`를 읽어 현재 고객 DB를 선택한다.

백업에는 비밀번호 해시·세션 등 비공개 데이터가 포함된다. 백업 디렉터리는 700 권한이다. 고객 백업은 애플리케이션 10개 테이블의 논리 백업이며 Supabase 전체 설정·역할을 포함하지 않는다. 보관 기간에 따른 자동 삭제는 설정하지 않았다. 같은 서버의 백업이므로 서버 자체 손실을 대비한 외부 백업은 별도다.

```sh
ssh tml-server 'systemctl --user start escrow-public-demo-backup.service'
ssh tml-server 'systemctl --user list-timers escrow-public-demo-backup.timer --no-pager'
ssh tml-server 'journalctl --user -u escrow-public-demo-backup.service -n 10 --no-pager'
```

고객 백업은 SHA-256을 대조한 뒤 `python-runtime -m app.customer.migration --restore-backup <백업파일> --config <supabase.json> --schema <새 escrow_ 스키마> --report <결과파일>`로 빈 전용 스키마에 복원한다. 서버의 `PYTHONPATH`에 `source/backend`를 지정한다. 도구는 기존 데이터가 있는 대상을 거부하고 복원 전후 모든 필드의 해시를 검사한다. 별도 임시 스키마에서 실제 복원을 검증했다. 운영 데이터를 덮어쓰는 복구는 실행하지 않았다.

복원한 스키마로 서비스까지 전환하려면 API·백업 타이머를 중지하고 현재 설정과 최신 데이터를 보존한 뒤 `CUSTOMER_POSTGRES_SCHEMA`를 변경한다. API 재시작 후 로그인·거래·백업을 확인하고 타이머를 재개한다. QAS 복구는 gzip을 임시 경로에 풀어 무결성을 검사하고, API가 완전히 종료된 상태에서 기존 DB·WAL·SHM을 함께 보존한 뒤 교체한다.

2026-12-03 이전 시점의 SQLite 원본과 `rollback/` 설정도 남겨 두었다. 전환 후 PostgreSQL에 새 거래가 저장되었으므로 오래된 SQLite로 단순 되돌리면 신규 데이터가 누락된다. 복구에는 최신 PostgreSQL 백업이나 데이터 대조가 필요하다.

## 임시 주소의 범위

[Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)은 도메인·계정 없이 제공되는 테스트용 HTTPS 주소다. 고정 주소나 가용성 보장이 없고 동시 처리 중 요청은 200개로 제한된다. **공개 체험용으로 사용하며, 기존 1,000건 동시 부하 테스트는 이 주소를 통해 실행하지 않는다.** 장기간 고정 링크가 필요하면 별도 도메인 또는 고정 호스팅 주소로 전환한다.

검증 증거와 변경 사항은 [배포 검증 결과](test-results/public-demo-20261203/REPORT.md), [Supabase 이전 검증](test-results/supabase-20261203/REPORT.md)에 기록했다. 운영 도구는 [tools/public_demo](../tools/public_demo/)에 있다.
