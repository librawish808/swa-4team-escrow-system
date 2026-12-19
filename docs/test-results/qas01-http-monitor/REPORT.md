# QAS-01 HTTP 지연 분석 및 동일 조건 재시험

2026-12-01, Mac → SSH → `oracle-instance-1`. **원래 클라이언트를 그대로 사용한 최종 1,000건의 HTTP p95는 14.566초 → 10.977초(24.6% 감소)**다. HTTP 202는 1,000건, 오류는 0건이다. 서버를 증설하지 않고 요청 스케줄링·JSON 응답·고객 헤더 미들웨어의 비용을 줄였다.

**200ms 보류 기준은 최종 실행에서 실패했다.** 공통 마감 → 보류 커밋 완료는 1,000건 모두 211.464ms로, 11.464ms 초과했다. HTTP 개선과 QAS 보류 합격은 별도 판정이다. 이 결과를 통과 실행으로 교체하거나 모든 시나리오의 합격으로 확대하지 않는다.

## 동일 조건 최종 결과

| 지표 | 이전 최종 실행 | 이번 최종 실행 |
| --- | ---: | ---: |
| HTTP 202 / 오류 | 1,000 / 0 | 1,000 / 0 |
| 클라이언트 최대 미완료 요청 | 1,000 | 1,000 |
| HTTP p50 | 10,910.507ms | 8,982.739ms |
| HTTP p95 | 14,565.676ms | 10,977.068ms |
| HTTP p99 | 14,600.105ms | 11,005.328ms |
| HTTP 최대 | 14,637.811ms | 11,022.844ms |
| 전체 burst | 14.660초 | 11.060초 |
| 공통 마감 → 보류 완료 최대 | 198.677ms | 211.464ms |
| 200ms 이내 보류 | 1,000 / 1,000 | 0 / 1,000 |
| 판매자 지급 지시 / 모의 지급 | 0 / 0 | 0 / 0 |

이전 근거는 [이전 재시험 보고서](../qas01-optimized/REPORT.md), 이번 원시는 [HTTP 결과](final/mac-http-1000.json), [마감 후 감사](final/audit-after-deadline.json)다. 이전 수치는 해당 시점의 실행 결과이며, 이번 하드웨어 관측치를 이전 실행에 소급하지 않는다.

최종 burst는 UTC `04:04:44.356281` 시작, 공통 마감 `04:05:37.206369`다. 준비 시 60초 여유를 주며 실제 동시 시작은 마감 약 52.85초 전이다. 1,000개 요청의 시작 시각 분산은 105.990ms다. 서버 내부 동시 실행 수와 클라이언트 미완료 요청 수는 다르다.

## 원인 1: Micro VM의 CPU 할당 제약

인스턴스 메타데이터에서 `VM.Standard.E2.1.Micro`, 메모리 1GB를 확인했다. 게스트 OS에는 vCPU 2개, RAM 952MiB가 보인다. Docker 별도 CPU·메모리 상한은 없다. Oracle 문서의 이 shape 기본 CPU 자원은 **1/8 OCPU**이므로, 게스트의 vCPU 2개를 전용 코어 2개 성능으로 해석할 수 없다. [Oracle Always Free 문서](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm), [현재 사양 원시 기록](hardware.txt).

| 부하 구간 호스트 지표 | 수정 전 소스 재현 | 최종 소스·원래 클라이언트 |
| --- | ---: | ---: |
| CPU steal, tick 가중 평균 | 48.01% | 31.33% |
| CPU steal, 최대 샘플 | 77.22% | 68.93% |
| I/O wait, tick 가중 평균 | 2.53% | 3.19% |
| 최소 가용 메모리 | 304.72MiB | 357.52MiB |
| API 최대 RSS | 105.13MiB | 90.00MiB |
| 관측 API CPU 시간 | 11.62초 | 5.38초 |
| 관측 sshd CPU 시간 | 4.38초 | 1.96초 |
| OOM / swap in·out 증가 | 0 / 0 | 0 / 0 |
| listen overflow·drop 증가 | 0 | 0 |

`steal`은 게스트가 실행할 CPU를 하이퍼바이저에서 받지 못한 시간이다. 이 환경에서 CPU 할당 제약은 실제 병목이다. 메모리 고갈이나 listen backlog 드롭은 관측되지 않았다. 다만 steal만으로 VM 기본 할당량과 다른 테넌트 경합의 기여를 분리할 수는 없다. CPU idle·steal·I/O wait는 호스트 전체 vCPU의 비율이며, Python 한 프로세스와 SSH의 지연을 단순 비례식으로 계산할 수 없다.

실행마다 steal이 달라 전체 개선율을 코드 변경만의 효과로 확정할 수 없다. 아래 단계별 측정과 CPU 작업량 감소가 코드 병목 제거의 근거다. 호스트 샘플은 약 0.5초 간격이며 Mac UTC burst 구간에 맞춰 근사 집계했다. 서로 다른 기계의 시각을 빼서 요청 지연을 계산하지 않았다. [수정 전 샘플](before/host-monitor-burst.jsonl), [최종 샘플](final/host-monitor-burst.jsonl), [집계 코드](analyze.py), [집계 결과](comparison.json).

