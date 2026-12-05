"use client";

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import type { Provider } from "@supabase/supabase-js";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ServiceShell } from "../_components/service-shell";
import { Field, Notice, PageHeading, PendingLabel } from "../_components/customer-ui";
import { adminLogin, CustomerApiError, customerRequest, getCustomerSession, notifyCustomerSessionChanged, safeCustomerNext, type CustomerSession } from "../_lib/customer-api";
import {
  formatSupabaseAuthError,
  getSupabaseClient,
  getSupabaseConfig,
  signOutSupabase,
  type SupabasePublicConfig,
} from "../_lib/supabase-client";
import styles from "../transactions/transactions.module.css";

const OAUTH_PROVIDER_LABELS: Record<string, string> = {
  google: "Google로 계속하기",
  github: "GitHub로 계속하기",
};

function ProviderIcon({ provider }: { provider: string }): ReactNode {
  if (provider === "google") {
    return (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path
          fill="currentColor"
          d="M21.8 12.2c0-.7-.1-1.4-.2-2H12v3.8h5.5a4.7 4.7 0 0 1-2 3.1v2.6h3.2c1.9-1.8 3.1-4.4 3.1-7.5Z"
        />
        <path
          fill="currentColor"
          d="M12 22c2.7 0 5-.9 6.7-2.4l-3.2-2.6c-.9.6-2.1 1-3.5 1-2.7 0-5-1.8-5.8-4.3H2.9v2.7A10 10 0 0 0 12 22Z"
        />
        <path
          fill="currentColor"
          d="M6.2 13.7A6 6 0 0 1 5.9 12c0-.6.1-1.2.3-1.7V7.6H2.9A10 10 0 0 0 2 12c0 1.6.4 3.1.9 4.4l3.3-2.7Z"
        />
        <path
          fill="currentColor"
          d="M12 6c1.5 0 2.8.5 3.9 1.5l2.9-2.9A9.9 9.9 0 0 0 12 2 10 10 0 0 0 2.9 7.6l3.3 2.7C7 7.8 9.3 6 12 6Z"
        />
      </svg>
    );
  }
  if (provider === "github") {
    return (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path
          fill="currentColor"
          d="M12 2a10 10 0 0 0-3.2 19.5c.5.1.7-.2.7-.5v-1.8c-2.8.6-3.4-1.2-3.4-1.2-.5-1.1-1.1-1.4-1.1-1.4-.9-.6.1-.6.1-.6 1 .1 1.5 1 1.5 1 .9 1.5 2.4 1.1 3 .8.1-.7.3-1.1.6-1.4-2.2-.3-4.6-1.1-4.6-5a3.9 3.9 0 0 1 1-2.7 3.6 3.6 0 0 1 .1-2.7s.8-.3 2.8 1a9.5 9.5 0 0 1 5 0c2-1.3 2.8-1 2.8-1a3.6 3.6 0 0 1 .1 2.7 3.9 3.9 0 0 1 1 2.7c0 3.9-2.4 4.7-4.6 5 .4.3.7.9.7 1.9V21c0 .3.2.6.7.5A10 10 0 0 0 12 2Z"
        />
      </svg>
    );
  }
  return null;
}

