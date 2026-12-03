"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { buttonVariants } from "@/components/ui/button";
import { ServiceShell } from "../../_components/service-shell";
import { LoadingStatus, Notice, PageHeading } from "../../_components/customer-ui";
import { notifyCustomerSessionChanged, safeCustomerNext } from "../../_lib/customer-api";
import { formatSupabaseAuthError, getSupabaseClient } from "../../_lib/supabase-client";
import styles from "../../transactions/transactions.module.css";

export default function AuthCallbackPage() {
  const router = useRouter();
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams(window.location.search);
    const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    const code = params.get("code");
    const errorParam = params.get("error") ?? hashParams.get("error");
    const errorDescription = params.get("error_description") ?? hashParams.get("error_description");
    const destination = safeCustomerNext(params.get("next"));

    async function completeAuth() {
      if (errorParam || errorDescription) {
        if (!controller.signal.aborted) {
          setError(
            errorParam === "access_denied"
              ? "로그인이 취소되었습니다. 다시 시도해 주세요."
              : formatSupabaseAuthError(errorDescription || errorParam),
          );
        }
        return;
      }

      try {
        const supabase = await getSupabaseClient(controller.signal);
        if (controller.signal.aborted) return;
        if (!supabase) {
          setError("인증 설정을 불러오지 못했습니다. 다시 로그인해 주세요.");
          return;
        }

        const { data: existing, error: sessionError } = await supabase.auth.getSession();
        if (controller.signal.aborted) return;

        if (existing.session) {
          notifyCustomerSessionChanged();
          router.replace(destination);
          return;
        }

        if (code) {
          const { error: exchangeError } = await supabase.auth.exchangeCodeForSession(code);
          if (controller.signal.aborted) return;
          if (exchangeError) {
            setError(formatSupabaseAuthError(exchangeError));
            return;
          }

          const { data: verified, error: verifyError } = await supabase.auth.getSession();
          if (controller.signal.aborted) return;
          if (verifyError) {
            setError(formatSupabaseAuthError(verifyError));
            return;
          }
          if (verified.session) {
            notifyCustomerSessionChanged();
            router.replace(destination);
            return;
          }
        }

        if (sessionError) {
          setError(formatSupabaseAuthError(sessionError));
        } else {
          setError("인증 정보가 없거나 만료되었습니다. 다시 로그인해 주세요.");
        }
      } catch (cause) {
        if (!controller.signal.aborted) {
          setError(formatSupabaseAuthError(cause));
        }
      }
    }

    void completeAuth();
    return () => controller.abort();
  }, [router]);

  return (
    <ServiceShell>
      <main className={`${styles.main} ${styles.narrow}`} id="main-content">
        <PageHeading
          title={error ? "로그인을 완료하지 못했습니다" : "로그인 확인 중"}
          description={error ? "계정 화면으로 돌아가 다시 시도해 주세요." : "인증 정보를 확인하고 안전하게 이동하고 있습니다."}
        />
        {error ? (
          <>
            <Notice tone="error">
              <p id="auth-callback-error">{error}</p>
            </Notice>
            <div className={styles.callbackActions}>
              <Link href="/account" className={buttonVariants({ variant: "outline", size: "lg" })}>
                로그인 화면으로 돌아가기
              </Link>
            </div>
          </>
        ) : (
          <Notice tone="info">
            <LoadingStatus>인증 상태를 확인하고 있습니다…</LoadingStatus>
          </Notice>
        )}
      </main>
    </ServiceShell>
  );
}
