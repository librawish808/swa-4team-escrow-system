"use client";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { ServiceShell } from "../_components/service-shell";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Field, Notice, PageHeading, PendingLabel, LoadingStatus } from "../_components/customer-ui";
import { customerRequest, getCustomerSession, transactionLabels, subscribeCustomerSessionChanges, type CustomerUser, type CustomerTransaction } from "../_lib/customer-api";
import styles from "../transactions/transactions.module.css";
type Preview = {
  id: string;
  title: string;
  description: string;
  amount: number;
  status: string;
  seller_name: string;
  can_join: boolean;
};

export default function JoinPage() {
 const router = useRouter();
 const [preview, setPreview] = useState<Preview | null>(null);
 const [user, setUser] = useState<CustomerUser | null>(null);
 const [loaded, setLoaded] = useState(false);
 const [error, setError] = useState("");
 const [busy, setBusy] = useState(false);
 const [retry, setRetry] = useState(0);
 const lock = useRef(false);
 const generation = useRef(0);

 useEffect(() => subscribeCustomerSessionChanges(() => {
  generation.current++;
  setUser(null);
  setPreview(null);
  setLoaded(false);
  setError("");
  setRetry(value => value + 1);
 }), []);

 useEffect(() => {
  const epoch = generation.current;
  const controller = new AbortController();
  const value = new URLSearchParams(window.location.search).get("token") ?? "";
  async function load() {
   try {
    if (!value) throw new Error("초대 링크에 거래 정보가 없습니다. 판매자에게 링크를 다시 요청해 주세요.");
    const [session, item] = await Promise.all([
     getCustomerSession(controller.signal),
     customerRequest<Preview>(`/invitations/${encodeURIComponent(value)}`, undefined, controller.signal),
    ]);
    if (!controller.signal.aborted && epoch === generation.current) {
     setError("");
     setUser(session.user);
     setPreview(item);
    }
   } catch (cause) {
    if (!controller.signal.aborted && epoch === generation.current) {
     setError(cause instanceof Error ? cause.message : "초대를 불러오지 못했습니다.");
    }
   } finally {
    if (!controller.signal.aborted && epoch === generation.current) setLoaded(true);
   }
  }
  void load();
  return () => controller.abort();
 }, [retry]);

 const token = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("token") ?? "" : "";
 async function submit(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  if (lock.current) return;
  const form = new FormData(event.currentTarget);
  const epoch = generation.current;
  lock.current = true;
  setBusy(true);
  setError("");
  try {
   const transaction = await customerRequest<CustomerTransaction>(`/invitations/${encodeURIComponent(token)}/join`, Object.fromEntries(form.entries()), undefined, user?.id);
   if (epoch !== generation.current) return;
   router.replace(`/transactions?tx=${encodeURIComponent(transaction.id)}`);
  } catch (cause) {
   if (epoch !== generation.current) return;
   setError(cause instanceof Error ? cause.message : "참여하지 못했습니다.");
  } finally {
   lock.current = false;
   setBusy(false);
  }
 }
 return (
  <ServiceShell>
   <main className={`${styles.main} ${styles.narrow}`} id="main-content">
    <PageHeading title="안전거래 초대" description="상품과 금액을 확인한 뒤 배송받을 정보를 입력해 주세요." />
    {!loaded && <LoadingStatus>초대를 확인하고 있습니다…</LoadingStatus>}
    {error && <Notice tone="error"><p id="join-error">{error}</p>{!preview && <Button type="button" variant="outline" onClick={() => setRetry(value => value + 1)}>다시 확인</Button>}</Notice>}
    {preview && <>
     <section className={styles.accountCard} aria-label="초대받은 거래 내용">
      <p className={styles.subtitle}>판매자 {preview.seller_name} · {transactionLabels[preview.status] ?? preview.status}</p>
      <h2>{preview.title}</h2>
      <p className={styles.largeAmount}>{preview.amount.toLocaleString("ko-KR")}원</p>
      <p className={styles.description}>{preview.description || "상품 설명이 없습니다."}</p>
     </section>
     {!preview.can_join ? <Notice><p>이미 참여했거나 종료된 초대입니다.</p><Link className={buttonVariants({ variant: "outline" })} href={`/transactions?tx=${encodeURIComponent(preview.id)}`}>내 거래 확인하기</Link></Notice>
      : !user ? <><p className={styles.subtitle}>로그인하면 이 초대로 돌아와 참여할 수 있습니다.</p><Link className={buttonVariants({ size: "lg" })} href={`/account?next=${encodeURIComponent(`/join?token=${token}`)}`}>로그인하고 거래 참여하기</Link></>
      : <form key={user.id} className={styles.customerForm} onSubmit={submit} aria-busy={busy} aria-describedby={error ? "join-error" : undefined}>
       <h2>배송받을 정보</h2>
       <Field id="join-name" label="받는 분"><Input id="join-name" name="recipient_name" autoComplete="shipping name" required minLength={2} maxLength={40} /></Field>
       <Field id="join-phone" label="휴대전화" hint="예: 010-1234-5678"><Input id="join-phone" name="recipient_phone" type="tel" autoComplete="shipping tel" required pattern="01[016789]-?[0-9]{3,4}-?[0-9]{4}" aria-describedby="join-phone-hint" /></Field>
       <Field id="join-postal-code" label="우편번호" hint="숫자 5자리"><Input id="join-postal-code" name="postal_code" inputMode="numeric" autoComplete="shipping postal-code" required pattern="[0-9]{5}" maxLength={5} aria-describedby="join-postal-code-hint" /></Field>
       <Field id="join-address" label="주소"><Input id="join-address" name="address" autoComplete="shipping address-line1" required minLength={5} maxLength={200} /></Field>
       <Field id="join-address-detail" label="상세 주소 (선택)"><Input id="join-address-detail" name="address_detail" autoComplete="shipping address-line2" maxLength={200} /></Field>
       <Button type="submit" size="lg" disabled={busy} aria-busy={busy}><PendingLabel pending={busy} idle="거래 참여하기">참여 중…</PendingLabel></Button>
      </form>}
     <p className={styles.testNote}>은행·택배는 테스트 연결입니다. 실제 돈은 이동하지 않습니다.</p>
    </>}
   </main>
  </ServiceShell>
 );
}
