import { CustomerApiError, getCustomerSession, notifyCustomerSessionChanged } from "./customer-api";

export type E2eProgress = {
  completed: number;
  total: number;
  phase: "init" | "running" | "finalizing";
};

export type E2eLatencyStats = {
  count: number;
  failed_count: number;
  avg_ms: number;
  p50_ms: number;
  p95_ms: number;
  max_ms: number;
};

export type AdminE2eResult = {
  qas: "QAS-01" | "QAS-02" | "QAS-03";
  passed: boolean;
  total_http_requests: number;
  total_elapsed_ms: number;
  throughput_rps: number;
  client_rtt: E2eLatencyStats;
  server_time: E2eLatencyStats;
  network_overhead_avg_ms: number;
  summary: Record<string, unknown>;
};

export type E2eRunOptions = {
  runs?: number;
  concurrency?: number;
  onProgress?: (p: E2eProgress) => void;
  signal?: AbortSignal;
};

type Qas1InitResponse = {
  session_id: string;
  runs: number;
  transaction_ids: string[];
};

type Qas1WaybillResponse = {
  transaction_id: string;
  accepted: boolean;
  server_ms: number;
};

type Qas2InitResponse = {
  session_id: string;
  runs: number;
  cases: { transaction_id: string; waybill_no: string }[];
};

type Qas2ActionResponse = {
  transaction_id: string;
  action: "waybill" | "cancel";
  won: boolean;
  code: string;
  status: string;
  server_ms: number;
};

type Qas3InitResponse = {
  session_id: string;
  runs: number;
  transaction_ids: string[];
};

type Qas3ConfirmResponse = {
  transaction_id: string;
  fault: string;
  status: string;
  server_ms: number;
};

const E2E_TIMEOUT_MS = 90_000;

function round(value: number, digits = 1): number {
  if (!Number.isFinite(value)) return 0;
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function percentile(sorted: number[], p: number): number {
  if (sorted.length === 0) return 0;
  if (sorted.length === 1) return sorted[0];
  const idx = (sorted.length - 1) * p;
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  if (lo === hi) return sorted[lo];
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
}

function computeStats(samples: number[], failedCount: number): E2eLatencyStats {
  if (samples.length === 0) {
    return {
      count: 0,
      failed_count: failedCount,
      avg_ms: 0,
      p50_ms: 0,
      p95_ms: 0,
      max_ms: 0,
    };
  }
  const sorted = [...samples].sort((a, b) => a - b);
  const sum = sorted.reduce((acc, value) => acc + value, 0);
  return {
    count: sorted.length,
    failed_count: failedCount,
    avg_ms: round(sum / sorted.length, 1),
    p50_ms: round(percentile(sorted, 0.5), 1),
    p95_ms: round(percentile(sorted, 0.95), 1),
    max_ms: round(sorted[sorted.length - 1], 1),
  };
}

function createAbortError(signal?: AbortSignal): unknown {
  return signal?.reason ?? new DOMException("Aborted", "AbortError");
}

function createRequestId(sessionId: string, index: number): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `e2e-${sessionId}-${index}-${Date.now()}`;
}

export async function postE2e<T>(
  path: string,
  body: unknown,
  csrf: string,
  signal?: AbortSignal,
): Promise<{ data: T; clientMs: number }> {
  if (signal?.aborted) {
    throw createAbortError(signal);
  }
  const requestSignal = signal
    ? AbortSignal.any([signal, AbortSignal.timeout(E2E_TIMEOUT_MS)])
    : AbortSignal.timeout(E2E_TIMEOUT_MS);

  const start = performance.now();
  let response: Response;
  try {
    response = await fetch(`/api/customer${path}`, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify(body),
      signal: requestSignal,
    });
  } catch (cause) {
    if (signal?.aborted) throw cause;
    if (cause instanceof DOMException && cause.name === "TimeoutError") {
      throw new CustomerApiError("요청 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.", 0);
    }
    throw new CustomerApiError(
      "서버에 연결하지 못했습니다. 연결 상태를 확인하고 다시 시도해 주세요.",
      0,
    );
  }

  const data = await response.json().catch(() => null);
  if (signal?.aborted) {
    throw createAbortError(signal);
  }
  const clientMs = performance.now() - start;

  if (response.status === 401) {
    notifyCustomerSessionChanged();
  }
  if (!response.ok) {
    throw new CustomerApiError(
      typeof data?.detail === "string"
        ? data.detail
        : "E2E 요청을 처리하지 못했습니다. 다시 시도해 주세요.",
      response.status,
    );
  }

  return { data: data as T, clientMs };
}

