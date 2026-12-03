import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { notifyCustomerSessionChanged } from "./session-events";

export type SupabasePublicConfig = {
  supabase_enabled: boolean;
  supabase_url: string | null;
  supabase_anon_key: string | null;
  oauth_providers: string[];
};

const DISABLED_CONFIG: SupabasePublicConfig = {
  supabase_enabled: false,
  supabase_url: null,
  supabase_anon_key: null,
  oauth_providers: [],
};

let configPromise: Promise<SupabasePublicConfig> | null = null;
let supabaseClient: SupabaseClient | null = null;
let authSubscriptionRegistered = false;

function withAbortSignal<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(signal.reason);
    signal.addEventListener("abort", onAbort, { once: true });
    promise
      .then((value) => {
        if (!signal.aborted) resolve(value);
      }, reject)
      .finally(() => signal.removeEventListener("abort", onAbort));
  });
}

export async function getSupabaseConfig(signal?: AbortSignal): Promise<SupabasePublicConfig> {
  if (signal?.aborted) return Promise.reject(signal.reason);

  const envUrl = process.env.NEXT_PUBLIC_SUPABASE_URL?.trim() ?? "";
  const envAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY?.trim() ?? "";
  if (envUrl && envAnonKey) {
    const oauthProviders = (process.env.NEXT_PUBLIC_SUPABASE_OAUTH_PROVIDERS ?? "google,github")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    return {
      supabase_enabled: true,
      supabase_url: envUrl,
      supabase_anon_key: envAnonKey,
      oauth_providers: oauthProviders,
    };
  }

  if (typeof window === "undefined") {
    return DISABLED_CONFIG;
  }

  if (!configPromise) {
    const pending = fetch("/api/customer/auth/config", {
      credentials: "same-origin",
      cache: "no-store",
      signal: AbortSignal.timeout(10000),
    })
      .then(async (response) => {
        if (!response.ok) {
          if (configPromise === pending) configPromise = null;
          return DISABLED_CONFIG;
        }
        const data = (await response.json().catch(() => null)) as Partial<SupabasePublicConfig> | null;
        if (!data?.supabase_enabled || !data.supabase_url || !data.supabase_anon_key) {
          return DISABLED_CONFIG;
        }
        return {
          supabase_enabled: true,
          supabase_url: data.supabase_url,
          supabase_anon_key: data.supabase_anon_key,
          oauth_providers: Array.isArray(data.oauth_providers)
            ? data.oauth_providers
                .filter((provider): provider is string => typeof provider === "string" && provider.trim().length > 0)
                .map((provider) => provider.trim())
            : [],
        };
      })
      .catch(() => {
        if (configPromise === pending) configPromise = null;
        return DISABLED_CONFIG;
      });
    configPromise = pending;
  }

  return withAbortSignal(configPromise, signal);
}

export async function getSupabaseClient(signal?: AbortSignal): Promise<SupabaseClient | null> {
  if (typeof window === "undefined") return null;

  const config = await getSupabaseConfig(signal);
  if (!config.supabase_enabled || !config.supabase_url || !config.supabase_anon_key) {
    return null;
  }

  if (!supabaseClient) {
    supabaseClient = createClient(config.supabase_url, config.supabase_anon_key, {
      auth: {
        flowType: "pkce",
        persistSession: true,
        autoRefreshToken: true,
        detectSessionInUrl: false,
      },
    });
    if (!authSubscriptionRegistered) {
      authSubscriptionRegistered = true;
      supabaseClient.auth.onAuthStateChange((event) => {
        if (
          event === "SIGNED_IN" ||
          event === "SIGNED_OUT" ||
          event === "TOKEN_REFRESHED" ||
          event === "USER_UPDATED"
        ) {
          notifyCustomerSessionChanged();
        }
      });
    }
  }

  return supabaseClient;
}

export async function getSupabaseAccessToken(signal?: AbortSignal): Promise<string | null> {
  const client = await getSupabaseClient(signal);
  if (!client) return null;

  const { data, error } = await client.auth.getSession();
  if (error) return null;
  return data.session?.access_token ?? null;
}

export async function signOutSupabase(): Promise<void> {
  const client = supabaseClient ?? (await getSupabaseClient().catch(() => null));
  if (!client) return;

  try {
    const { error } = await client.auth.signOut();
    if (error) {
      await client.auth.signOut({ scope: "local" }).catch(() => {});
    }
  } catch {
    await client.auth.signOut({ scope: "local" }).catch(() => {});
  }
}

export function formatSupabaseAuthError(error: unknown): string {
  const raw =
    typeof error === "string"
      ? error
      : error && typeof error === "object" && "message" in error && typeof (error as { message: unknown }).message === "string"
        ? (error as { message: string }).message
        : "";
  const message = raw.toLowerCase();

  if (message.includes("invalid login credentials") || message.includes("invalid_credentials")) {
    return "이메일 또는 비밀번호를 확인하세요.";
  }
  if (message.includes("email not confirmed")) {
    return "이메일 인증이 필요합니다. 메일함의 인증 링크를 확인해 주세요.";
  }
  if (message.includes("user already registered") || message.includes("already been registered")) {
    return "이미 가입된 이메일입니다. 로그인해 주세요.";
  }
  if (message.includes("password should be at least")) {
    return "비밀번호는 10자 이상 입력해 주세요.";
  }
  if (message.includes("provider is not enabled") || message.includes("unsupported provider")) {
    return "현재 이 소셜 로그인은 아직 활성화되지 않았습니다. 이메일 로그인을 이용해 주세요.";
  }
  if (
    message.includes("rate limit") ||
    message.includes("too many requests") ||
    message.includes("over_request_rate_limit") ||
    message.includes("over_email_send_rate_limit")
  ) {
    return "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.";
  }
  return "인증 요청을 처리하지 못했습니다. 다시 시도해 주세요.";
}
