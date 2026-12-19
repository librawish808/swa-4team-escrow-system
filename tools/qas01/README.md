# QAS-01 원격 부하 시험

`client.py`는 맥북에서 서로 다른 거래에 대한 HTTP 요청을 barrier로 함께 시작한다. HTTPX 연결 한도는 거래 수와 같고 재시도하지 않는다. `peak_client_inflight`는 연결·전송·응답을 기다리는 클라이언트 요청 수이며 서버 병렬 실행 수를 뜻하지 않는다.

`observe.py`는 기존 애플리케이션에 테스트용 repository 하위 클래스를 주입한다. 단건 `claim_once()`와 배치 `evaluate_due_deadlines()`가 반환한 직후 실제 UTC 시각을 기록하여 공통 마감부터 DB 커밋 후 보류 결정 완료까지 측정한다. 한 트랜잭션으로 커밋된 배치는 같은 완료 시각을 사용한다. 관측기 자체는 정책·DB 스키마·워커 수·스케줄러 간격을 변경하지 않는다. 관측 파일 기록 비용은 완료 시각 채집 뒤 발생한다.

`server.py prepare`는 실행별 전용 DB에 승인 거래를 생성한다. 기본적으로 공통 마감에 60초 여유를 준다. 실제 HTTP 부하 시험은 마감 50ms 전 접수나 오래된 스냅샷 경합을 강제하지 않는다. 그 조건은 `server.py benchmark --runs 1000`의 통제 시계 시험으로 별도 확인한다. 통제 시험의 `run_qas01`은 공통 마감부터의 시간을, 기존 `run_qas01_stress`는 각 순차 결정의 처리 시간을 측정하므로 구분한다.

Oracle 실행 경로: `/home/ubuntu/escrow-qas01-20261201`. 테스트 컨테이너: `escrow-qas01-20261201`. 서버의 `127.0.0.1:18081`만 열며 SSH 터널로 접근한다. 프런트엔드는 실행하지 않는다. 은행과 택배는 기존 모의 구현이다. 기본 택배 워커 4개·조회당 3초이므로 1,000건 전체 확인에는 최소 약 750초가 필요하다.

이미지 빌드 및 실행(Oracle, 해당 실행 경로에서):

```sh
sudo docker build -t escrow-qas01:20261201 -f tools/Dockerfile .
sudo docker run -d --name escrow-qas01-20261201 --restart unless-stopped \
  --ulimit nofile=8192:8192 --log-opt max-size=10m --log-opt max-file=2 \
  -p 127.0.0.1:18081:8000 \
  -v "$PWD/app:/srv/app:ro" -v "$PWD/tools:/srv/tools:ro" \
  -v "$PWD/data-final:/data" escrow-qas01:20261201
```

맥북에서 터널 실행:

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18081:127.0.0.1:18081 oracle-instance-1
```

다른 맥북 터미널에서 저장소 루트 기준 실행(새 실행에는 새 DB/컨테이너 경로를 사용):

```sh
ssh oracle-instance-1 'sudo docker exec escrow-qas01-20261201 python tools/server.py prepare --runs 1000 --lead-seconds 60' > /tmp/qas01-fixture.json
backend/.venv/bin/python tools/qas01/client.py \
  --fixture /tmp/qas01-fixture.json --output /tmp/qas01-client.json
ssh oracle-instance-1 'sudo docker exec escrow-qas01-20261201 python tools/server.py audit' > /tmp/qas01-audit.json
```

감사는 마감 후 및 택배 확인 완료 후 실행한다. HTTP 202 수, DB 기한 내 접수 수, 보류 결정 수, 관측 완료 수를 대조한다. 판매자 지급 지시·모의 은행 지급·정합성 위반은 모두 0건이어야 한다. 성능 합격은 별도로 1,000건 모두 공통 마감 후 200ms 이내여야 한다. HTTP 응답 시간에는 맥북·SSH·인터넷·서버 대기가 포함된다.

종료는 `ssh oracle-instance-1 'sudo docker stop escrow-qas01-20261201'`. 최종 시험의 DB·관측 기록은 `data-final/`에 남는다. 첫 시험의 `data/`와 중지된 `escrow-qas01-trial1-20261201` 컨테이너도 보존했다.

2026-12-01 병목 수정 후 재시험은 같은 이미지와 컨테이너 설정을 유지하고 소스·DB 볼륨을 `/home/ubuntu/escrow-qas01-optimized-final2-20261201/{app,tools,data}`로 분리했다. 최초 수정 전 결과와 중간 실패 실행은 보존했다. 비교와 검증 근거는 `docs/test-results/qas01-optimized/REPORT.md`에 기록한다. 위 실행 예시의 DB 볼륨 경로도 새 시험 디렉터리에 맞춰 지정한다.

추가 HTTP 병목 분석의 최종 실행 경로는 `/home/ubuntu/escrow-qas01-http-final-20261201/{app,tools,data}`다. 실행 컨테이너 이름은 같다. [추가 분석 보고서](../../docs/test-results/qas01-http-monitor/REPORT.md)에 CPU steal·메모리·Mac 연결 풀 진단과 원래 클라이언트의 동일 조건 결과를 기록한다. 최종 HTTP p95는 10.977초이며 보류 완료 211.464ms로 200ms 기준은 실패했다.

`monitor.py`는 호스트의 `/proc`만 읽어 약 0.5초마다 CPU steal·API/sshd CPU·RSS·가용 메모리·PSI·I/O·TCP 드롭을 JSONL로 출력한다. 호스트 Python 3.8에서도 실행된다. 아래는 Oracle에서 컨테이너 PID를 확인한 뒤 실행하는 예시다.

```sh
sudo docker inspect --format '{{.State.Pid}}' escrow-qas01-20261201
sudo python3 /home/ubuntu/escrow-qas01-http-final-20261201/tools/monitor.py \
  --pid <위에서_확인한_PID> --seconds 100 --interval 0.5 > host-monitor.jsonl
