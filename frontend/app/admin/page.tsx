"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Button, buttonVariants } from "@/components/ui/button";
import { Icon, ServiceShell } from "../_components/service-shell";
import { LoadingStatus, Notice, PageHeading, PendingLabel } from "../_components/customer-ui";
import {
  CustomerApiError,
  customerRequest,
  getAdminOverview,
  getCustomerSession,
  notifyCustomerSessionChanged,
  runAdminQas,
  subscribeCustomerSessionChanges,
  transactionLabels,
  type AdminOverview,
  type AdminQasResponse,
} from "../_lib/customer-api";
import {
  runE2eQas1,
  runE2eQas2,
  runE2eQas3,
  type AdminE2eResult,
  type E2eProgress,
} from "../_lib/admin-e2e";
import { signOutSupabase } from "../_lib/supabase-client";
import styles from "./admin.module.css";

type AuthState = "checking" | "unauthenticated" | "forbidden" | "authorized" | "error";

type QasKey = "qas1" | "qas2" | "qas3";

type QasCardState = {
  runningMode: string | null;
  response: AdminQasResponse | null;
  e2eProgress: E2eProgress | null;
  e2eResult: AdminE2eResult | null;
  error: string;
};

const INITIAL_QAS_STATE: Record<QasKey, QasCardState> = {
  qas1: { runningMode: null, response: null, e2eProgress: null, e2eResult: null, error: "" },
  qas2: { runningMode: null, response: null, e2eProgress: null, e2eResult: null, error: "" },
  qas3: { runningMode: null, response: null, e2eProgress: null, e2eResult: null, error: "" },
};

const E2E_RUNNERS: Record<
  QasKey,
  (options: { onProgress?: (p: E2eProgress) => void; signal?: AbortSignal }) => Promise<AdminE2eResult>
> = {
  qas1: runE2eQas1,
  qas2: runE2eQas2,
  qas3: runE2eQas3,
};

const BYTES_PER_GIB = 1024 ** 3;

function clampPct(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, value));
}

function getUsageTone(pct: number): "ok" | "warn" | "crit" {
  if (pct > 85) return "crit";
  if (pct >= 70) return "warn";
  return "ok";
}

function toneClass(tone: "ok" | "warn" | "crit"): string {
  if (tone === "crit") return styles.toneCrit;
  if (tone === "warn") return styles.toneWarn;
  return styles.toneOk;
}

function formatGiB(bytes: number): string {
  return (bytes / BYTES_PER_GIB).toFixed(1);
}

function formatKrw(amount: number): string {
  return `${Math.round(amount).toLocaleString("ko-KR")}원`;
}

