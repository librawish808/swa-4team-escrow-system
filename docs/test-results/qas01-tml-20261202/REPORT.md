# QAS-01 tml-server 1,000건 실제 HTTP 부하 시험

2026-12-02. 맥북에서 SSH `tml-server`로 기존 최종 소스의 1,000건 동시 부하를 실행했다. **최종 1,000건 모두 HTTP 202, HTTP p95 4.688초**다. Oracle 최종 10.977초보다 **57.3% 감소**했다. 공통 마감 → 보류 커밋 완료는 **21.863ms**, 1,000건 모두 200ms 기준을 충족했다.

서버의 CPU steal은 최종 burst 관측 구간에서 0%였으며, API 프로세스의 관측 CPU 시간은 약 0.67초였다. 기존 Micro VM의 CPU 할당 제약이 여기서는 관측되지 않았다. 서버·커널·네트워크·컨테이너 실행 방식도 달라졌으므로 개선분 전체를 CPU 하나의 인과 효과로 확정하지 않는다.

## 최종 결과와 Oracle 비교

| 지표 | Oracle 최종, 12월 1일 | tml-server 최종, 12월 2일 |
| --- | ---: | ---: |
| HTTP 요청 / 최대 미완료 요청 | 1,000 / 1,000 | 1,000 / 1,000 |
| HTTP 202 / 오류 | 1,000 / 0 | 1,000 / 0 |
| HTTP p50 | 8,982.739ms | 2,293.405ms |
| HTTP p95 | 10,977.068ms | **4,687.627ms** |
| HTTP p99 | 11,005.328ms | 4,821.536ms |
| HTTP 최대 | 11,022.844ms | 4,917.170ms |
| burst 전체 | 11.060초 | 4.944초 |
| 처리량 | 90.42 req/s | 202.29 req/s |
| 공통 마감 → 보류 완료 최대 | 211.464ms | **21.863ms** |
| 200ms 이내 보류 | 0 / 1,000 | **1,000 / 1,000** |
| 기한 내 접수 | 1,000 | 1,000 |
| 판매자 지급 지시 / 모의 지급 | 0 / 0 | 0 / 0 |
| 정합성 위반 | 0 | 0 |

[최종 HTTP 원시](final/mac-http-1000.json), [최종 마감 후 감사](final/audit-after-deadline.json), [Oracle 보고서](../qas01-http-monitor/REPORT.md), [집계 결과](comparison.json), [집계 코드](analyze.py).

최종 클라이언트 UTC 시작은 `04:53:20.749132`, 서버 공통 마감은 `04:54:22.266986`다. 두 기계의 시계 차이를 보정하면 시작 시 마감까지 약 59.46초였다. 1,000개 요청 시작 분산은 121.282ms다. `peak_client_inflight=1000`은 전송·응답 대기를 포함한 클라이언트 미완료 요청 수이며 서버 1,000개 동시 실행을 뜻하지 않는다. HTTP 시간과 공통 마감 이후 보류 시간은 서로 다른 측정이다. 실제 HTTP burst는 마감 50ms 전 접수·오래된 스냅샷 경합을 강제하는 통제 시험을 대체하지 않는다.

## 하드웨어와 모니터링

`tml-server`는 AMD Ryzen 9 9950X3D, 16코어·32논리 CPU, RAM 94,142MiB(약 91.9GiB), Ubuntu 커널 `6.14.0-37-generic`의 공유 서버다. 시작 시 load average는 약 0.22였으며 기존 프로세스·GPU·시스템 서비스를 변경하지 않았다. [사양](hardware.txt).

| 부하 구간 관측 지표 | Oracle 최종 | tml-server 최종 |
| --- | ---: | ---: |
| CPU steal, tick 가중 평균 | 31.33% | **0%** |
| CPU steal, 최대 샘플 | 68.93% | **0%** |
| 최소 가용 메모리 | 357.52MiB | 49,898.69MiB |
| API 최대 RSS, 구간 내 샘플 | 90.00MiB | 65.57MiB |
| API CPU 시간, 구간 내 카운터 차 | 5.38초 | 0.67초 |
| I/O wait, tick 가중 평균 | 3.19% | 0.007% |
| swap in / out 증가 | 0 / 0 | 0 / 0 |
| OOM 증가 | 0 | 0 |
| TCP listen overflow / drop 증가 | 0 / 0 | 0 / 0 |

호스트 전체 idle은 tml-server 부하 구간에서 약 99.18%였다. CPU 비율은 32개 논리 CPU를 합산한 값이므로 단일 API 코어 점유율과 다르다. 새 API는 1프로세스이며 멀티프로세스로 늘리지 않았다. cgroup 조상까지 확인했으며 별도 CPU quota·메모리 상한은 없었다. [프로세스 설정](final/process-runtime.json), [cgroup 설정](runtime/cgroup-limits.json).

