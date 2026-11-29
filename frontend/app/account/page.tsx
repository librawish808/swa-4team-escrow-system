"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ServiceShell } from "../_components/service-shell";
import { Field, Notice, PageHeading, PendingLabel } from "../_components/customer-ui";
import { customerRequest, getCustomerSession, notifyCustomerSessionChanged, safeCustomerNext, type CustomerSession } from "../_lib/customer-api";
import styles from "../transactions/transactions.module.css";

export default function AccountPage() {
  const router = useRouter();
  const [mode, setMode] = useState("login");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);

  useEffect(() => {
    const destination = safeCustomerNext(new URLSearchParams(window.location.search).get("next"));
    const controller = new AbortController();
    void getCustomerSession(controller.signal).then(session => {
      if (session.user) router.replace(destination);
    }).catch(() => {});
    return () => controller.abort();
  }, [router]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current) return;
    const form = new FormData(event.currentTarget);
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await customerRequest<CustomerSession>(`/auth/${mode}`, {
        email: String(form.get("email")).trim(),
        password: String(form.get("password")),
        ...(mode === "signup" ? { name: String(form.get("name")).trim() } : {}),
      });
      notifyCustomerSessionChanged();
      router.replace(safeCustomerNext(new URLSearchParams(window.location.search).get("next")));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "요청을 처리하지 못했습니다.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return (
    <ServiceShell>
      <main className={`${styles.main} ${styles.narrow}`} id="main-content">
        <PageHeading title={mode === "signup" ? "회원가입" : "로그인"} description="거래를 등록하거나 초대받은 거래에 참여하세요." />
        <div className={styles.filters} role="group" aria-label="계정 이용 방법">
          {[["login", "로그인"], ["signup", "회원가입"]].map(([value, label]) => (
            <Button key={value} type="button" variant={mode === value ? "secondary" : "ghost"} aria-pressed={mode === value} disabled={busy} onClick={() => { setMode(value); setError(""); }}>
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
          <Field id="account-email" label="이메일">
            <Input id="account-email" name="email" type="email" required maxLength={254} autoComplete="email" />
          </Field>
          <Field id="account-password" label="비밀번호" hint={mode === "signup" ? "10자 이상 입력해 주세요." : undefined}>
            <Input id="account-password" name="password" type="password" required minLength={mode === "signup" ? 10 : 1} maxLength={128} autoComplete={mode === "signup" ? "new-password" : "current-password"} aria-describedby={mode === "signup" ? "account-password-hint" : undefined} />
          </Field>
          {error && <Notice tone="error"><p id="account-error">{error}</p></Notice>}
          <Button type="submit" size="lg" disabled={busy} aria-busy={busy}><PendingLabel pending={busy} idle={mode === "signup" ? "회원가입하고 시작하기" : "로그인"}>확인 중…</PendingLabel></Button>
        </form>
        <p className={styles.testNote}>회원·거래 정보는 저장됩니다. 은행·택배는 테스트 연결이며 실제 결제와 송금은 발생하지 않습니다.</p>
      </main>
    </ServiceShell>
  );
}