## 원인 2: 서버의 쓰기 대기·스레드 전환·미들웨어 비용

동기 라우트가 다수 executor 스레드를 점유한 채 같은 SQLite 쓰기 잠금을 기다렸다. 추가로 고객 헤더용 `BaseHTTPMiddleware`가 모든 HTTP 요청에 태스크·스트림 처리를 발생시켰다. 응답의 원시 JSON 자료도 FastAPI 기본 인코더에서 다시 순회했다.

변경 사항:

- `backend/app/waybill_writer.py`: 대기 요청은 asyncio Future로 보관하고 준비된 최대 64개 콜백을 한 번의 executor 전환으로 실행한다. **DB 트랜잭션을 합치지 않는다.** 요청별 기존 커밋과 쓰기 잠금 진입 시 서버 시각 확정을 유지한다. 요청별 ContextVar와 오류를 보존하고, 종료 시 진행 중 쓰기를 기다린다.
- `backend/app/main.py`: 운송장 라우트를 비동기로 전환하고 위 큐를 사용한다. 서비스의 JSON 원시 자료를 worker에서 `JSONResponse`로 한 번 인코딩한다. HTTP 202·응답 내용·중복 및 오류 처리는 유지한다.
- `backend/app/customer/api.py`: 헤더 처리를 pure ASGI로 바꾸고 고객 경로에서만 응답 시작 헤더를 수정한다. 기존 보안·캐시 헤더, 여러 쿠키, 스트림 본문을 보존한다. [Starlette 공식 미들웨어 문서](https://github.com/kludex/starlette/blob/main/docs/middleware.md), [FastAPI 직접 응답 문서](https://fastapi.tiangolo.com/advanced/response-directly/).

단계별 진단은 같은 Mac barrier·동시 연결 1,000개와 서버 조건에 ASGI 구간 관측기를 추가한 실행이다. `asgi_total`은 애플리케이션 진입부터 응답 전송 완료까지이며 Mac의 HTTP 시간과 다르다.

| 진단 실행 | HTTP p95 | ASGI 총 p95 | 쓰기 잠금 대기 p95 | DB 서비스 p95 |
| --- | ---: | ---: | ---: | ---: |
| 수정 전 소스 | 15.942초 | 9.315초 | 596.214ms | 77.187ms |
| 비동기 단일 쓰기·직접 JSON 응답 | 14.801초 | 9.375초 | 0.086ms | 3.979ms |
| executor 전환 묶음 적용 | 12.964초 | 6.372초 | 0.010ms | 13.619ms |
| pure ASGI 헤더까지 적용 | 11.057초 | 3.910초 | 0.009ms | 8.250ms |

단순히 잠금 대기를 줄이는 것만으로 14초는 해소되지 않았다. 최종 진단에서는 ASGI 진입 → 서비스 쓰기 진입 p95도 9.003초에서 3.786초로 줄었다. 이 구간은 요청 처리·비동기 큐·executor 대기를 포함한다. 원시 필드 `route_started_ns`는 실제 라우트 첫 줄이 아닌 서비스의 `write_sequence()` 진입점에서 수집한다. 각 구간 p95는 서로 다른 요청에서 나올 수 있으므로 합산하지 않는다. `response_scheduling_and_encoding`에는 executor 묶음 완료 대기도 포함되며 순수 직렬화 시간으로 해석하지 않는다. 최종 공식 burst는 이 구간 관측기를 빼고 **이전과 같은 보류 관측기만** 사용했다.

## 원인 3: 맥북 HTTP 연결 풀의 정리 비용

원래 HTTPX 클라이언트는 동시 연결 한도와 유휴 연결 한도를 모두 1,000으로 설정한다. 현재 설치된 HTTPcore 1.0.9는 연결을 배정·반환할 때 연결 풀의 상태를 반복 순회한다. 유휴 연결 수가 커지면 `is_idle()` 중첩 순회 비용이 커져 Mac 이벤트 루프가 다른 응답을 읽는 것도 지연시켰다. [설치된 소스 발췌](client-pool-source.txt).

- 실제 POST 1,000건의 별도 trace에서 **응답 본문 수신 완료 → `AsyncClient.send()` 반환 p95 4.057초**, 최대 6.075초였다. 이 구간은 서버 처리 시간이 아니다. 클라이언트 CPU 시간은 7.518초였다. [trace 원시](trace/client-trace.json), [HTTPX trace 공식 문서](https://github.com/encode/httpx/blob/master/docs/advanced/extensions.md).
- 읽기 전용 GET 1,000건의 별도 cProfile에서 `_assign_requests_to_connections` 누적 7.827초, `is_idle` 약 4,240만 회 호출을 확인했다. 이 7.827초에는 프로파일러 비용이 있으므로 실제 POST 14초의 정확한 구성 시간으로 사용하지 않는다. [프로파일](client-cleanup-profile.txt).
- 동시 연결은 1,000개로 유지하고 **유휴 연결 보관만 0개**로 바꾼 진단에서는 HTTP p95 **7.936초**, Mac CPU **1.41초**였다. 최종 원래 설정의 Mac CPU는 **7.56초**다. [별도 진단](no-keepalive/client.json), [최종 Mac 자원](final/mac-resource.txt).

7.936초는 클라이언트 설정이 달라진 진단 결과이며, 동일 조건의 최종 결과는 **10.977초**다. 해당 진단은 ASGI 구간 관측기를 사용했고 전체 택배 조회 완료까지 기다리지 않았다. 기본 설정을 몰래 바꾸지 않도록 `client.py`에는 선택 인자 `--keepalive-connections`만 추가했으며 기본값은 이전과 같다.

## 재현 조건과 보존 범위

- 최종 부하는 [보존한 원래 클라이언트](client-original.py)를 **바이트 단위로 그대로** 실행했다. SHA256 `24ba4f22364662236cc901131b5ae0d4c5a1c03ad712c5489d13c884bfb76ddc`.
- 같은 Docker 이미지 `sha256:75167485feb88262a3fe2a0c2956e0b94ab629f2c8c971a7643223529a2a3821`, 라이브러리 업데이트·추가 없음. API 1 프로세스, backlog 2048, nofile 8192, 택배 4 workers·조회당 3초, 만료 폴링 50ms, SQLite WAL·NORMAL·timeout 5초 유지.
- Mac → 로컬 `127.0.0.1:18081` SSH 포워딩 → Oracle 로컬 `18081` → 컨테이너 `8000`. 공개 포트 노출 없음. 1,000개 서로 다른 거래, barrier 동시 시작, 재시도 없음. 은행·택배는 기존 모의 구현.
- 최종 서버 경로 `/home/ubuntu/escrow-qas01-http-final-20261201/{app,tools,data}`, 실행 컨테이너 `escrow-qas01-20261201`. 이전·중간 실행의 컨테이너는 중지하고 DB를 보존했다. 이번 최종 서버는 실행 상태로 둔다.
- [로컬 소스 해시](source-final.json), [서버 소스 해시](final/server-source-sha256.json), [실행 설정](final/runtime.txt), [패키지](final/package-versions.txt). 보류 정책·DB 접수 시각 기준·지급 제한은 변경하지 않았다.
- 첫 tunnel probe는 터널이 닫혀 health check가 실패하여 HTTP burst를 보내지 않았다. 복구 후 별도 DB에서 실행했다. `before/host-monitor.jsonl`은 이 준비 단계 자료이며 비교에는 `before/host-monitor-burst.jsonl`만 사용했다.
- `after/host-monitor-burst.jsonl`은 호스트 Python 3.8에 없는 `datetime.UTC` 때문에 비어 있다. 그 실행의 호스트 지표는 사용하지 않았다. `timezone.utc`로 수정 후 호스트 smoke를 확인하고 이후 실행을 관측했다.

## 검증과 한계

[102개 비 PostgreSQL 회귀 시험](tests-final.txt) 통과, [Ruff](lint-final.txt)와 [타입 검사](typecheck-final.txt) 통과. 새 회귀는 동시 쓰기 직렬화·다른 API 응답·HTTP 계약·오류 격리·취소와 종료·ContextVar·고객 헤더와 쿠키·스트림 보존을 검증한다. 기존 고객 API 파일은 변경 범위의 오류 검사와 타입 검사를 수행하고 무관한 전체 서식 변경은 하지 않았다. QAS-02/PostgreSQL 통합 시험 및 `test_api.ApiDatabaseTests`는 이번 환경에서 제외했다.

이전 순차 단건 CAS 통제 벤치마크의 공통 마감 200ms 실패는 이번에 수정하거나 재측정하지 않았다. 이번 실제 최종 burst도 211.464ms로 실패했다. 중간 동일 최종 소스 진단에서는 195.046ms, 175.432ms였지만 이를 최종 실패 대신 사용하지 않는다. Micro VM에서 엄격한 200ms 달성을 안정적으로 보장한다는 근거는 없다. 더 일정한 CPU 자원으로 옮긴 효과는 실제 이관·재측정 전에는 수치로 제시할 수 없다.

UTC `04:17:29.705954` [최종 감사](final/audit-final-completed.json)에서 기한 내 접수·조회 VALID·보류 결정은 각각 **1,000건**, 지급 지시·모의 지급·정합성 위반은 각각 **0건**이었다. 이후 SQLite backup API로 일관된 백업을 생성해 로컬로 가져왔다. [검증 스크립트](final/verify_evidence.py)의 **18개 근거 대조 전부 통과**: fixture·응답·DB의 거래 및 접수 ID/시각, 기한 내 접수, 최초 보류 시각 보존, 관측 기록 1,000개, 전 건 VALID, 지급 0, DB 무결성과 거래/접수/지시/이체 건수 `1,000/1,000/0/0` 일치를 확인했다. [검증 결과](final/verification.json), [DB 백업](final/final-database.sqlite3.gz), [보류 관측](final/hold-completions-final.jsonl), [근거 해시](final/evidence-sha256.json). 근거 대조 통과와 별개로 **공통 마감 200ms 성능 판정은 실패**다.
