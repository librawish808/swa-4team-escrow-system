# QAS-01: 4.69초 HTTP 지연 원인과 Mac 클라이언트 병목 개선

2026-12-02, Mac → SSH → `tml-server` 실제 1,000건 동시 부하. **HTTP p95는 이전 최종 4,687.627ms에서 2,937.892ms로 37.3% 감소**, 1,000건 모두 HTTP 202·오류 0건이었다. 이번에 수정한 것은 **부하 발생용 Mac 클라이언트**다. 서버 앱 Python 44개 소스는 이전 최종과 전부 일치하며, 하드웨어와 API·워커·DB 설정을 유지했다. 원래 클라이언트도 보존했다.

## 왜 4.69초였는가

4.69초는 서버 함수 하나의 실행 시간이 아니라 **Mac 요청 시작부터 응답 처리 완료까지의 p95**였다. HTTPX 연결 배정·전송 대기·SSH·서버 처리·응답 수신이 포함된다. `peak_client_inflight=1000`도 서버가 1,000개를 동시에 실행했다는 의미가 아니다.

원래 클라이언트 그대로 실행한 이번 진단에서는 HTTP p95가 **6,048.432ms**였지만, 같은 실행의 서버 ASGI 진입 → 응답 전송 완료 p95는 **39.923ms**, 쓰기 잠금 대기 p95 **0.007ms**, 서비스 쓰기 구간 p95 **0.516ms**였다. 서버 ASGI 측정은 커널·소켓에서 ASGI 진입 전 대기를 포함하지 않는다. 서로 다른 구간의 p95를 빼서 요청별 지연 분해로 해석하지 않는다. [원래 클라이언트 HTTP](profile-stock/client.json), [동일 실행 ASGI 원시](profile-stock/http-profile.json), [집계](summary.json).

