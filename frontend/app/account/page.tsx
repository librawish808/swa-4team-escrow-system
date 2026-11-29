"use client";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { ServiceShell, Icon } from "../_components/service-shell";
import { customerRequest, getCustomerSession, notifyCustomerSessionChanged, safeCustomerNext, type CustomerSession } from "../_lib/customer-api";
import styles from "../transactions/transactions.module.css";
export default function AccountPage() {
  const router = useRouter();
  const [mode,setMode] = useState("login"); const [busy,setBusy] = useState(false); const [error,setError] = useState(""); const lock = useRef(false);
  useEffect(() => { const destination = safeCustomerNext(new URLSearchParams(window.location.search).get("next")); const controller = new AbortController(); void getCustomerSession(controller.signal).then(session => { if(session.user) router.replace(destination); }).catch(() => {}); return () => controller.abort(); },[router]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if(lock.current) return; const form = new FormData(event.currentTarget); lock.current=true; setBusy(true); setError("");
    try { await customerRequest<CustomerSession>(`/auth/${mode}`, { email:String(form.get("email")).trim(), password:String(form.get("password")), ...(mode === "signup" ? {name:String(form.get("name")).trim()} : {}) }); notifyCustomerSessionChanged(); router.replace(safeCustomerNext(new URLSearchParams(window.location.search).get("next"))); }
    catch(cause) { setError(cause instanceof Error ? cause.message : "요청을 처리하지 못했습니다."); } finally { lock.current=false;setBusy(false); }
  }
  return <ServiceShell><main className={`${styles.main} ${styles.narrow}`} id="main-content"><div className={styles.accountCard}><span className={styles.eyebrow}>WELCOME TO ESCROW</span><h1>반가워요.</h1><p className={styles.subtitle}>나와 상대방을 위한 안전거래를 시작하세요.</p><div className={styles.filters}>{[["login","로그인"],["signup","회원가입"]].map(([value,label])=><button key={value} aria-pressed={mode===value} disabled={busy} onClick={()=>{setMode(value);setError("");}}>{label}</button>)}</div><form className={styles.customerForm} onSubmit={submit}>{mode==="signup"&&<label>이름<input name="name" required minLength={2} maxLength={40} autoComplete="name" /></label>}<label>이메일<input name="email" type="email" required maxLength={254} autoComplete="email" /></label><label>비밀번호<input name="password" type="password" required minLength={mode==="signup"?10:1} maxLength={128} autoComplete={mode==="signup"?"new-password":"current-password"} /></label>{mode==="signup"&&<p className={styles.subtitle}>비밀번호는 10자 이상 입력해 주세요.</p>}{error&&<p role="alert" className={styles.error}>{error}</p>}<button className={styles.primary} disabled={busy}>{busy?"확인 중…":mode==="signup"?"회원가입하고 시작하기":"로그인"}<Icon name="arrow" size={17}/></button></form><p className={styles.testNote}>은행·택배는 테스트 시스템으로 연결됩니다.<br/>실제 결제와 송금은 발생하지 않습니다.</p></div></main></ServiceShell>;
}