기존 서버에는 시험 시작 전부터 swap 약 7.8GiB 사용과 과거 OOM 카운터가 있었다. 위 값은 부하 구간의 **증가분**이며 기존 누적값을 이번 시험의 문제로 해석하지 않는다. 다른 사용자의 프로세스가 있는 공유 호스트이므로 호스트 전체 지표를 이 앱만의 사용량으로 해석하지 않는다.

[호스트 JSONL](final/host-monitor-burst.jsonl)은 약 0.5초 간격이다. 이번 서버 시계가 Mac보다 약 2.059초 앞서 있어 최소 RTT 시계 probe로 관측 구간만 정렬했다(불확실성 약 ±104ms). API CPU의 0.67초는 구간 내 첫 샘플부터 마지막 샘플까지의 카운터 차이며 전체 요청의 정확한 누적 CPU 시간이나 HTTP 시간의 분해값이 아니다. 요청 HTTP 시간은 Mac의 monotonic clock, 보류 시간은 서버 시각끼리 계산했다. 서로 다른 기계의 시각 차이를 요청 지연으로 사용하지 않았다. [시계 정렬 기록](runtime/clock-alignment.json).

## 유지한 조건과 실행 방식 차이

- 앱 Python 소스 **44개 전부 Oracle 최종본과 SHA256 일치**. [대조](runtime/app-source-verification.json), [배포 전체 소스 해시](server-source-sha256.json). 앱·지급 정책·DB 스키마 변경 없음.
- 이전에 보존한 **원래 클라이언트** `../qas01-http-monitor/client-original.py`를 그대로 실행했다. SHA256 `24ba4f22364662236cc901131b5ae0d4c5a1c03ad712c5489d13c884bfb76ddc`. Mac HTTPX 0.28.1·HTTPcore 1.0.9, 동시 연결/유휴 연결 한도 모두 1,000, barrier, 재시도 없음, 같은 JSON 입력과 고유 거래 ID 조건이다. [클라이언트 실행 정보](runtime/mac-client.json).
- API 1프로세스, 택배 4워커, 조회당 3초, 만료 폴링 50ms, backlog 2048, nofile 8192, access log 없음, SQLite WAL·NORMAL·timeout 5초, 모의 은행·택배를 유지했다. 최종은 기존 `tools.observe:app`만 사용하며 추가 ASGI 구간 프로파일러를 넣지 않았다. Python 기본 executor의 자동 스레드 상한은 각 호스트 CPU 수를 따른다.
- Docker가 없고 user namespace도 허용되지 않아, Oracle의 기존 이미지 `sha256:75167485feb88262a3fe2a0c2956e0b94ab629f2c8c971a7643223529a2a3821`에서 사용자 공간 파일을 export했다. 전용 디렉터리에 추출한 이미지의 동적 로더·Python·공유 라이브러리로 실행했다. **Python 3.12.16, SQLite 3.46.1, 패키지 freeze 전부 일치**하고 Python 실행 파일·libpython·SQLite 확장 해시도 일치한다. [검증](runtime/runtime-verification.json), [tml Python](runtime/tml-python.json), [Oracle Python](runtime/oracle-python.json), [패키지](runtime/package-versions.txt).
- 따라서 Docker 컨테이너 자체를 실행한 것은 아니다. Oracle은 Docker 포트 매핑을 거쳤고 tml-server는 host loopback `127.0.0.1:18081`에 직접 바인딩했다. 양쪽 모두 Mac `127.0.0.1:18081` → SSH local forwarding 경로다. 커널·스토리지·네트워크·기본 executor 상한도 달라져 하드웨어만의 통제 실험으로 해석할 수 없다.
- 배포 경로 `/home/tmluser2/escrow-qas01-tml-20261202`, 소스 `source/`, 최종 DB·관측 `final/data/`. [Python 실행 wrapper](runtime/python-runtime.sh), [서버 실행 wrapper](runtime/run-server.sh). 기존 프로세스·GPU는 건드리지 않았고 새 런타임 의존성을 설치하지 않았다. 서버는 `nohup`으로 실행하며 재부팅 후 자동 재시작 설정은 하지 않았다.
- 호스트의 `/data` 경로를 쓰지 않도록 시험 도구 `server.py`에 `QAS_FIXTURE` 환경변수만 추가했다. 기본값은 기존 `/data/fixture.json`을 유지한다. 앱 동작 변경이 아니다. 별도 smoke DB의 2건 접수·VALID·HOLD·지급 0을 확인했다. [smoke 기록](smoke.json).