Mac의 HTTPcore 1.0.9 연결 풀은 유휴 연결마다 풀 전체를 다시 확인하는 중첩 검사를 수행한다. 또 연결 정리마다 유휴 소켓의 가독성을 개별 syscall로 검사한다. 연결·유휴 연결 한도가 각각 1,000인 이번 부하에서, 이 반복 작업이 클라이언트 이벤트 루프를 차지한다. 실제 개선 모드 cProfile에서도 풀 배정·정리 함수가 상위 CPU 경로였다. [공식 버전 소스](https://raw.githubusercontent.com/encode/httpcore/1.0.9/httpcore/_async/connection_pool.py), [Mac 진단 프로파일](profile-batched/mac-profile.txt), [격리 미세 벤치마크](pool-microbenchmark.json). 실제 유휴 소켓 1,000개를 유지한 풀 정리 10회는 cProfile 포함 1.423초 → 0.0128초였다. 이 격리 결과를 HTTP 전체 개선 배수로 해석하지 않는다.

별도 trace 실패 요청은 TCP 연결 생성 없이 기존 연결을 재사용했고, `send()` 진입 → 요청 헤더 전송 시작 사이에 **5,145.047ms**가 지났다. 그 뒤 `RemoteProtocolError`로 끝났으며 앱 접수도 없었다. 서버 기본 keep-alive timeout은 5초다. **Mac 전송 대기가 기존 연결의 5초 유휴 종료와 겹쳤다는 강한 정황**이며, 서버 해당 소켓의 종료 패킷을 캡처해 확정한 결과는 아니다. 이전 보고서의 첫 연결 오류 원인 미확정을 이번 정황으로 소급 확정하지 않는다. [실패 귀속 기록](profile/failure-attribution.json), [trace 원시](profile/client-trace.json).

## 변경과 검증

`tools/qas01/pool.py`에 시험 클라이언트 전용 HTTPX transport를 추가했다. 최대 연결 수와 최대 유휴 연결 수가 같을 때 발생할 수 없는 유휴 수 초과 검사를 생략한다. HTTP/1.1 유휴 소켓은 한 번의 `poll(0)`로 확인하고, 시간 만료·서버 종료를 계속 확인한다. 다른 연결 타입과 유휴 한도가 다른 경우는 기존 경로를 사용한다. 재시도 0, 5초 keep-alive expiry, FIFO 요청 배정과 첫 가용 연결 선택, 연결 상한을 유지한다. 라이브러리 전역 패치나 서버 패키지 변경은 없다.

이 구현은 HTTPX/HTTPcore의 private hook을 사용하므로 **HTTPX 0.28.1 / HTTPcore 1.0.9에서만 실행**하며 다른 버전은 오류로 중지한다. 운영 API에 적용한 패치가 아니다. 기본 `client.py`는 여전히 `--pool stock`; 개선 모드 `--pool retained`를 명시해 실행했다. 공개 custom transport 진입점과 transport 자체의 limits 설정은 [HTTPX 공식 문서](https://www.python-httpx.org/advanced/transports/)를 확인했다.

새 회귀 5개 통과: 250개 seeded 상태 조합에서 기존 풀과 연결 배정·제거 순서·보관 결과 대조, 실제 TCP 병렬 접속·재사용, 취소 후 복구, 실제 소켓 EOF·시간 만료·활성 응답 구분, 버전 변경 차단, 중첩 검사 제거를 검증했다. Ruff·ty 통과. 앱은 변경하지 않아 이전 102개 앱 회귀를 이번에 새로 실행한 것처럼 보고하지 않는다. [회귀 출력](pool-green.txt), [개선 전 실패](pool-red.txt), [lint](lint.txt), [typecheck](typecheck.txt).

프로파일러는 1,000건 미만인 진단에서도 종료 시 부분 기록을 보존하도록 수정했다. 첫 trace 진단은 이 보완 이전에 시작하여 ASGI 부분 기록을 복구할 수 없었다. 해당 실행의 HTTP·trace·감사는 보존했다.

## 실행별 결과

| 실행 | HTTP 202 / 오류 | HTTP p95 | 목적 |
| --- | ---: | ---: | --- |
| 이전 최종 원래 클라이언트 | 1,000 / 0 | 4,687.627ms | 비교 기준 |
| 이번 trace 진단 | 999 / 1 | 9,298.592ms | trace 비용 포함, 실패 보존 |
| 이번 원래 클라이언트 + ASGI 관측 | 1,000 / 0 | 6,048.432ms | 서버 내부와 비교 |
| 중첩 유휴 검사만 제거 | 997 / 3 | 6,757.930ms | **개선 불충분**, 실패 보존 |
| 소켓 검사 묶음 추가 + cProfile/ASGI | 1,000 / 0 | 3,030.709ms | 최종 구현 진단 |
| **최종 구현, 기존 보류 관측기만** | **1,000 / 0** | **2,937.892ms** | 최종 판정 |

중첩 검사만 제거한 실패 실행은 접수 997건·보류 997건, 미접수 3건의 기존 마감 정책에 따른 모의 지급 3건이었다. 정상 기한 내 접수 거래의 지급은 0건이며 정합성 위반도 0건이었다. 해당 3건도 `RemoteProtocolError`였지만 개별 소켓 trace가 없어 동일 원인으로 확정하지 않는다. [실패 실행의 중지 후 감사](profile-retained/audit-stopped.json).

진단 서버는 다음 실행 전에 중지했다. 중간 실행은 전체 택배 조회까지 기다리지 않았으며, 전 건 VALID 판정에는 최종만 사용한다. 중간 실패를 최종 성공에 합치거나 숨기지 않는다. 각 실행의 HTTP·ASGI·Mac 자원은 해당 폴더에 보존했다.

| 최종 지표 | 값 |
| --- | ---: |
| 요청 / 최대 미완료 요청 | 1,000 / 1,000 |
| 최대 연결 / 유휴 연결 한도 | 1,000 / 1,000 |
| HTTP p50 / p95 / p99 | 1,300.629 / 2,937.892 / 3,058.521ms |
| HTTP 최대 / burst 전체 | 3,132.165ms / 3.172초 |
| 처리량 / 요청 시작 분산 | 315.21 req/s / 128.929ms |
| 마감 내 접수 | 1,000 |
| 공통 마감 → 보류 완료 최대 | **45.228ms** |
| 200ms 이내 보류 / 지급 / 정합성 위반 | **1,000 / 0 / 0** |

[최종 HTTP 원시](final/mac-http-1000.json), [마감 후 감사](final/audit-after-deadline.json), [이전 최종 보고서](../qas01-tml-20261202/REPORT.md).

## 하드웨어와 남은 지연

최종 burst 관측 구간: CPU steal **0%**, 호스트 idle **97.46%**, I/O wait **0.024%**, API CPU 카운터 차 **0.50초**, 최대 API RSS **65.40MiB**, 최소 가용 메모리 **49,851.82MiB**. OOM·swap in/out·TCP listen overflow/drop 증가 **0**. 공유 호스트 전체 지표와 API 지표는 구분한다. 약 0.5초 간격의 구간 내 샘플 6개이며, CPU 0.50초를 전체 요청의 정확한 CPU 시간으로 해석하지 않는다. 서버 시각이 Mac보다 약 2.099초 앞서 최소 RTT probe로 관측 창만 정렬했으며 오차 범위는 약 ±99ms다. HTTP 지연은 Mac monotonic, 보류 지연은 서버 시각끼리 계산했다. [호스트 원시](final/host-monitor.jsonl), [집계 코드](analyze.py), [시계 정렬](runtime/clock-alignment.json).

CPU·메모리 부족으로 수 초가 걸린다는 증거는 없다. 개선 클라이언트의 별도 진단에서 ASGI p95는 **5.223ms**였다. 최종 Mac 프로세스 CPU는 user 2.63 + sys 0.61 = **3.24초**(초기화 포함)로 여전히 크며, 최종 2.94초는 1,000개 연결의 관리·SSH 경로·스케줄링·응답 처리 비용을 포함한다. 이번에 잔여 지연 전체를 SSH 또는 서버 네트워크 하나로 확정하지 않았다. 현재 풀도 모든 비용을 제거한 구현이 아니다. HTTP 202는 택배 조회 완료를 기다리지 않으며, 최종 응답의 접수 상태 1,000개는 모두 PENDING이었다. HTTP p95 2.94초와 택배 모의 조회 3초가 가까운 것을 택배 조회를 기다린 증거로 해석하지 않는다. [Mac 자원](final/mac-resource.txt).

새 stock 진단 대비 p95 감소는 51.4%, 이전 최종 대비는 37.3%다. 새 stock 진단에는 ASGI 계측이 있고, Mac 백그라운드·공유 호스트·스케줄링도 변하므로 단일 실행 비교를 고정된 인과 효과나 반복 부하 보증으로 확대하지 않는다.

## 조건과 재실행

API 1프로세스·택배 4워커·건당 3초·만료 폴링 50ms·SQLite WAL/NORMAL/timeout 5초·backlog 2048·nofile 8192·access log 없음·Mac HTTP/1.1 → SSH local forwarding·동시 1,000개 고유 거래·barrier·재시도 없음·공통 마감 약 60초 전 시작을 유지했다. 은행·택배는 모의 연동이다. 마감 직전 50ms 접수나 stale snapshot 경합을 강제한 통제 시험은 아니다.

`tml-server`의 `/home/tmluser2/escrow-qas01-http2-20261202`에 실행별 DB를 분리했다. 기존 Oracle 이미지에서 추출한 사용자 공간 Python 런타임을 그대로 사용한다. Docker 컨테이너 자체를 실행한 것은 아니다. [소스·프로세스 설정](runtime/server-runtime.json), [Python·패키지](runtime/python-packages.json), [Mac 버전과 소스 해시](runtime/mac-client.json).

```sh
# SSH 터널이 이미 있으면 중복 실행하지 않는다.
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18081:127.0.0.1:18081 tml-server
# 새 실행 DB와 새 fixture를 준비한 뒤:
backend/.venv/bin/python tools/qas01/client.py --pool retained \
  --fixture <새-fixture.json> --output <새-client.json>
```

## 전체 완료 감사

UTC `06:19:23.454916` 최종 감사에서 **접수·VALID·보류 각각 1,000건**, 지급 지시·모의 지급·정합성 위반 각각 **0건**이었다. SQLite backup API로 일관된 백업을 생성해 Mac으로 가져온 뒤 무결성을 확인했다. ID·응답/접수 시각·최초 보류 시각 보존·중복 없는 관측·전 건 VALID·지급 0·백업 거래/접수/지시/이체 건수 `1,000/1,000/0/0`을 포함한 **18개 대조 전부 통과**했다. 공통 마감 200ms 기준도 1,000건 모두 통과했고 여유는 154.772ms다.

[최종 감사](final/audit-final-completed.json), [18개 검증 결과](final/verification.json), [검증 코드](final/verify_evidence.py), [일관된 DB 백업](final/final-database.sqlite3.gz), [보류 관측](final/hold-completions-final.jsonl), [근거 해시](final/evidence-sha256.json).

최종 API는 loopback에서 계속 실행 중이다. 모든 중간 진단 서버는 중지했고, 다른 사용자의 프로세스·GPU·기존 Oracle 서버는 변경하지 않았다. 자동 재부팅 복구는 설정하지 않았다. 단일 burst 및 모의 연동의 결과이며 반복 부하·운영 금융/택배 서비스의 보증은 아니다.