```

`profile_http.py`는 진단용 ASGI 구간 관측기다. `QAS_HTTP_PROFILE`로 기록 경로를 지정하고 `tools.profile_http:app`을 실행할 때만 사용한다. 공식 최종 비교는 기존 `tools.observe:app`을 유지한다. `trace_client.py`는 HTTPX trace 이벤트로 Mac 내부 단계를 기록하는 별도 진단 도구다.

`client.py --keepalive-connections 0`은 동시 연결 수를 유지하며 완료된 유휴 연결만 보관하지 않는 진단 옵션이다. 생략 시 유휴 연결 한도는 거래 수와 같아 이전 기본값을 유지한다. 이 옵션을 바꾼 실행은 원래 설정과 구분해 보고한다. 이번 동일 조건 최종 시험에는 보고서 폴더에 보존한 `client-original.py`를 그대로 사용했다.

2026-12-02 `tml-server` 시험은 `/home/tmluser2/escrow-qas01-tml-20261202`에 분리했다. Docker가 없어 같은 Oracle 이미지에서 추출한 Python·라이브러리를 사용한다. 앱 44개 소스·패키지·주요 바이너리 해시 일치와 실행 방식 차이는 [tml-server 보고서](../../docs/test-results/qas01-tml-20261202/REPORT.md)에 기록했다. 최종 HTTP p95는 4.688초, 보류 완료는 21.863ms였다. 첫 실행의 접수 전 연결 오류 1건은 별도로 보존했다.

`server.py`는 fixture 경로를 `QAS_FIXTURE`로 지정할 수 있다. 생략 시 기존 `/data/fixture.json`을 사용한다. tml-server의 최종 설정은 `ESCROW_DB_PATH=.../final/data/qas01.sqlite3`, `QAS_OBSERVATIONS=.../final/data/holds.jsonl`, `QAS_FIXTURE=.../final/data/fixture.json`이다. 실행 wrapper와 전체 경로는 위 보고서에서 확인한다. API는 tml-server의 loopback `18081`에만 바인딩하며 맥북에서 `ssh -N -L 127.0.0.1:18081:127.0.0.1:18081 tml-server`로 접근한다. 기존 Oracle 터널과 같은 맥북 포트를 동시에 쓰지 않는다.

## Mac 연결 풀 개선 모드 (2026-12-02 추가 시험)

`client.py --pool retained`는 동시 연결·유휴 연결 한도를 거래 수와 같게 유지하면서 중첩 유휴 검사와 소켓별 가독성 검사를 줄인다. 기본값 `--pool stock`과 보존한 원래 클라이언트는 그대로 사용할 수 있다. 개선 모드는 HTTPX 0.28.1 / HTTPcore 1.0.9의 private hook을 사용하여 그 버전에서만 실행하며, 서버 앱에는 적용되지 않는다. Mac/Linux의 `select.poll`을 사용한다. EOF·만료·재사용·취소·연결 상한을 회귀 검증했다.

같은 tml-server·API 1개·택배 4개·3초 조회·1,000건 barrier·재시도 없음·연결 및 유휴 한도 각각 1,000으로 재시험하여 HTTP 1,000건 모두 202, p95 2.938초였다. 이전 최종 4.688초 대비 37.3% 감소다. 첫 개선의 실패도 포함한 원시 결과와 전체 감사는 [추가 병목 분석 보고서](../../docs/test-results/qas01-tml-http2-20261202/REPORT.md)를 따른다. 새 배포 경로는 `/home/tmluser2/escrow-qas01-http2-20261202`, 최종 DB는 `final/data/qas01.sqlite3`다. 이미 사용한 fixture를 재전송하면 중복 요청이므로 새 시험에는 새 DB·거래·fixture를 준비한다.