export default function AccountPage() {
  const router = useRouter();
  const [mode, setMode] = useState("login");
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [supabaseConfig, setSupabaseConfig] = useState<SupabasePublicConfig | null>(null);
  const lock = useRef(false);
  const busy = pendingAction !== null;

  useEffect(() => {
    const rawNext = new URLSearchParams(window.location.search).get("next");
    const destination = safeCustomerNext(rawNext);
    const controller = new AbortController();
    void getCustomerSession(controller.signal).then(session => {
      if (session.user) {
        router.replace(rawNext ? destination : session.user.is_admin ? "/admin" : destination);
      }
    }).catch(() => {});
    void getSupabaseConfig(controller.signal).then(config => {
      if (!controller.signal.aborted) setSupabaseConfig(config);
    }).catch(() => {});
    return () => controller.abort();
  }, [router]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current) return;
    const form = new FormData(event.currentTarget);
    const identifier = String(form.get("email") ?? "").trim();
    const password = String(form.get("password") ?? "");
    const name = String(form.get("name") ?? "").trim();
    const rawNext = new URLSearchParams(window.location.search).get("next");
    const destination = safeCustomerNext(rawNext);

    lock.current = true;
    setPendingAction("form");
    setError("");
    setNotice("");
    let resolvedConfig = supabaseConfig;
    try {
      if (mode === "login" && !identifier.includes("@")) {
        await signOutSupabase();
        await adminLogin(identifier, password);
        notifyCustomerSessionChanged();
        router.replace(rawNext ? destination : "/admin");
        return;
      }

      resolvedConfig = supabaseConfig ?? (await getSupabaseConfig());
      if (resolvedConfig.supabase_enabled) {
        const supabase = await getSupabaseClient();
        if (!supabase) {
          setError("인증 서비스를 초기화하지 못했습니다. 다시 시도해 주세요.");
          return;
        }
        if (mode === "login") {
          const { error: authError } = await supabase.auth.signInWithPassword({ email: identifier, password });
          if (authError) {
            setError(formatSupabaseAuthError(authError));
            return;
          }
          notifyCustomerSessionChanged();
          router.replace(destination);
          return;
        }
        const emailRedirectTo = `${window.location.origin}/auth/callback?next=${encodeURIComponent(destination)}`;
        const { data, error: authError } = await supabase.auth.signUp({
          email: identifier,
          password,
          options: {
            data: { name },
            emailRedirectTo,
          },
        });
        if (authError) {
          setError(formatSupabaseAuthError(authError));
          return;
        }
        if (data.session) {
          notifyCustomerSessionChanged();
          router.replace(destination);
          return;
        }
        setNotice("인증 이메일을 보냈습니다. 메일함에서 확인 링크를 눌러 회원가입을 완료해 주세요.");
        return;
      }

      await customerRequest<CustomerSession>(`/auth/${mode}`, {
        email: identifier,
        password,
        ...(mode === "signup" ? { name } : {}),
      });
      notifyCustomerSessionChanged();
      router.replace(destination);
    } catch (cause) {
      if (cause instanceof CustomerApiError) {
        setError(cause.message);
      } else if (resolvedConfig?.supabase_enabled) {
        setError(formatSupabaseAuthError(cause));
      } else {
        setError(cause instanceof Error ? cause.message : "요청을 처리하지 못했습니다.");
      }
    } finally {
      lock.current = false;
      setPendingAction(null);
    }
  }

  async function signInWithOAuth(provider: string) {
    if (lock.current) return;
    const destination = safeCustomerNext(new URLSearchParams(window.location.search).get("next"));
    lock.current = true;
    setPendingAction(provider);
    setError("");
    setNotice("");
    try {
      const supabase = await getSupabaseClient();
      if (!supabase) {
        setError("소셜 로그인을 사용할 수 없습니다. 이메일 로그인을 이용해 주세요.");
        lock.current = false;
        setPendingAction(null);
        return;
      }
      const { data, error: authError } = await supabase.auth.signInWithOAuth({
        provider: provider as Provider,
        options: {
          redirectTo: `${window.location.origin}/auth/callback?next=${encodeURIComponent(destination)}`,
        },
      });
      if (authError || !data?.url) {
        setError(formatSupabaseAuthError(authError));
        lock.current = false;
        setPendingAction(null);
      }
    } catch (cause) {
      setError(formatSupabaseAuthError(cause));
      lock.current = false;
      setPendingAction(null);
    }
  }

  const oauthProviders = supabaseConfig?.supabase_enabled ? supabaseConfig.oauth_providers : [];

  return (
    <ServiceShell>
      <main className={`${styles.main} ${styles.narrow}`} id="main-content">
        <PageHeading title={mode === "signup" ? "회원가입" : "로그인"} description="거래를 등록하거나 초대받은 거래에 참여하세요." />
        <div className={styles.filters} role="group" aria-label="계정 이용 방법">
          {[["login", "로그인"], ["signup", "회원가입"]].map(([value, label]) => (
            <Button key={value} type="button" variant={mode === value ? "secondary" : "ghost"} aria-pressed={mode === value} disabled={busy} onClick={() => { setMode(value); setError(""); setNotice(""); }}>
              {label}
            </Button>
          ))}
        </div>
        <form className={styles.customerForm} onSubmit={submit} aria-busy={busy} aria-describedby={error ? "account-error" : undefined}>
          {mode === "signup" && (
            <Field id="account-name" label="이름" reveal>
              <Input id="account-name" name="name" required minLength={2} maxLength={40} autoComplete="name" />
            </Field>
          )}
          <Field id="account-email" label={mode === "signup" ? "이메일" : "이메일 또는 아이디"}>
            <Input
              id="account-email"
              name="email"
              type={mode === "signup" ? "email" : "text"}
              required
              maxLength={254}
              autoComplete={mode === "signup" ? "email" : "username"}
            />
          </Field>
          <Field id="account-password" label="비밀번호" hint={mode === "signup" ? "10자 이상 입력해 주세요." : undefined}>
            <Input id="account-password" name="password" type="password" required minLength={mode === "signup" ? 10 : 1} maxLength={128} autoComplete={mode === "signup" ? "new-password" : "current-password"} aria-describedby={mode === "signup" ? "account-password-hint" : undefined} />
          </Field>
          {notice && <Notice tone="success"><p id="account-notice">{notice}</p></Notice>}
          {error && <Notice tone="error"><p id="account-error">{error}</p></Notice>}
          <Button type="submit" size="lg" disabled={busy} aria-busy={pendingAction === "form"}>
            <PendingLabel pending={pendingAction === "form"} idle={mode === "signup" ? "회원가입하고 시작하기" : "로그인"}>확인 중…</PendingLabel>
          </Button>
        </form>
        {oauthProviders.length > 0 && (
          <section className={styles.oauthSection} aria-label="소셜 로그인">
            <div className={styles.oauthDivider}>
              <span>또는 소셜 계정으로 계속하기</span>
            </div>
            <div className={styles.oauthButtons}>
              {oauthProviders.map((provider) => {
                const label = OAUTH_PROVIDER_LABELS[provider] ?? `${provider}로 계속하기`;
                return (
                  <Button
                    key={provider}
                    type="button"
                    variant="outline"
                    size="lg"
                    className={styles.oauthButton}
                    disabled={busy}
                    aria-busy={pendingAction === provider}
                    onClick={() => void signInWithOAuth(provider)}
                  >
                    <ProviderIcon provider={provider} />
                    <PendingLabel pending={pendingAction === provider} idle={label}>연결 중…</PendingLabel>
                  </Button>
                );
              })}
            </div>
          </section>
        )}
      </main>
    </ServiceShell>
  );
}