async function getAdminCsrfToken(signal?: AbortSignal): Promise<string> {
  const session = await getCustomerSession(signal);
  if (!session.user) {
    throw new CustomerApiError("관리자 로그인이 필요합니다.", 401);
  }
  if (!session.user.is_admin) {
    throw new CustomerApiError("관리자 권한이 필요합니다.", 403);
  }
  if (!session.csrf_token) {
    throw new CustomerApiError("CSRF 토큰을 확인하지 못했습니다.", 403);
  }
  return session.csrf_token;
}

function cleanupOrphanSession(path: string, csrf: string): void {
  if (typeof fetch !== "function") return;
  void fetch(`/api/customer${path}`, {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    keepalive: true,
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrf,
    },
    body: "{}",
  }).catch(() => {});
}

async function runWorkerPool<T>(
  items: readonly T[],
  concurrency: number,
  signal: AbortSignal | undefined,
  worker: (item: T, index: number, poolSignal: AbortSignal) => Promise<void>,
): Promise<void> {
  if (items.length === 0) return;
  const poolController = new AbortController();
  const poolSignal = signal
    ? AbortSignal.any([signal, poolController.signal])
    : poolController.signal;
  let nextIndex = 0;
  const workerCount = Math.max(1, Math.min(concurrency, items.length));
  const workers = Array.from({ length: workerCount }, async () => {
    while (true) {
      if (poolSignal.aborted) {
        if (signal?.aborted) throw createAbortError(signal);
        return;
      }
      const index = nextIndex++;
      if (index >= items.length) return;
      try {
        await worker(items[index], index, poolSignal);
      } catch (cause) {
        poolController.abort();
        throw cause;
      }
    }
  });
  await Promise.all(workers);
}

type LoadBatchTracker = {
  recordSuccess: (clientMs: number, serverMs: number | undefined) => void;
  recordFailure: () => void;
  emit: (phase: E2eProgress["phase"]) => void;
  finish: (
    qas: AdminE2eResult["qas"],
    summary: Record<string, unknown>,
    totalElapsedMs: number,
    loadElapsedMs: number,
  ) => AdminE2eResult;
};

function createLoadTracker(
  totalHttpRequests: number,
  onProgress: ((p: E2eProgress) => void) | undefined,
  signal: AbortSignal | undefined,
): LoadBatchTracker {
  const clientSamples: number[] = [];
  const serverSamples: number[] = [];
  let completed = 0;
  let failedCount = 0;

  const emit = (phase: E2eProgress["phase"]) => {
    if (signal?.aborted) return;
    onProgress?.({ completed, total: totalHttpRequests, phase });
  };

  return {
    recordSuccess(clientMs: number, serverMs: number | undefined) {
      clientSamples.push(clientMs);
      if (typeof serverMs === "number" && Number.isFinite(serverMs)) {
        serverSamples.push(serverMs);
      }
      completed += 1;
      emit("running");
    },
    recordFailure() {
      failedCount += 1;
      completed += 1;
      emit("running");
    },
    emit,
    finish(qas, summary, totalElapsedMs, loadElapsedMs) {
      const clientRtt = computeStats(clientSamples, failedCount);
      const serverTime = computeStats(serverSamples, failedCount);
      const networkOverheadAvgMs =
        clientRtt.count > 0 && serverTime.count > 0
          ? Math.max(0, round(clientRtt.avg_ms - serverTime.avg_ms, 1))
          : 0;
      const safeLoadSec = Math.max(0.001, loadElapsedMs / 1000);
      return {
        qas,
        passed: Boolean(summary.passed) && failedCount === 0,
        total_http_requests: totalHttpRequests,
        total_elapsed_ms: round(totalElapsedMs, 1),
        throughput_rps: round(totalHttpRequests / safeLoadSec, 1),
        client_rtt: clientRtt,
        server_time: serverTime,
        network_overhead_avg_ms: networkOverheadAvgMs,
        summary,
      };
    },
  };
}