## 첫 실패와 진단 실행도 보존

| 실행 | HTTP 202 | 연결 오류 | HTTP p95 | 비고 |
| --- | ---: | ---: | ---: | --- |
| 첫 원래 클라이언트 실행 | 999 | 1 | 6.043초 | DB 접수도 999건 |
| 별도 HTTPX trace 진단 | 1,000 | 0 | 6.100초 | 추가 trace 비용 포함 |
| 최종 원래 클라이언트 실행 | 1,000 | 0 | **4.688초** | 전체 조회 완료까지 감사 |

첫 오류는 `RemoteProtocolError: Server disconnected without sending a response.`였으며 fixture index 462의 거래는 서버 접수 기록도 없었다. 첫 실행의 마감 감사에서는 999건 HOLD(27.364ms), 미접수 거래 1건의 모의 지급 1건이었다. **기한 내 정상 접수된 거래의 지급은 0건**이며 정합성 위반도 없었다. 미접수 거래에 기존 마감 정책이 적용된 지급을 정상 접수 거래의 오지급과 구분한다. [첫 HTTP 기록](trial1-disconnect/mac-http-1000.json), [첫 감사](trial1-disconnect/audit-after-deadline.json).

API 로그에 해당 요청의 앱 오류는 없었고 SSH 터널에도 channel 오류 출력이 없었다. API nofile 8192, SSH 사용자 프로세스 nofile 1024를 확인했으나 FD 고갈을 입증하지 못했다. 그 뒤 trace와 최종 실행에서는 재현되지 않았다. **첫 연결 종료 원인은 미확정**이며 이를 수정했다고 주장하지 않는다. 첫 실행을 지우지 않고 별도 DB로 보존했다. 최종 한 번의 1,000건 성공을 지속 부하에서 오류가 없다는 보증으로 확대하지 않는다.

첫 실행과 trace 진단은 전체 택배 조회가 끝나기 전에 중지했다. 전 건 VALID 판정에는 최종 실행만 사용한다. 중간 실행의 큐가 최종 부하에 자원을 사용하지 않도록 각 서버를 중지한 후 다음 전용 DB로 실행했다.

진단 trace에서는 Mac CPU 4.379초, 본문 수신 완료 → `send()` 반환 p95 99.298ms였다. 최종 계측 없는 실행의 Mac CPU는 3.03초(user 2.25 + sys 0.78)로 전체 4.944초에서 여전히 큰 작업량이다. 이 수치를 서버 처리 시간으로 해석하거나 서로 다른 실행의 시간을 합산하지 않는다. [진단 trace](trace/client-trace.json), [진단 집계](trace/summary.json), [최종 Mac 자원](final/mac-resource.txt).

## 검증 상태

앱 소스는 변경하지 않았으므로 이전의 102개 비 PostgreSQL 회귀 결과를 새로 실행한 것처럼 보고하지 않는다. 이번에는 배포 해시·바이너리·패키지 일치, 2건 smoke, 실제 최종 1,000건 HTTP와 마감 후 감사, 시험 도구 구문 검사를 수행했다. QAS-02/PostgreSQL 및 별도 통제 시계 시나리오는 이번 실행 범위에 포함하지 않았다.

UTC `05:06:24.737006` [최종 감사](final/audit-final-completed.json)에서 **접수·기한 내 접수·VALID·보류 결정 각각 1,000건**, 지급 지시·모의 지급·정합성 위반 각각 **0건**이었다. 이후 SQLite backup API로 일관된 백업을 생성해 맥북으로 가져왔다. [검증 스크립트](final/verify_evidence.py)의 **18개 근거 대조 전부 통과**: fixture·응답·DB의 ID와 시각, 최초 보류 시각 보존, 중복 없는 관측 1,000개, 전 건 VALID, 지급 0, 백업 무결성 및 거래/접수/지시/이체 건수 `1,000/1,000/0/0` 일치를 확인했다. 공통 마감 200ms 판정도 전 건 통과했고 여유는 178.137ms였다. [검증 결과](final/verification.json), [DB 백업](final/final-database.sqlite3.gz), [보류 관측](final/hold-completions-final.jsonl), [근거 해시](final/evidence-sha256.json).

최종 API는 loopback에서 계속 실행 중이며, smoke·첫 실행·trace 서버는 중지했다. 서버를 종료할 때는 전용 `final/server.pid`의 프로세스가 위 배포 경로의 실행인지 확인한 후 해당 PID에만 SIGTERM을 보낸다. 기존 Oracle 서버와 다른 사용자의 프로세스는 변경하지 않았다.
