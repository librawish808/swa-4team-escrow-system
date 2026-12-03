import { getSupabaseAccessToken } from "./supabase-client";

export type CustomerUser = { id: string; name: string; email: string };
export type CustomerSession = { user: CustomerUser | null; csrf_token: string; auth_method?: string };
export type CustomerTransaction = {
  id: string; title: string; description: string; amount: number; status: string; role: "seller" | "buyer";
  seller: { id: string; name: string }; buyer: { id: string; name: string } | null;
  created_at: string; updated_at: string; invite_path: string | null;
  recipient: { name: string; phone: string; postal_code: string; address: string; address_detail: string } | null;
  carrier: string | null; waybill_no: string | null;
  events: { id: string; kind: string; label: string; created_at: string }[];
  bank: { mode: "test"; deposit_received: boolean; deposit_reference: string | null; payout_reference: string | null; refund_reference: string | null };
  available_actions: string[];
};
export class CustomerApiError extends Error { constructor(message: string, public status: number) { super(message); this.name = "CustomerApiError"; } }
async function send<T>(path: string, body?: unknown, csrf?: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  let accessToken: string | null = null;
  try {
    accessToken = await getSupabaseAccessToken(signal);
    const headers: Record<string, string> = {};
    if (accessToken) {
      headers.Authorization = `Bearer ${accessToken}`;
    }
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      if (!accessToken) {
        headers["X-CSRF-Token"] = csrf ?? "";
      }
    }
    response = await fetch(`/api/customer${path}`, {
      method: body === undefined ? "GET" : "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: Object.keys(headers).length > 0 ? headers : undefined,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
    });
  } catch (cause) { if (signal?.aborted) throw cause; throw new CustomerApiError("서버에 연결하지 못했습니다. 연결 상태를 확인하고 다시 시도해 주세요.", 0); }
  const data = await response.json().catch(() => null);
  if (response.status === 401 && path !== "/session" && (body !== undefined || Boolean(accessToken))) notifyCustomerSessionChanged();
  if (!response.ok) throw new CustomerApiError(typeof data?.detail === "string" ? data.detail : "요청을 처리하지 못했습니다. 다시 시도해 주세요.", response.status);
  return data as T;
}
let sessionInFlight: Promise<CustomerSession> | null = null;
export function getCustomerSession(signal?: AbortSignal): Promise<CustomerSession> {
  if (signal?.aborted) return Promise.reject(signal.reason);
  if (!sessionInFlight) {
    sessionInFlight = send<CustomerSession>("/session").finally(() => { sessionInFlight = null; });
  }
  const pending = sessionInFlight;
  if (!signal) return pending;
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(signal.reason);
    signal.addEventListener("abort", onAbort, { once: true });
    pending.then(value => { if (!signal.aborted) resolve(value); }, reject)
      .finally(() => signal.removeEventListener("abort", onAbort));
  });
}
export async function customerRequest<T>(path: string, body?: unknown, signal?: AbortSignal, expectedUserId?: string): Promise<T> {
  const init = body && typeof body === "object" && "method" in body ? body as RequestInit : null;
  const payload = init ? (typeof init.body === "string" ? JSON.parse(init.body) : undefined) : body;
  const requestSignal = signal ?? init?.signal ?? undefined;
  const session = payload === undefined ? null : await getCustomerSession(requestSignal);
  if (payload !== undefined && expectedUserId !== undefined && session?.user?.id !== expectedUserId) {
    notifyCustomerSessionChanged();
    throw new CustomerApiError("로그인 계정이 변경됐습니다. 현재 계정을 확인하고 다시 시도해 주세요.", 409);
  }
  return send<T>(path, payload, session?.csrf_token, requestSignal);
}
const sessionMarkerKey = "escrow-session-change";
export function notifyCustomerSessionChanged() {
  window.dispatchEvent(new CustomEvent("customer-session-changed"));
  try { localStorage.setItem(sessionMarkerKey, crypto.randomUUID()); } catch { /* Same-tab updates still work without storage. */ }
}
export function subscribeCustomerSessionChanges(listener: () => void): () => void {
  const onStorage = (event: StorageEvent) => { if (event.key === sessionMarkerKey) listener(); };
  window.addEventListener("customer-session-changed", listener);
  window.addEventListener("storage", onStorage);
  return () => { window.removeEventListener("customer-session-changed", listener); window.removeEventListener("storage", onStorage); };
}
export function safeCustomerNext(value: string | null): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || /[\\\x00-\x20]/.test(value)) return "/transactions";
  return value;
}
export const transactionLabels: Record<string,string> = { WAITING_BUYER: "구매자 참여 대기", WAITING_DEPOSIT: "입금 대기", DEPOSIT_CONFIRMED: "입금 확인 · 발송 대기", WAYBILL_REGISTERED: "배송 중 · 구매확정 대기", PAYOUT_PROCESSING: "판매대금 지급 확인 중", COMPLETED: "거래 완료", REFUND_PROCESSING: "환불 확인 중", CANCELLED: "거래 취소" };
// Render system events by kind so previously saved labels use the current service copy.
export const transactionEventLabels: Record<string, string> = {
  DEPOSIT_CONFIRMED: "입금이 확인됐어요",
  WAYBILL_REGISTERED: "판매자가 운송장을 등록했어요",
  PAYOUT_PROCESSING: "판매대금 지급 결과를 확인하고 있어요",
  COMPLETED: "구매확정 및 대금 지급이 완료됐어요",
  REFUND_PROCESSING: "환불 결과를 확인하고 있어요",
  CANCELLED: "거래가 취소됐어요",
};