function formatUptime(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const days = Math.floor(safe / 86400);
  const hours = Math.floor((safe % 86400) / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const parts: string[] = [];
  if (days > 0) parts.push(`${days}일`);
  if (hours > 0 || days > 0) parts.push(`${hours}시간`);
  parts.push(`${minutes}분`);
  return parts.join(" ");
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString("ko-KR", {
    timeZone: "Asia/Seoul",
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("ko-KR", {
    timeZone: "Asia/Seoul",
    month: "numeric",
    day: "numeric",
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatMs(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "-";
  return value >= 1000 ? `${(value / 1000).toFixed(2)}s` : `${value.toFixed(1)} ms`;
}

function readNum(obj: Record<string, unknown>, key: string): number | null {
  const val = obj[key];
  return typeof val === "number" && Number.isFinite(val) ? val : null;
}

function readBool(obj: Record<string, unknown>, key: string): boolean | null {
  const val = obj[key];
  return typeof val === "boolean" ? val : null;
}

function readStringList(obj: Record<string, unknown>, key: string): string[] {
  const val = obj[key];
  if (!Array.isArray(val)) return [];
  return val.filter((item): item is string => typeof item === "string");
}

function formatCount(value: number | null, suffix = "건"): string {
  return value === null ? "-" : `${value.toLocaleString("ko-KR")}${suffix}`;
}

function formatRatio(num: number | null, den: number | null, suffix = "건"): string {
  if (num === null) return "-";
  if (den === null) return `${num.toLocaleString("ko-KR")}${suffix}`;
  return `${num.toLocaleString("ko-KR")} / ${den.toLocaleString("ko-KR")}${suffix}`;
}

function httpStatusClass(status: number): string {
  if (status >= 500) return styles.httpErr;
  if (status >= 400) return styles.httpWarn;
  return styles.httpOk;
}

function ProgressBar({
  pct,
  label,
  tone,
}: {
  pct: number;
  label: string;
  tone?: "ok" | "warn" | "crit";
}) {
  const safePct = clampPct(pct);
  const resolvedTone = tone ?? getUsageTone(safePct);
  return (
    <div
      className={styles.progressTrack}
      role="progressbar"
      aria-label={label}
      aria-valuenow={Math.round(safePct)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div className={styles.progressFill} data-tone={resolvedTone} style={{ width: `${safePct}%` }} />
    </div>
  );
}

function formatE2ePhase(progress: E2eProgress): string {
  if (progress.phase === "init") return "E2E 테스트 세션 초기화 중…";
  if (progress.phase === "finalizing") return "불변식 검증 및 결과 집계 중…";
  return `실제 HTTPS 요청 전송 중… ${progress.completed.toLocaleString("ko-KR")} / ${progress.total.toLocaleString("ko-KR")}`;
}

function E2eProgressPanel({ progress }: { progress: E2eProgress }) {
  const pct =
    progress.phase === "finalizing"
      ? 100
      : progress.phase === "init" || progress.total <= 0
        ? 0
        : (progress.completed / progress.total) * 100;
  return (
    <div className={styles.e2eProgressPanel} role="status" aria-live="polite">
      <div className={styles.e2eProgressHeader}>
        <span className={styles.e2eProgressLabel}>{formatE2ePhase(progress)}</span>
        <span className={styles.e2eProgressCount}>
          {progress.completed.toLocaleString("ko-KR")} / {progress.total.toLocaleString("ko-KR")}
        </span>
      </div>
      <ProgressBar pct={pct} label="E2E 네트워크 테스트 진행률" tone="ok" />
    </div>
  );
}

function getE2eDomainMetrics(result: AdminE2eResult): { label: string; value: string }[] {
  const summary = result.summary;
  if (result.qas === "QAS-01") {
    const invariants = readBool(summary, "invariants_passed");
    return [
      {
        label: "hold_decisions",
        value: formatRatio(readNum(summary, "hold_decisions"), readNum(summary, "runs")),
      },
      {
        label: "payout_instructions / transfers",
        value: `${formatCount(readNum(summary, "payout_instructions"))} / ${formatCount(readNum(summary, "payout_transfers"))}`,
      },
      {
        label: "max_decision_ms",
        value: formatMs(readNum(summary, "max_decision_ms")),
      },
      {
        label: "invariants_passed",
        value: invariants === null ? "-" : invariants ? "통과" : "위반",
      },
    ];
  }
  if (result.qas === "QAS-02") {
    return [
      {
        label: "single_winner_count",
        value: formatRatio(readNum(summary, "single_winner_count"), readNum(summary, "runs")),
      },
      {
        label: "dual_execution_count",
        value: formatCount(readNum(summary, "dual_execution_count")),
      },
      {
        label: "waybill_wins / cancel_wins",
        value: `${formatCount(readNum(summary, "waybill_wins"))} / ${formatCount(readNum(summary, "cancel_wins"))}`,
      },
      {
        label: "전체 소요 시간",
        value: formatMs(result.total_elapsed_ms),
      },
    ];
  }
  return [
    {
      label: "completed_count",
      value: formatRatio(readNum(summary, "completed_count"), readNum(summary, "runs")),
    },
    {
      label: "duplicate_payouts",
      value: formatCount(readNum(summary, "duplicate_payouts")),
    },
    {
      label: "전체 소요 시간",
      value: formatMs(result.total_elapsed_ms),
    },
  ];
}

function E2eResultPanel({ result }: { result: AdminE2eResult }) {
  const domainMetrics = getE2eDomainMetrics(result);
  const violations = readStringList(result.summary, "invariant_violations");

  return (
    <div className={styles.e2ePanel}>
      <div className={styles.e2ePanelHeader}>
        <div className={styles.e2ePanelTitle}>
          <span className={styles.e2eTag}>실제 브라우저 E2E</span>
          <span className={styles.e2eThroughput}>
            {result.total_http_requests.toLocaleString("ko-KR")}건 · {result.throughput_rps.toFixed(1)} req/s
            {result.client_rtt.failed_count > 0
              ? ` · 실패 ${result.client_rtt.failed_count.toLocaleString("ko-KR")}건`
              : ""}
          </span>
        </div>
        <span className={styles.passBadge} data-passed={String(result.passed)}>
          {result.passed ? "E2E 통과" : "E2E 실패"}
        </span>
      </div>

      <div className={styles.e2eLatencyGrid}>
        <div className={styles.e2eLatencyCol}>
          <span className={styles.e2eLatencyLabel}>브라우저 체감 RTT</span>
          <strong className={styles.e2eLatencyPrimary}>{formatMs(result.client_rtt.avg_ms)}</strong>
          <ul className={styles.e2eLatencySub}>
            <li>평균 {formatMs(result.client_rtt.avg_ms)}</li>
            <li>p50 {formatMs(result.client_rtt.p50_ms)}</li>
            <li>p95 {formatMs(result.client_rtt.p95_ms)}</li>
            <li>최대 {formatMs(result.client_rtt.max_ms)}</li>
          </ul>
        </div>
        <div className={styles.e2eLatencyCol}>
          <span className={styles.e2eLatencyLabel}>서버 처리 시간</span>
          <strong className={styles.e2eLatencyPrimary}>{formatMs(result.server_time.avg_ms)}</strong>
          <ul className={styles.e2eLatencySub}>
            <li>평균 {formatMs(result.server_time.avg_ms)}</li>
            <li>p95 {formatMs(result.server_time.p95_ms)}</li>
            <li>응답 {result.server_time.count.toLocaleString("ko-KR")}건</li>
          </ul>
        </div>
        <div className={styles.e2eLatencyCol}>
          <span className={styles.e2eLatencyLabel}>네트워크 · 프록시 구간</span>
          <strong className={styles.e2eOverheadValue}>
            평균 +{result.network_overhead_avg_ms.toFixed(1)} ms
          </strong>
          <ul className={styles.e2eLatencySub}>
            <li>TLS · 터널 · 프록시</li>
            <li>전체 {formatMs(result.total_elapsed_ms)}</li>
          </ul>
        </div>
      </div>

      <div className={styles.qasMetrics}>
        {domainMetrics.map((metric) => (
          <div key={metric.label} className={styles.qasMetric}>
            <span>{metric.label}</span>
            <strong>{metric.value}</strong>
          </div>
        ))}
      </div>

      {violations.length > 0 && (
        <ul className={styles.e2eViolations} aria-label="E2E 불변식 위반 내역">
          {violations.map((item, idx) => (
            <li key={`${idx}-${item}`}>{item}</li>
          ))}
        </ul>
      )}

      <details className={styles.rawJson}>
        <summary>E2E 원본 JSON 결과 보기</summary>
        <pre>{JSON.stringify(result, null, 2)}</pre>
      </details>
    </div>
  );
}

export default function AdminDashboardPage() {
  const router = useRouter();
  const [authState, setAuthState] = useState<AuthState>("checking");
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [overviewError, setOverviewError] = useState("");
  const [loadingOverview, setLoadingOverview] = useState(true);
  const [manualRefreshing, setManualRefreshing] = useState(false);
  const [live, setLive] = useState(true);
  const [sessionEpoch, setSessionEpoch] = useState(0);
  const [qasState, setQasState] = useState<Record<QasKey, QasCardState>>(INITIAL_QAS_STATE);
  const [switchingAccount, setSwitchingAccount] = useState(false);
  const manualControllerRef = useRef<AbortController | null>(null);
  const qasControllersRef = useRef<Set<AbortController>>(new Set());

  useEffect(() => {
    const controllers = qasControllersRef.current;
    return () => {
      for (const controller of controllers) {
        controller.abort();
      }
      controllers.clear();
    };
  }, []);

  useEffect(() => {
    return subscribeCustomerSessionChanges(() => {
      setSessionEpoch((value) => value + 1);
    });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    async function verifySession() {
      try {
        const session = await getCustomerSession(controller.signal);
        if (!active || controller.signal.aborted) return;
        if (!session.user) {
          setAuthState("unauthenticated");
          router.replace("/account?next=/admin");
          return;
        }
        if (!session.user.is_admin) {
          setAuthState("forbidden");
          setLoadingOverview(false);
          return;
        }
        setAuthState("authorized");
      } catch {
        if (!active || controller.signal.aborted) return;
        setAuthState("error");
        setOverviewError("세션 정보를 확인하지 못했습니다. 다시 시도해 주세요.");
        setLoadingOverview(false);
      }
    }

    void verifySession();
    return () => {
      active = false;
      controller.abort();
    };
  }, [router, sessionEpoch]);

  const fetchOverview = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const data = await getAdminOverview(signal);
        if (signal?.aborted) return;
        setOverview(data);
        setOverviewError("");
      } catch (cause) {
        if (signal?.aborted) return;
        if (cause instanceof CustomerApiError) {
          if (cause.status === 401) {
            setAuthState("unauthenticated");
            router.replace("/account?next=/admin");
            return;
          }
          if (cause.status === 403) {
            setAuthState("forbidden");
            return;
          }
          setOverviewError(cause.message);
        } else {
          setOverviewError("모니터링 데이터를 불러오지 못했습니다.");
        }
      } finally {
        if (!signal?.aborted) {
          setLoadingOverview(false);
        }
      }
    },
    [router],
  );

  useEffect(() => {
    if (authState !== "authorized") return;

    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let active = true;

    async function poll() {
      await fetchOverview(controller.signal);
      if (active && live && !controller.signal.aborted) {
        timer = setTimeout(() => {
          void poll();
        }, 3000);
      }
    }

    void poll();

    return () => {
      active = false;
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [authState, live, fetchOverview]);

  useEffect(() => {
    return () => {
      manualControllerRef.current?.abort();
    };
  }, []);

  async function handleManualRefresh() {
    manualControllerRef.current?.abort();
    const controller = new AbortController();
    manualControllerRef.current = controller;
    setManualRefreshing(true);
    try {
      await fetchOverview(controller.signal);
    } finally {
      if (!controller.signal.aborted) {
        setManualRefreshing(false);
      }
    }
  }

  async function executeQas(
    key: QasKey,
    qas: 1 | 2 | 3,
    modeKey: string,
    body: Record<string, unknown>,
  ) {
    const controller = new AbortController();
    qasControllersRef.current.add(controller);
    setQasState((prev) => ({
      ...prev,
      [key]: { ...prev[key], runningMode: modeKey, error: "" },
    }));
    try {
      const response = await runAdminQas(qas, body, controller.signal);
      if (controller.signal.aborted) return;
      setQasState((prev) => ({
        ...prev,
        [key]: { ...prev[key], runningMode: null, response, error: "" },
      }));
      void fetchOverview(controller.signal);
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (cause instanceof CustomerApiError) {
        if (cause.status === 401) {
          setAuthState("unauthenticated");
          router.replace("/account?next=/admin");
          return;
        }
        if (cause.status === 403) {
          setAuthState("forbidden");
          return;
        }
      }
      const message =
        cause instanceof Error ? cause.message : "테스트 실행 중 오류가 발생했습니다.";
      setQasState((prev) => ({
        ...prev,
        [key]: { ...prev[key], runningMode: null, error: message },
      }));
    } finally {
      qasControllersRef.current.delete(controller);
    }
  }

  async function executeQasE2e(key: QasKey) {
    const controller = new AbortController();
    qasControllersRef.current.add(controller);
    setQasState((prev) => ({
      ...prev,
      [key]: { ...prev[key], runningMode: "e2e", e2eProgress: null, error: "" },
    }));
    try {
      const e2eResult = await E2E_RUNNERS[key]({
        signal: controller.signal,
        onProgress: (progress) => {
          if (controller.signal.aborted) return;
          setQasState((prev) => ({
            ...prev,
            [key]: { ...prev[key], e2eProgress: progress },
          }));
        },
      });
      if (controller.signal.aborted) return;
      setQasState((prev) => ({
        ...prev,
        [key]: { ...prev[key], runningMode: null, e2eProgress: null, e2eResult, error: "" },
      }));
      void fetchOverview(controller.signal);
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (cause instanceof CustomerApiError) {
        if (cause.status === 401) {
          setAuthState("unauthenticated");
          router.replace("/account?next=/admin");
          return;
        }
        if (cause.status === 403) {
          setAuthState("forbidden");
          return;
        }
      }
      const message =
        cause instanceof Error ? cause.message : "E2E 네트워크 테스트 실행 중 오류가 발생했습니다.";
      setQasState((prev) => ({
        ...prev,
        [key]: { ...prev[key], runningMode: null, e2eProgress: null, error: message },
      }));
    } finally {
      qasControllersRef.current.delete(controller);
    }
  }

  async function switchAccount() {
    if (switchingAccount) return;
    setSwitchingAccount(true);
    try {
      await signOutSupabase();
      await customerRequest("/auth/logout", { method: "POST", body: "{}" }).catch(() => {});
      notifyCustomerSessionChanged();
      router.replace("/account?next=/admin");
    } finally {
      setSwitchingAccount(false);
    }
  }

  if (authState === "checking" || authState === "unauthenticated") {
    return (
      <ServiceShell active="admin">
        <main className={styles.main} id="main-content">
          <PageHeading
            title="관리자 대시보드"
            description="서버 리소스, 서비스 지표 및 품질 속성 시나리오(QAS)를 실시간으로 모니터링합니다."
          />
          <LoadingStatus>
            {authState === "unauthenticated"
              ? "로그인 페이지로 이동하고 있습니다…"
              : "관리자 권한을 확인하고 있습니다…"}
          </LoadingStatus>
        </main>
      </ServiceShell>
    );
  }

  if (authState === "error") {
    return (
      <ServiceShell active="admin">
        <main className={styles.main} id="main-content">
          <PageHeading
            title="관리자 대시보드"
            description="서버 리소스, 서비스 지표 및 품질 속성 시나리오(QAS)를 실시간으로 모니터링합니다."
          />
          <Notice tone="error">
            <p>{overviewError || "세션 정보를 확인하지 못했습니다. 다시 시도해 주세요."}</p>
            <div className={styles.guardActions}>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setAuthState("checking");
                  setOverviewError("");
                  setSessionEpoch((value) => value + 1);
                }}
              >
                다시 시도
              </Button>
              <Link href="/account?next=/admin" className={buttonVariants({ variant: "ghost", size: "sm" })}>
                로그인 화면으로 이동
              </Link>
            </div>
          </Notice>
        </main>
      </ServiceShell>
    );
  }

  if (authState === "forbidden") {
    return (
      <ServiceShell active="admin">
        <main className={styles.main} id="main-content">
          <PageHeading
            title="접근 권한 없음"
            description="관리자 전용 모니터링 및 검증 대시보드입니다."
          />
          <Notice tone="error">
            <p>관리자 계정이 아닙니다. 일반 사용자는 내 거래 페이지로 이동해 주세요.</p>
            <div className={styles.guardActions}>
              <Link href="/transactions" className={buttonVariants({ variant: "outline", size: "sm" })}>
                내 거래로 이동
              </Link>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={switchingAccount}
                onClick={() => void switchAccount()}
              >
                {switchingAccount ? "로그아웃 중…" : "다른 계정으로 로그인"}
              </Button>
            </div>
          </Notice>
        </main>
      </ServiceShell>
    );
  }

  const orderedStatuses = overview
    ? Array.from(
        new Set([...Object.keys(transactionLabels), ...Object.keys(overview.business.status_counts)]),
      )
    : [];

  const qas1Result = qasState.qas1.response?.result ?? null;
  const qas2Result = qasState.qas2.response?.result ?? null;
  const qas3Result = qasState.qas3.response?.result ?? null;

  const qas1MaxDecisionMs = qas1Result
    ? (readNum(qas1Result, "max_decision_ms") ?? readNum(qas1Result, "max_case_ms"))
    : null;
  const qas1Invariants = qas1Result ? readBool(qas1Result, "invariants_passed") : null;

  return (
    <ServiceShell active="admin">
      <main className={styles.main} id="main-content">
        <PageHeading
          title="관리자 대시보드"
          description="서버 사양, 실시간 서비스 KPI · 지연 지표, QAS-01/02/03 통합 검증 러너"
        >
          <div className={styles.controls}>
            <span className={styles.liveBadge} data-live={live}>
              <span className={styles.liveDot} aria-hidden="true" />
              <span>{live ? "실시간 3초" : "일시정지"}</span>
              {overview && (
                <span>· {formatTime(overview.collected_at)}</span>
              )}
            </span>
            <Button
              type="button"
              variant={live ? "secondary" : "default"}
              size="sm"
              onClick={() => setLive((prev) => !prev)}
            >
              {live ? "실시간 모니터 일시정지" : "실시간 모니터 재개"}
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={manualRefreshing}
              aria-busy={manualRefreshing}
              onClick={() => void handleManualRefresh()}
            >
              <Icon name="refresh" size={16} />
              <PendingLabel pending={manualRefreshing} idle="새로고침">
                갱신 중
              </PendingLabel>
            </Button>
          </div>
        </PageHeading>

        {overviewError && (
          <Notice tone="error">
            <p>{overviewError}</p>
          </Notice>
        )}

        {loadingOverview && !overview ? (
          <LoadingStatus>실시간 서버 및 서비스 지표를 불러오고 있습니다…</LoadingStatus>
        ) : overview ? (
          <>
            {/* 1. 서버 사양 & 리소스 모니터 */}
            <section className={styles.section} aria-labelledby="admin-system-heading">
              <div className={styles.sectionHeader}>
                <h2 id="admin-system-heading">1. 서버 사양 &amp; 리소스 모니터</h2>
                <span className={styles.sectionMeta}>
                  마지막 수집: {formatDateTime(overview.collected_at)} (한국 시각)
                </span>
              </div>

              <dl className={styles.hostStrip}>
                <div className={styles.hostItem}>
                  <dt>호스트명</dt>
                  <dd>{overview.system.host.hostname}</dd>
                </div>
                <div className={styles.hostItem}>
                  <dt>OS / 커널</dt>
                  <dd>{overview.system.host.os}</dd>
                </div>
                <div className={styles.hostItem}>
                  <dt>아키텍처 / Python</dt>
                  <dd>
                    {overview.system.host.arch} · {overview.system.host.python_version}
                  </dd>
                </div>
                <div className={styles.hostItem}>
                  <dt>가동 시간</dt>
                  <dd>{formatUptime(overview.system.host.uptime_seconds)}</dd>
                </div>
                <div className={styles.hostItem}>
                  <dt>평균 부하 (1m / 5m / 15m)</dt>
                  <dd>
                    {overview.system.host.load_average.length > 0
                      ? overview.system.host.load_average.map((v) => v.toFixed(2)).join(" / ")
                      : "-"}
                  </dd>
                </div>
                <div className={styles.hostItem}>
                  <dt>데이터베이스 엔진</dt>
                  <dd>{overview.system.database_engine}</dd>
                </div>
              </dl>

              <div className={styles.telemetryGrid}>
                {/* CPU */}
                <article className={styles.card}>
                  <div className={styles.cardTop}>
                    <span className={styles.cardTitle}>CPU</span>
                    <span className={`${styles.cardPercent} ${toneClass(getUsageTone(overview.system.cpu.usage_pct))}`}>
                      {overview.system.cpu.usage_pct.toFixed(1)}%
                    </span>
                  </div>
                  <ProgressBar pct={overview.system.cpu.usage_pct} label="CPU 사용률" />
                  <p className={styles.cardPrimary}>{overview.system.cpu.model}</p>
                  <p className={styles.cardSecondary}>
                    물리 {overview.system.cpu.physical_cores}코어 / 논리 {overview.system.cpu.logical_cores}스레드
                  </p>
                </article>

                {/* RAM */}
                <article className={styles.card}>
                  <div className={styles.cardTop}>
                    <span className={styles.cardTitle}>RAM</span>
                    <span className={`${styles.cardPercent} ${toneClass(getUsageTone(overview.system.memory.usage_pct))}`}>
                      {overview.system.memory.usage_pct.toFixed(1)}%
                    </span>
                  </div>
                  <ProgressBar pct={overview.system.memory.usage_pct} label="메모리 사용률" />
                  <p className={styles.cardPrimary}>
                    {formatGiB(overview.system.memory.used_bytes)} / {formatGiB(overview.system.memory.total_bytes)} GiB
                  </p>
                  <p className={styles.cardSecondary}>
                    사용 가능 {formatGiB(overview.system.memory.available_bytes)} GiB
                  </p>
                </article>

                {/* GPU */}
                <article className={styles.card}>
                  <div className={styles.cardTop}>
                    <span className={styles.cardTitle}>GPU</span>
                    {overview.system.gpu.available && overview.system.gpu.gpus.length > 0 && (
                      <span
                        className={`${styles.cardPercent} ${toneClass(
                          getUsageTone(overview.system.gpu.gpus[0].utilization_pct),
                        )}`}
                      >
                        {overview.system.gpu.gpus[0].utilization_pct.toFixed(0)}%
                      </span>
                    )}
                  </div>
                  {overview.system.gpu.available && overview.system.gpu.gpus.length > 0 ? (
                    <div className={styles.gpuStack}>
                      {overview.system.gpu.gpus.map((gpu) => (
                        <div key={gpu.index} className={styles.gpuBlock}>
                          <p className={styles.cardPrimary}>
                            #{gpu.index} {gpu.name}
                          </p>
                          <ProgressBar pct={gpu.utilization_pct} label={`GPU ${gpu.index} 연산 사용률`} />
                          <p className={styles.cardSecondary}>
                            VRAM {gpu.memory_used_mib.toLocaleString("ko-KR")} /{" "}
                            {gpu.memory_total_mib.toLocaleString("ko-KR")} MiB ({gpu.memory_usage_pct.toFixed(1)}%)
                          </p>
                          <ProgressBar pct={gpu.memory_usage_pct} label={`GPU ${gpu.index} VRAM 사용률`} />
                          <p className={styles.cardSecondary}>
                            연산 {gpu.utilization_pct.toFixed(0)}% · 온도{" "}
                            {gpu.temperature_c !== null ? `${gpu.temperature_c}°C` : "미지원"}
                          </p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className={styles.gpuEmpty}>GPU 미감지 (CPU 전용 환경)</div>
                  )}
                </article>

                {/* Disk */}
                <article className={styles.card}>
                  <div className={styles.cardTop}>
                    <span className={styles.cardTitle}>Disk</span>
                    <span className={`${styles.cardPercent} ${toneClass(getUsageTone(overview.system.disk.usage_pct))}`}>
                      {overview.system.disk.usage_pct.toFixed(1)}%
                    </span>
                  </div>
                  <ProgressBar pct={overview.system.disk.usage_pct} label="디스크 사용률" />
                  <p className={styles.cardPrimary}>
                    {formatGiB(overview.system.disk.used_bytes)} / {formatGiB(overview.system.disk.total_bytes)} GiB
                  </p>
                  <p className={styles.cardSecondary}>
                    여유 공간 {formatGiB(overview.system.disk.free_bytes)} GiB
                  </p>
                </article>
              </div>
            </section>

            {/* 2. 서비스 현황 & 성능 지표 */}
            <section className={styles.section} aria-labelledby="admin-service-heading">
              <div className={styles.sectionHeader}>
                <h2 id="admin-service-heading">2. 서비스 현황 &amp; 성능 지표</h2>
                <span className={styles.sectionMeta}>
                  API 요청 {overview.performance.api.count.toLocaleString("ko-KR")}건 · 오류율{" "}
                  {overview.performance.api.error_rate_pct.toFixed(2)}%
                </span>
              </div>

              <div className={styles.kpiGrid}>
                <article className={styles.card}>
                  <span className={styles.cardTitle}>총 가입 사용자</span>
                  <strong className={styles.kpiValue}>
                    {overview.business.total_users.toLocaleString("ko-KR")}명
                  </strong>
                  <span className={styles.cardSecondary}>고객 계정 누적 가입 수</span>
                </article>
                <article className={styles.card}>
                  <span className={styles.cardTitle}>활성 세션</span>
                  <strong className={styles.kpiValue}>
                    {overview.business.active_sessions.toLocaleString("ko-KR")}개
                  </strong>
                  <span className={styles.cardSecondary}>현재 유효한 로그인 세션</span>
                </article>
                <article className={styles.card}>
                  <span className={styles.cardTitle}>누적 거래 건수</span>
                  <strong className={styles.kpiValue}>
                    {overview.business.total_transactions.toLocaleString("ko-KR")}건
                  </strong>
                  <span className={styles.cardSecondary}>
                    완료 {overview.business.completed_transactions.toLocaleString("ko-KR")} · 진행중{" "}
                    {overview.business.active_transactions.toLocaleString("ko-KR")} · 취소{" "}
                    {overview.business.cancelled_transactions.toLocaleString("ko-KR")}
                  </span>
                </article>
                <article className={styles.card}>
                  <span className={styles.cardTitle}>총 거래 금액 (KRW)</span>
                  <strong className={styles.kpiValue}>
                    {formatKrw(overview.business.total_volume_krw)}
                  </strong>
                  <span className={styles.cardSecondary}>
                    완료 거래 {formatKrw(overview.business.completed_volume_krw)}
                  </span>
                </article>
              </div>

              <div className={styles.statusPills} aria-label="거래 상태별 건수">
                {orderedStatuses.map((status) => (
                  <span key={status} className={styles.statusPill}>
                    <span>{transactionLabels[status] ?? status}</span>
                    <strong>{(overview.business.status_counts[status] ?? 0).toLocaleString("ko-KR")}건</strong>
                  </span>
                ))}
              </div>

              <div className={styles.perfCard}>
                <div className={styles.perfGroup}>
                  <div className={styles.perfGroupHeader}>
                    <h3>최근 API 응답 지연 &amp; 오류율</h3>
                    <span className={styles.sectionMeta}>
                      총 {overview.performance.api.count.toLocaleString("ko-KR")}건 · 오류{" "}
                      {overview.performance.api.error_count.toLocaleString("ko-KR")}건 (
                      {overview.performance.api.error_rate_pct.toFixed(2)}%)
                    </span>
                  </div>
                  <div className={styles.perfStats}>
                    <div className={styles.perfStat}>
                      <span>평균</span>
                      <strong>{formatMs(overview.performance.api.avg_ms)}</strong>
                    </div>
                    <div className={styles.perfStat}>
                      <span>p50</span>
                      <strong>{formatMs(overview.performance.api.p50_ms)}</strong>
                    </div>
                    <div className={styles.perfStat}>
                      <span>p95</span>
                      <strong>{formatMs(overview.performance.api.p95_ms)}</strong>
                    </div>
                    <div className={styles.perfStat}>
                      <span>최대 (max)</span>
                      <strong>{formatMs(overview.performance.api.max_ms)}</strong>
                    </div>
                  </div>
                </div>

                <div className={styles.perfGroup}>
                  <div className={styles.perfGroupHeader}>
                    <h3>최근 거래 처리 지연</h3>
                    <span className={styles.sectionMeta}>
                      처리 {overview.performance.transactions.count.toLocaleString("ko-KR")}건 · 오류{" "}
                      {overview.performance.transactions.error_count.toLocaleString("ko-KR")}건
                    </span>
                  </div>
                  <div className={styles.perfStats}>
                    <div className={styles.perfStat}>
                      <span>평균</span>
                      <strong>{formatMs(overview.performance.transactions.avg_ms)}</strong>
                    </div>
                    <div className={styles.perfStat}>
                      <span>p50</span>
                      <strong>{formatMs(overview.performance.transactions.p50_ms)}</strong>
                    </div>
                    <div className={styles.perfStat}>
                      <span>p95</span>
                      <strong>{formatMs(overview.performance.transactions.p95_ms)}</strong>
                    </div>
                    <div className={styles.perfStat}>
                      <span>최대 (max)</span>
                      <strong>{formatMs(overview.performance.transactions.max_ms)}</strong>
                    </div>
                  </div>
                </div>
              </div>

              <div className={styles.tablesGrid}>
                <section className={styles.panelCard} aria-labelledby="recent-tx-heading">
                  <h3 id="recent-tx-heading">최근 거래 내역</h3>
                  {overview.business.recent_transactions.length === 0 ? (
                    <p className={styles.emptyText}>아직 등록된 거래가 없습니다.</p>
                  ) : (
                    <div className={styles.tableWrap}>
                      <table className={styles.table}>
                        <thead>
                          <tr>
                            <th>거래 ID</th>
                            <th>상품명</th>
                            <th>금액</th>
                            <th>상태</th>
                            <th>최근 업데이트</th>
                          </tr>
                        </thead>
                        <tbody>
                          {overview.business.recent_transactions.map((tx) => (
                            <tr key={tx.id}>
                              <td className={styles.mono}>{tx.id}</td>
                              <td>{tx.title}</td>
                              <td>{formatKrw(tx.amount)}</td>
                              <td>{transactionLabels[tx.status] ?? tx.status}</td>
                              <td>{formatDateTime(tx.updated_at)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>

                <section className={styles.panelCard} aria-labelledby="recent-samples-heading">
                  <h3 id="recent-samples-heading">최근 API 지연 샘플</h3>
                  {overview.performance.recent_samples.length === 0 ? (
                    <p className={styles.emptyText}>수집된 API 지연 샘플이 없습니다.</p>
                  ) : (
                    <ul className={styles.sampleList}>
                      {overview.performance.recent_samples.map((sample, index) => (
                        <li key={`${sample.timestamp}-${sample.path}-${index}`} className={styles.sampleRow}>
                          <span className={styles.methodBadge}>{sample.method}</span>
                          <span className={styles.samplePath} title={sample.path}>
                            {sample.path}
                          </span>
                          <span className={`${styles.httpStatus} ${httpStatusClass(sample.status)}`}>
                            {sample.status}
                          </span>
                          <span>{sample.duration_ms.toFixed(1)} ms</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              </div>
            </section>
          </>
        ) : null}

        {/* 3. QAS-01 / QAS-02 / QAS-03 통합 테스트 러너 */}
        <section className={styles.section} aria-labelledby="admin-qas-heading">
          <div className={styles.sectionHeader}>
            <h2 id="admin-qas-heading">3. QAS-01 / QAS-02 / QAS-03 통합 테스트 러너</h2>
            <span className={styles.sectionMeta}>
              품질 속성 시나리오 라이브 검증 (최대 90초 타임아웃)
            </span>
          </div>

          <div className={styles.qasGrid}>
            {/* QAS-01 */}
            <article className={styles.qasCard}>
              <div className={styles.qasHeader}>
                <div>
                  <span className={styles.qasTag}>QAS-01</span>
                  <h3>반품 마감 신뢰성</h3>
                </div>
                {qasState.qas1.response && (
                  <span
                    className={styles.passBadge}
                    data-passed={String(qasState.qas1.response.passed)}
                  >
                    {qasState.qas1.response.passed ? "통과" : "실패"}
                  </span>
                )}
              </div>
              <p className={styles.qasDesc}>
                반품 마감 시각 직전 등록된 운송장이 스냅샷 지연 중에도 지급 보류(HOLD)로 판정되고 불변식을 만족하는지 검증합니다.
              </p>
              <div className={styles.qasActions}>
                <Button
                  type="button"
                  variant="default"
                  size="sm"
                  disabled={qasState.qas1.runningMode !== null}
                  aria-busy={qasState.qas1.runningMode === "e2e"}
                  onClick={() => void executeQasE2e("qas1")}
                >
                  <PendingLabel pending={qasState.qas1.runningMode === "e2e"} idle="E2E 네트워크 테스트 · 30건">
                    실행 중…
                  </PendingLabel>
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={qasState.qas1.runningMode !== null}
                  aria-busy={qasState.qas1.runningMode === "standard"}
                  onClick={() => void executeQas("qas1", 1, "standard", { mode: "standard" })}
                >
                  <PendingLabel pending={qasState.qas1.runningMode === "standard"} idle="100건 서버 검증">
                    실행 중…
                  </PendingLabel>
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={qasState.qas1.runningMode !== null}
                  aria-busy={qasState.qas1.runningMode === "stress"}
                  onClick={() => void executeQas("qas1", 1, "stress", { mode: "stress" })}
                >
                  <PendingLabel pending={qasState.qas1.runningMode === "stress"} idle="1,000건 스트레스">
                    실행 중…
                  </PendingLabel>
                </Button>
              </div>

              {qasState.qas1.error && (
                <Notice tone="error">
                  <p>{qasState.qas1.error}</p>
                </Notice>
              )}

              {qasState.qas1.runningMode === "e2e" && qasState.qas1.e2eProgress && (
                <E2eProgressPanel progress={qasState.qas1.e2eProgress} />
              )}

              {qasState.qas1.e2eResult && <E2eResultPanel result={qasState.qas1.e2eResult} />}

              {qasState.qas1.response && qas1Result && (
                <div className={styles.serverResultBlock}>
                  {qasState.qas1.e2eResult && (
                    <span className={styles.serverSectionLabel}>서버 내부 검증 결과</span>
                  )}
                  <div className={styles.qasMetrics}>
                    <div className={styles.qasMetric}>
                      <span>hold_decisions</span>
                      <strong>
                        {formatRatio(
                          readNum(qas1Result, "hold_decisions"),
                          readNum(qas1Result, "runs"),
                        )}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>payout_transfers</span>
                      <strong>{formatCount(readNum(qas1Result, "payout_transfers"))}</strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>max_decision_ms</span>
                      <strong>{formatMs(qas1MaxDecisionMs)}</strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>p50 / p95 / p99</span>
                      <strong>
                        {formatMs(readNum(qas1Result, "p50_ms"))} /{" "}
                        {formatMs(readNum(qas1Result, "p95_ms"))} /{" "}
                        {formatMs(readNum(qas1Result, "p99_ms"))}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>invariants_passed</span>
                      <strong>
                        {qas1Invariants === null ? "-" : qas1Invariants ? "통과" : "위반"}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>전체 소요 시간</span>
                      <strong>{formatMs(qasState.qas1.response.elapsed_ms)}</strong>
                    </div>
                  </div>
                  <details className={styles.rawJson}>
                    <summary>원본 JSON 결과 보기</summary>
                    <pre>{JSON.stringify(qasState.qas1.response, null, 2)}</pre>
                  </details>
                </div>
              )}
            </article>

            {/* QAS-02 */}
            <article className={styles.qasCard}>
              <div className={styles.qasHeader}>
                <div>
                  <span className={styles.qasTag}>QAS-02</span>
                  <h3>동시 요청 정합성</h3>
                </div>
                {qasState.qas2.response && (
                  <span
                    className={styles.passBadge}
                    data-passed={String(qasState.qas2.response.passed)}
                  >
                    {qasState.qas2.response.passed ? "통과" : "실패"}
                  </span>
                )}
              </div>
              <p className={styles.qasDesc}>
                운송장 등록과 거래 취소 요청이 동시에 경합할 때 단일 승자만 확정되고 이중 실행이 0건인지 검증합니다.
              </p>
              <div className={styles.qasActions}>
                <Button
                  type="button"
                  variant="default"
                  size="sm"
                  disabled={qasState.qas2.runningMode !== null}
                  aria-busy={qasState.qas2.runningMode === "e2e"}
                  onClick={() => void executeQasE2e("qas2")}
                >
                  <PendingLabel
                    pending={qasState.qas2.runningMode === "e2e"}
                    idle="E2E 네트워크 테스트 · 20건(40요청)"
                  >
                    실행 중…
                  </PendingLabel>
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={qasState.qas2.runningMode !== null}
                  aria-busy={qasState.qas2.runningMode === "runs50"}
                  onClick={() => void executeQas("qas2", 2, "runs50", { runs: 50 })}
                >
                  <PendingLabel pending={qasState.qas2.runningMode === "runs50"} idle="50건 서버 검증">
                    실행 중…
                  </PendingLabel>
                </Button>
              </div>

              {qasState.qas2.error && (
                <Notice tone="error">
                  <p>{qasState.qas2.error}</p>
                </Notice>
              )}

              {qasState.qas2.runningMode === "e2e" && qasState.qas2.e2eProgress && (
                <E2eProgressPanel progress={qasState.qas2.e2eProgress} />
              )}

              {qasState.qas2.e2eResult && <E2eResultPanel result={qasState.qas2.e2eResult} />}

              {qasState.qas2.response && qas2Result && (
                <div className={styles.serverResultBlock}>
                  {qasState.qas2.e2eResult && (
                    <span className={styles.serverSectionLabel}>서버 내부 검증 결과</span>
                  )}
                  <div className={styles.qasMetrics}>
                    <div className={styles.qasMetric}>
                      <span>single_winner_count</span>
                      <strong>
                        {formatRatio(
                          readNum(qas2Result, "single_winner_count"),
                          readNum(qas2Result, "runs"),
                        )}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>dual_execution_count</span>
                      <strong>{formatCount(readNum(qas2Result, "dual_execution_count"))}</strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>waybill_wins / cancel_wins</span>
                      <strong>
                        {formatCount(readNum(qas2Result, "waybill_wins"))} /{" "}
                        {formatCount(readNum(qas2Result, "cancel_wins"))}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>avg / p95 / max</span>
                      <strong>
                        {formatMs(readNum(qas2Result, "avg_ms"))} /{" "}
                        {formatMs(readNum(qas2Result, "p95_ms"))} /{" "}
                        {formatMs(readNum(qas2Result, "max_ms"))}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>전체 소요 시간</span>
                      <strong>{formatMs(qasState.qas2.response.elapsed_ms)}</strong>
                    </div>
                  </div>
                  <details className={styles.rawJson}>
                    <summary>원본 JSON 결과 보기</summary>
                    <pre>{JSON.stringify(qasState.qas2.response, null, 2)}</pre>
                  </details>
                </div>
              )}
            </article>

            {/* QAS-03 */}
            <article className={styles.qasCard}>
              <div className={styles.qasHeader}>
                <div>
                  <span className={styles.qasTag}>QAS-03</span>
                  <h3>장애·크래시 복구 가용성</h3>
                </div>
                {qasState.qas3.response && (
                  <span
                    className={styles.passBadge}
                    data-passed={String(qasState.qas3.response.passed)}
                  >
                    {qasState.qas3.response.passed ? "통과" : "실패"}
                  </span>
                )}
              </div>
              <p className={styles.qasDesc}>
                외부 은행 타임아웃·응답 유실·서버 재시작 크래시 상황에서 중복 지급 없이 전건 자동 복구되는지 검증합니다.
              </p>
              <div className={styles.qasActions}>
                <Button
                  type="button"
                  variant="default"
                  size="sm"
                  disabled={qasState.qas3.runningMode !== null}
                  aria-busy={qasState.qas3.runningMode === "e2e"}
                  onClick={() => void executeQasE2e("qas3")}
                >
                  <PendingLabel pending={qasState.qas3.runningMode === "e2e"} idle="E2E 네트워크 테스트 · 20건">
                    실행 중…
                  </PendingLabel>
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={qasState.qas3.runningMode !== null}
                  aria-busy={qasState.qas3.runningMode === "default"}
                  onClick={() => void executeQas("qas3", 3, "default", {})}
                >
                  <PendingLabel pending={qasState.qas3.runningMode === "default"} idle="100건 서버 검증">
                    실행 중…
                  </PendingLabel>
                </Button>
              </div>

              {qasState.qas3.error && (
                <Notice tone="error">
                  <p>{qasState.qas3.error}</p>
                </Notice>
              )}

              {qasState.qas3.runningMode === "e2e" && qasState.qas3.e2eProgress && (
                <E2eProgressPanel progress={qasState.qas3.e2eProgress} />
              )}

              {qasState.qas3.e2eResult && <E2eResultPanel result={qasState.qas3.e2eResult} />}

              {qasState.qas3.response && qas3Result && (
                <div className={styles.serverResultBlock}>
                  {qasState.qas3.e2eResult && (
                    <span className={styles.serverSectionLabel}>서버 내부 검증 결과</span>
                  )}
                  <div className={styles.qasMetrics}>
                    <div className={styles.qasMetric}>
                      <span>처리 중 유지 (held_processing)</span>
                      <strong>
                        {formatRatio(
                          readNum(qas3Result, "held_processing"),
                          readNum(qas3Result, "runs"),
                        )}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>중복 요청 차단</span>
                      <strong>{formatCount(readNum(qas3Result, "duplicates_blocked"))}</strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>장애 복구 완료 (recovered)</span>
                      <strong>
                        {formatRatio(
                          readNum(qas3Result, "recovered"),
                          readNum(qas3Result, "runs"),
                        )}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>크래시 복구 (crash_recovered)</span>
                      <strong>
                        {formatRatio(
                          readNum(qas3Result, "crash_recovered"),
                          readNum(qas3Result, "crash_cases"),
                        )}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>중복 / 누락 지급</span>
                      <strong>
                        {formatCount(readNum(qas3Result, "duplicate_payouts"))} /{" "}
                        {formatCount(readNum(qas3Result, "missing_payouts"))}
                      </strong>
                    </div>
                    <div className={styles.qasMetric}>
                      <span>전체 소요 시간</span>
                      <strong>{formatMs(qasState.qas3.response.elapsed_ms)}</strong>
                    </div>
                  </div>
                  <details className={styles.rawJson}>
                    <summary>원본 JSON 결과 보기</summary>
                    <pre>{JSON.stringify(qasState.qas3.response, null, 2)}</pre>
                  </details>
                </div>
              )}
            </article>
          </div>
        </section>
      </main>
    </ServiceShell>
  );
}
