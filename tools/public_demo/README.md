# Public demo tools

실행 중인 서버·포트·주소·서비스·복구 방법은 [운영 안내](../../docs/PUBLIC-DEMO.md)를 참조한다.

- `run_tunnel.py --base <deployment>`: 전용 cloudflared를 실행하고 발급된 주소를 `backend.env`의 `CUSTOMER_ALLOWED_ORIGINS`와 `public-url.txt`에 반영한다. 이 도구는 서버의 고객 API 서비스를 재시작한다.
- `backup.py --base <deployment>`: `CUSTOMER_POSTGRES_CONFIG`가 지정되면 고객 PostgreSQL의 10개 테이블을 일관된 읽기 전용 스냅샷으로 압축한다. 미지정 시 고객 SQLite를 백업한다. QAS는 항상 SQLite backup API로 복사·검사·압축한다. 서버의 `backend.env`와 `PYTHONPATH`를 적용해 실행한다. Python 3.12 이상이 필요하다.
- `configure_supabase.py`: 맥북 터미널에서 `python3 tools/public_demo/configure_supabase.py`로 실행한다. SSH로 서버에 연결한 뒤 DB 비밀번호를 화면에 표시하지 않고 입력받는다. DB 인증·클라이언트 TLS 인증서 검증 후 서버 배포 경로의 `supabase.json`에 600 권한으로 저장한다. 명시적인 읽기 전용 트랜잭션에서 조회를 검증하고 `supabase-connection-check.json`을 남긴다. 풀러 뒤의 `pg_stat_ssl`이나 접속 시 옵션 전달 여부에 의존하지 않는다. 앱 전환·테이블 생성·데이터 이전은 수행하지 않는다. 전용 서버의 `runtime/prod-ca-2021.crt`가 필요하다.
- `verify-browser.cjs`: 실제 공개 주소에서 두 가상 계정과 한 거래를 생성하는 브라우저 검증이다. 운영 데이터를 대상으로 실행하지 않는다. 설치된 Playwright와 Chrome을 사용한다. 테스트 계정 비밀번호와 세션을 결과에 출력하지 않는다.

```sh
PUBLIC_DEMO_URL=https://현재주소.trycloudflare.com \
PUBLIC_DEMO_ARTIFACT_DIR=/absolute/path/to/artifacts \
PLAYWRIGHT_MODULE_PATH=/absolute/path/to/node_modules/playwright \
node tools/public_demo/verify-browser.cjs
```

브라우저 검증은 재시작 검증용 세션을 `/tmp/escrow-public-demo-verification-session.json`에 600 권한으로 잠시 남긴다. 이 파일은 비공개로 취급하고 재시작 검증이 끝나면 삭제한다. 이번 검증에서는 삭제했다. 서버 서비스 정의와 런타임 체크섬의 배포 시점 사본은 [검증 기록의 ops 디렉터리](../../docs/test-results/public-demo-20261203/ops/)에 있다.

데이터 이전 도구는 `backend/app/customer/migration.py`다. 쓰기를 중단하고 원본을 백업한 뒤 `python -m app.customer.migration --sqlite <원본> --config <비공개설정> --schema escrow_customer --report <결과파일>`로 실행한다. 기존 데이터가 있는 대상은 거부하며 10개 테이블의 모든 값이 일치해야 커밋한다. `--restore-backup <customer-postgres.json.gz>`로 별도 빈 스키마에 복원할 수도 있다. 도구 자체는 실행 중인 서비스의 설정을 바꾸지 않는다. 공개 데모의 실제 이전·전환·백업 복원 결과는 [이전 검증 기록](../../docs/test-results/supabase-20261203/REPORT.md)에 있다.