async function executeTrackedPost<T extends { server_ms?: number }>(
  path: string,
  body: unknown,
  csrf: string,
  signal: AbortSignal | undefined,
  tracker: LoadBatchTracker,
): Promise<void> {
  try {
    const { data, clientMs } = await postE2e<T>(path, body, csrf, signal);
    tracker.recordSuccess(clientMs, data.server_ms);
  } catch (cause) {
    if (signal?.aborted) throw cause;
    if (cause instanceof CustomerApiError && (cause.status === 401 || cause.status === 403)) {
      throw cause;
    }
    tracker.recordFailure();
  }
}

export async function runE2eQas1(options: E2eRunOptions = {}): Promise<AdminE2eResult> {
  const runs = Math.max(1, Math.floor(options.runs ?? 30));
  const concurrency = Math.max(1, Math.floor(options.concurrency ?? 10));
  const { onProgress, signal } = options;

  const csrf = await getAdminCsrfToken(signal);
  const runStart = performance.now();

  if (!signal?.aborted) {
    onProgress?.({ completed: 0, total: runs, phase: "init" });
  }

  const { data: initData } = await postE2e<Qas1InitResponse>(
    "/admin/e2e/qas1/init",
    { runs },
    csrf,
    signal,
  );

  const sessionId = encodeURIComponent(initData.session_id);
  const finalizePath = `/admin/e2e/qas1/${sessionId}/finalize`;
  const totalRequests = initData.transaction_ids.length;
  const tracker = createLoadTracker(totalRequests, onProgress, signal);
  tracker.emit("running");

  let finalized = false;
  try {
    const loadStart = performance.now();
    await runWorkerPool(
      initData.transaction_ids,
      concurrency,
      signal,
      (transactionId, index, poolSignal) =>
        executeTrackedPost<Qas1WaybillResponse>(
          `/admin/e2e/qas1/${sessionId}/waybill`,
          {
            transaction_id: transactionId,
            request_id: createRequestId(initData.session_id, index),
          },
          csrf,
          poolSignal,
          tracker,
        ),
    );
    const loadElapsedMs = performance.now() - loadStart;

    tracker.emit("finalizing");
    finalized = true;
    const { data: summary } = await postE2e<Record<string, unknown>>(
      finalizePath,
      {},
      csrf,
      signal,
    );

    return tracker.finish("QAS-01", summary, performance.now() - runStart, loadElapsedMs);
  } catch (cause) {
    const isAuthFailure =
      cause instanceof CustomerApiError && (cause.status === 401 || cause.status === 403);
    if (!finalized && !isAuthFailure) {
      cleanupOrphanSession(finalizePath, csrf);
    }
    throw cause;
  }
}

export async function runE2eQas2(options: E2eRunOptions = {}): Promise<AdminE2eResult> {
  const runs = Math.max(1, Math.floor(options.runs ?? 20));
  const concurrency = Math.max(1, Math.floor(options.concurrency ?? 6));
  const { onProgress, signal } = options;

  const csrf = await getAdminCsrfToken(signal);
  const runStart = performance.now();

  if (!signal?.aborted) {
    onProgress?.({ completed: 0, total: runs * 2, phase: "init" });
  }

  const { data: initData } = await postE2e<Qas2InitResponse>(
    "/admin/e2e/qas2/init",
    { runs },
    csrf,
    signal,
  );

  const sessionId = encodeURIComponent(initData.session_id);
  const finalizePath = `/admin/e2e/qas2/${sessionId}/finalize`;
  const totalRequests = initData.cases.length * 2;
  const tracker = createLoadTracker(totalRequests, onProgress, signal);
  tracker.emit("running");

  let finalized = false;
  try {
    const loadStart = performance.now();
    await runWorkerPool(initData.cases, concurrency, signal, async (testCase, _index, poolSignal) => {
      await Promise.all([
        executeTrackedPost<Qas2ActionResponse>(
          `/admin/e2e/qas2/${sessionId}/waybill`,
          {
            transaction_id: testCase.transaction_id,
            waybill_no: testCase.waybill_no,
          },
          csrf,
          poolSignal,
          tracker,
        ),
        executeTrackedPost<Qas2ActionResponse>(
          `/admin/e2e/qas2/${sessionId}/cancel`,
          {
            transaction_id: testCase.transaction_id,
          },
          csrf,
          poolSignal,
          tracker,
        ),
      ]);
    });
    const loadElapsedMs = performance.now() - loadStart;

    tracker.emit("finalizing");
    finalized = true;
    const { data: summary } = await postE2e<Record<string, unknown>>(
      finalizePath,
      {},
      csrf,
      signal,
    );

    return tracker.finish("QAS-02", summary, performance.now() - runStart, loadElapsedMs);
  } catch (cause) {
    const isAuthFailure =
      cause instanceof CustomerApiError && (cause.status === 401 || cause.status === 403);
    if (!finalized && !isAuthFailure) {
      cleanupOrphanSession(finalizePath, csrf);
    }
    throw cause;
  }
}

export async function runE2eQas3(options: E2eRunOptions = {}): Promise<AdminE2eResult> {
  const runs = Math.max(1, Math.floor(options.runs ?? 20));
  const concurrency = Math.max(1, Math.floor(options.concurrency ?? 8));
  const { onProgress, signal } = options;

  const csrf = await getAdminCsrfToken(signal);
  const runStart = performance.now();

  if (!signal?.aborted) {
    onProgress?.({ completed: 0, total: runs, phase: "init" });
  }

  const { data: initData } = await postE2e<Qas3InitResponse>(
    "/admin/e2e/qas3/init",
    { runs },
    csrf,
    signal,
  );

  const sessionId = encodeURIComponent(initData.session_id);
  const finalizePath = `/admin/e2e/qas3/${sessionId}/finalize`;
  const totalRequests = initData.transaction_ids.length;
  const tracker = createLoadTracker(totalRequests, onProgress, signal);
  tracker.emit("running");

  let finalized = false;
  try {
    const loadStart = performance.now();
    await runWorkerPool(
      initData.transaction_ids,
      concurrency,
      signal,
      (transactionId, index, poolSignal) =>
        executeTrackedPost<Qas3ConfirmResponse>(
          `/admin/e2e/qas3/${sessionId}/confirm`,
          {
            transaction_id: transactionId,
            fault: index % 2 === 0 ? "RESPONSE_LOST" : "DOWN",
          },
          csrf,
          poolSignal,
          tracker,
        ),
    );
    const loadElapsedMs = performance.now() - loadStart;

    tracker.emit("finalizing");
    finalized = true;
    const { data: summary } = await postE2e<Record<string, unknown>>(
      finalizePath,
      {},
      csrf,
      signal,
    );

    return tracker.finish("QAS-03", summary, performance.now() - runStart, loadElapsedMs);
  } catch (cause) {
    const isAuthFailure =
      cause instanceof CustomerApiError && (cause.status === 401 || cause.status === 403);
    if (!finalized && !isAuthFailure) {
      cleanupOrphanSession(finalizePath, csrf);
    }
    throw cause;
  }
}
