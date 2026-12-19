"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ServiceShell, Icon } from "../_components/service-shell";
import { Field, Notice, PageHeading, Section, TaskActions, PendingLabel, LoadingStatus } from "../_components/customer-ui";
import { CustomerApiError, customerRequest, getCustomerSession, transactionLabels, transactionEventLabels, subscribeCustomerSessionChanges, type CustomerTransaction, type CustomerUser } from "../_lib/customer-api";
import styles from "./transactions.module.css";

const won = (value: number) => `${value.toLocaleString("ko-KR")}원`;
const date = (value: string) => new Date(value).toLocaleString("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit" });
const completed = (item: CustomerTransaction) => ["COMPLETED", "CANCELLED"].includes(item.status);
type ListPosition = { filter: string; query: string; scrollY: number; focusId: string; ownerId: string | null };

function nextStep(item: CustomerTransaction) {
  if (item.return?.payment_held) return "반품을 확인하고 있어 판매자 지급을 보류하고 있습니다.";
  const seller = item.role === "seller";
  switch (item.status) {
    case "WAITING_BUYER": return "초대 링크를 구매자에게 보내 주세요. 로그인하고 배송지를 입력하면 참여할 수 있습니다.";
    case "WAITING_DEPOSIT": return seller ? "구매자의 입금 확인을 기다리고 있습니다." : "입금이 확인되면 판매자가 상품을 발송합니다.";
    case "DEPOSIT_CONFIRMED": return seller ? "상품을 발송한 뒤 택배사와 운송장 번호를 등록해 주세요." : "입금이 확인되었습니다. 판매자의 상품 발송을 기다리고 있습니다.";
    case "WAYBILL_PROCESSING": return "운송장 등록을 접수했습니다. 택배사 확인이 끝날 때까지 취소와 구매확정을 기다려 주세요.";
    case "WAYBILL_REGISTERED": return seller ? "운송장이 등록되었습니다. 구매자의 상품 확인을 기다리고 있습니다." : "상품을 받은 뒤 상태를 확인해 주세요. 구매확정하면 판매자에게 대금 지급을 요청합니다.";
    case "PAYOUT_PROCESSING": return "구매확정을 접수했습니다. 판매대금 지급 결과를 확인하고 있습니다.";
    case "COMPLETED": return "구매확정과 판매자 대금 지급이 완료되었습니다.";
    case "REFUND_PROCESSING": return "거래 취소를 접수했습니다. 환불 결과를 확인하고 있습니다.";
    case "CANCELLED": return "취소된 거래입니다. 입금·환불 결과를 아래에서 확인할 수 있습니다.";
    default: return "아래에서 거래의 현재 상태를 확인해 주세요.";
  }
}

function Status({ item, animate = false }: { item: CustomerTransaction; animate?: boolean }) {
  const status = useRef<HTMLSpanElement>(null);
  const previous = useRef({ id: item.id, value: item.status });
  useLayoutEffect(() => {
    if (!animate || !status.current) return;
    status.current.dataset.changed = String(previous.current.id === item.id && previous.current.value !== item.status);
    previous.current = { id: item.id, value: item.status };
  }, [item.id, item.status, animate]);

  return <span ref={status} className={styles.status} data-state={item.status} aria-live={animate ? "polite" : undefined} aria-atomic={animate ? true : undefined}>
    <span className={styles.statusContent} key={item.status}>
      <Icon name={item.status === "COMPLETED" ? "check" : item.status === "CANCELLED" ? "close" : "clock"} size={16} />
      {transactionLabels[item.status] ?? item.status}
    </span>
  </span>;
}

function BankRecords({ item }: { item: CustomerTransaction }) {
  return <Section title="대금 처리">
    <dl className={styles.recordRows}>
      <div><dt>입금</dt><dd>{item.bank.deposit_received ? "확인 완료" : "대기"}</dd></div>
      <div><dt>판매자 지급</dt><dd>{item.bank.payout_reference ? "완료" : item.status === "PAYOUT_PROCESSING" ? "결과 확인 중" : "미지급"}</dd></div>
      <div><dt>구매자 환불</dt><dd>{item.bank.refund_reference ? "완료" : item.status === "REFUND_PROCESSING" ? "결과 확인 중" : "환불 없음"}</dd></div>
    </dl>
    <section className={styles.history} aria-labelledby="transaction-history-title">
      <h3 id="transaction-history-title">처리 기록과 거래 이력</h3>
      <div className={styles.references}>
        {item.bank.deposit_reference && <p>입금 기록 {item.bank.deposit_reference}</p>}
        {item.bank.payout_reference && <p>지급 기록 {item.bank.payout_reference}</p>}
        {item.bank.refund_reference && <p>환불 기록 {item.bank.refund_reference}</p>}
        <p>거래 번호 {item.id}</p>
      </div>
      <ol className={styles.timeline}>{item.events.map(event => <li key={event.id}>
        <p>{transactionEventLabels[event.kind] ?? event.label}</p><time dateTime={event.created_at}>{date(event.created_at)} · 한국 시각</time>
      </li>)}</ol>
    </section>
  </Section>;
}

function TransactionsWorkspace() {
  const params = useSearchParams();
  const selected = params.get("tx");
  const [user, setUser] = useState<CustomerUser | null>(null);
  const [items, setItems] = useState<CustomerTransaction[]>([]);
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [create, setCreate] = useState(false);
  const [waybillEditor, setWaybillEditor] = useState(false);
  const [confirmation, setConfirmation] = useState<"cancel" | "confirm" | null>(null);
  const actionLock = useRef(false);
  const generation = useRef(0);
  const owner = useRef<string | null>(null);
  const restoreList = useRef<ListPosition | null>(null);
  const restoreAction = useRef(false);
  const main = useRef<HTMLElement>(null);
  const detailHeading = useRef<HTMLHeadingElement>(null);
  const consent = useRef<HTMLDivElement>(null);
  const primaryAction = useRef<HTMLButtonElement>(null);
  const cancelAction = useRef<HTMLButtonElement>(null);
  const returnAction = useRef<"primary" | "cancel">("primary");
  const createButton = useRef<HTMLButtonElement>(null);
  const transaction = items.find(item => item.id === selected);
  const visible = items.filter(item => (filter === "all" || (filter === "completed" ? completed(item) : !completed(item))) && `${item.id} ${item.title}`.toLowerCase().includes(query.trim().toLowerCase()));

  useEffect(() => subscribeCustomerSessionChanges(() => {
    generation.current++;
    owner.current = null;
    restoreList.current = null;
    setUser(null); setItems([]); setLoading(true); setNotice(""); setError("");
    setQuery(""); setFilter("all"); setConfirmation(null); setCreate(false); setWaybillEditor(false);
    setRefresh(value => value + 1);
  }), []);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      let pollEpoch = generation.current;
      try {
        const session = await getCustomerSession(controller.signal);
        if (controller.signal.aborted || pollEpoch !== generation.current) return;
        if (owner.current !== session.user?.id) {
          generation.current++;
          owner.current = session.user?.id ?? null;
          setItems([]); setConfirmation(null); setCreate(false); setWaybillEditor(false);
          setNotice(""); setError(""); setQuery(""); setFilter("all");
          pollEpoch = generation.current;
        }
        setUser(session.user);
        if (!session.user) { setItems([]); setOffline(false); return; }
        const responseEpoch = generation.current;
        const data = await customerRequest<{ transactions: CustomerTransaction[] }>("/transactions", undefined, controller.signal);
        if (!controller.signal.aborted && responseEpoch === generation.current) { setItems(data.transactions); setOffline(false); }
      } catch (cause) {
        if (!controller.signal.aborted && pollEpoch === generation.current) {
          if (cause instanceof CustomerApiError && cause.status === 401) { setUser(null); setItems([]); }
          else setOffline(true);
        }
      } finally {
        if (!controller.signal.aborted && pollEpoch === generation.current) { setLoading(false); timer = setTimeout(poll, 2500); }
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refresh]);

  useEffect(() => {
    const original = window.history.scrollRestoration;
    window.history.scrollRestoration = "manual";
    function pop(event: PopStateEvent) {
      setCreate(false); setWaybillEditor(false); setConfirmation(null); setError(""); setNotice("");
      const position = event.state?.escrowList as ListPosition | undefined;
      if (!new URLSearchParams(window.location.search).has("tx") && position?.ownerId === owner.current) {
        restoreList.current = position;
        setFilter(position.filter); setQuery(position.query);
      }
    }
    window.addEventListener("popstate", pop);
    return () => { window.history.scrollRestoration = original; window.removeEventListener("popstate", pop); };
  }, []);

  useEffect(() => {
    if (loading || selected || create) return;
    // Cached pages can resume after popstate. Read the entry again on activation,
    // and keep the snapshot until its visible row has actually received focus.
    const position = restoreList.current ?? window.history.state?.escrowList as ListPosition | undefined;
    if (!position || position.ownerId !== owner.current) return;
    const frame = requestAnimationFrame(() => {
      const row = main.current?.querySelector<HTMLElement>(`#${CSS.escape(position.focusId)}`);
      if (!row) return;
      row.focus({ preventScroll: true });
      window.scrollTo({ top: position.scrollY, behavior: "instant" });
      restoreList.current = null;
    });
    return () => cancelAnimationFrame(frame);
  }, [selected, loading, create]);

  useEffect(() => {
    if (!selected || loading || create) return;
    const frame = requestAnimationFrame(() => { detailHeading.current?.focus({ preventScroll: true }); window.scrollTo({ top: 0, behavior: "instant" }); });
    return () => cancelAnimationFrame(frame);
  }, [selected, loading, create]);

  useEffect(() => {
    if (confirmation) consent.current?.focus();
    else if (!waybillEditor && restoreAction.current) {
      restoreAction.current = false;
      (returnAction.current === "cancel" ? cancelAction : primaryAction).current?.focus();
    }
  }, [confirmation, waybillEditor]);

  function openTransaction(item: CustomerTransaction) {
    const position: ListPosition = { filter, query, scrollY: window.scrollY, focusId: `transaction-${item.id}`, ownerId: owner.current };
    // Pass only our metadata. Next copies its router keys; passing __NA ourselves bypasses its URL update.
    window.history.replaceState({ escrowList: position }, "", window.location.href);
    window.history.pushState({ escrowDetail: { fromList: true, ownerId: owner.current } }, "", `/transactions?tx=${encodeURIComponent(item.id)}`);
    setError(""); setNotice(""); setConfirmation(null); setWaybillEditor(false);
  }

  function backToList() {
    setCreate(false); setWaybillEditor(false); setConfirmation(null); setError(""); setNotice("");
    const detail = window.history.state?.escrowDetail;
    if (detail?.fromList && detail.ownerId === owner.current) window.history.back();
    else { window.history.replaceState({ escrowDetail: null }, "", "/transactions"); window.scrollTo(0, 0); }
  }

  async function act(action: () => Promise<void>) {
    if (actionLock.current) return;
    const epoch = generation.current;
    actionLock.current = true; setBusy(true); setError(""); setNotice("");
    try { await action(); }
    catch (cause) {
      if (epoch !== generation.current) return;
      setError(cause instanceof Error ? cause.message : "요청을 처리하지 못했습니다.");
      if (cause instanceof CustomerApiError && cause.status === 401) { setUser(null); setItems([]); }
    } finally { actionLock.current = false; setBusy(false); }
  }

  function update(item: CustomerTransaction) { setItems(previous => [item, ...previous.filter(entry => entry.id !== item.id)]); }
  function createTransaction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const epoch = generation.current;
    void act(async () => {
      const item = await customerRequest<CustomerTransaction>("/transactions", { title: String(form.get("title")).trim(), description: String(form.get("description")).trim(), amount: Number(form.get("amount")) }, undefined, user?.id);
      if (epoch !== generation.current) return;
      update(item); setCreate(false); openTransaction(item);
      setNotice("거래를 등록했습니다. 초대 링크를 구매자에게 보내 주세요.");
    });
  }
  function action(path: string, body: unknown = {}) {
    if (!transaction) return;
    const epoch = generation.current;
    const id = transaction.id;
    void act(async () => {
      const item = await customerRequest<CustomerTransaction>(`/transactions/${encodeURIComponent(id)}/${path}`, body, undefined, user?.id);
      if (epoch !== generation.current) return;
      update(item);
      if (new URLSearchParams(window.location.search).get("tx") === id) {
        setConfirmation(null); setWaybillEditor(false); setNotice("처리 결과가 거래 내역에 반영되었습니다.");
      }
    });
  }
  function waybill(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    action("waybill", { carrier: String(form.get("carrier")), waybill_no: String(form.get("waybill_no")).trim() });
  }
  async function copyInvitation() {
    if (!transaction?.invite_path) return;
    const epoch = generation.current;
    try { await navigator.clipboard.writeText(`${window.location.origin}${transaction.invite_path}`); if (epoch === generation.current) setNotice("초대 링크를 복사했습니다."); }
    catch { if (epoch === generation.current) setNotice("초대 링크를 직접 선택해 복사해 주세요."); }
  }
  function closeEditor() { restoreAction.current = true; setWaybillEditor(false); setConfirmation(null); }
  const can = (name: string) => transaction?.available_actions.includes(name);
  const readOnly = !waybillEditor && !confirmation;
  const hasPrimary = can("share_invite") || can("test_deposit") || can("register_waybill") || can("confirm_purchase");

  return <ServiceShell active="transactions"><main ref={main} className={`${styles.main} ${selected || create ? styles.workMain : ""}`} id="main-content">
    {(selected || create) && user && <Button variant="ghost" className={styles.back} onClick={() => {
      if (create) { setCreate(false); setError(""); requestAnimationFrame(() => createButton.current?.focus()); }
      else backToList();
    }}><Icon name="back" />거래 목록</Button>}
    {offline && <Notice tone="error">거래 내역을 불러오지 못했습니다. 연결을 확인하고 다시 시도해 주세요. <Button variant="ghost" onClick={() => setRefresh(value => value + 1)}>다시 연결</Button></Notice>}
    {error && <Notice tone="error">{error}</Notice>}
    {notice && <Notice tone="success">{notice}</Notice>}
    {loading ? <div className={styles.empty}><LoadingStatus>로그인 정보와 거래를 확인하고 있습니다.</LoadingStatus></div> : !user ? <>
      <PageHeading title="내 거래" />
      <div className={styles.empty}><h2>로그인하고 내 거래를 확인하세요</h2><p>참여한 거래의 진행 상황과 대금 처리 내역을 확인할 수 있습니다.</p><Link className={buttonVariants({ size: "lg" })} href="/account?next=%2Ftransactions">로그인 / 회원가입</Link></div>
    </> : create ? <>
      <PageHeading title="새 거래 등록" description="구매자와 합의한 상품 정보와 금액을 입력하세요." />
      <form className={styles.customerForm} onSubmit={createTransaction} aria-label="새 거래 등록">
        <Field id="title" label="상품명"><Input id="title" name="title" required minLength={2} maxLength={100} placeholder="거래할 상품 이름" autoComplete="off" autoFocus /></Field>
        <Field id="description" label="상품 설명 (선택)"><textarea id="description" name="description" maxLength={2000} rows={4} placeholder="상품 상태와 합의한 내용" /></Field>
        <Field id="amount" label="거래 금액 (원)" hint="1,000원 이상 100,000,000원 이하로 입력하세요."><Input id="amount" name="amount" type="number" inputMode="numeric" required min={1000} max={100000000} step={1} placeholder="1000" aria-describedby="amount-hint" /></Field>
        <p className={styles.formNote}>거래를 등록하면 구매자 한 명을 초대할 수 있습니다.</p>
        <Button type="submit" size="lg" disabled={busy} aria-busy={busy}><PendingLabel pending={busy} idle="거래 등록하기">등록 중…</PendingLabel></Button>
      </form>
    </> : selected ? transaction ? <>
      <section aria-label="거래 상세" className={styles.detail}>
        <div className={styles.summary} key={transaction.id}>
          <p className={styles.role}>{transaction.role === "seller" ? "판매하는 거래" : "구매하는 거래"}</p>
          <h1 ref={detailHeading} tabIndex={-1}>{transaction.title}</h1>
          <p className={styles.largeAmount}>{won(transaction.amount)}</p>
          <Status item={transaction} animate />
          <p className={styles.nextStep}>{nextStep(transaction)}</p>
        </div>
        {confirmation ? <div className={styles.confirmPanel} ref={consent} role="region" aria-labelledby="action-consent" tabIndex={-1}>
          <h2 id="action-consent">{confirmation === "confirm" ? "상품을 확인하셨나요?" : "거래를 취소할까요?"}</h2>
          <p>{confirmation === "confirm" ? "구매확정하면 판매자에게 대금 지급을 요청합니다. 구매확정 후에는 거래를 취소할 수 없습니다." : "발송 전 거래를 취소합니다. 입금된 대금이 있으면 구매자에게 환불합니다."}</p>
          <div className={styles.consentActions}>
            <Button size="lg" variant={confirmation === "cancel" ? "destructive" : "default"} disabled={busy || offline} aria-busy={busy} onClick={() => action(confirmation === "confirm" ? "confirm" : "cancel")}><PendingLabel pending={busy} idle={confirmation === "confirm" ? "확인했으며 구매확정합니다" : "거래 취소에 동의합니다"}>처리 중…</PendingLabel></Button>
            <Button variant="outline" disabled={busy} onClick={closeEditor}>돌아가기</Button>
          </div>
        </div> : waybillEditor ? <Section title="운송장 등록">
          <p className={styles.subtitle}>발송한 상품의 택배사와 운송장 번호를 입력해 주세요.</p>
          <form className={styles.customerForm} onSubmit={waybill}>
            <Field id="carrier" label="택배사"><select id="carrier" name="carrier">{["CJ대한통운", "우체국택배", "한진택배", "롯데택배"].map(value => <option key={value}>{value}</option>)}</select></Field>
            <Field id="waybill_no" label="운송장 번호" hint="8~20자리 숫자를 입력하세요."><Input id="waybill_no" name="waybill_no" inputMode="numeric" required pattern="[0-9]{8,20}" minLength={8} maxLength={20} placeholder="운송장 번호" aria-describedby="waybill_no-hint" autoFocus /></Field>
            <Button type="submit" size="lg" disabled={busy || offline} aria-busy={busy}><PendingLabel pending={busy} idle="운송장 등록하기">등록 중…</PendingLabel></Button>
            <Button variant="ghost" type="button" disabled={busy} onClick={closeEditor}>돌아가기</Button>
          </form>
        </Section> : null}
        <Section title="거래 내용">
          <p className={styles.description}>{transaction.description || "상품 설명이 없습니다."}</p>
          <dl className={styles.recordRows}><div><dt>판매자</dt><dd>{transaction.seller.name}</dd></div><div><dt>구매자</dt><dd>{transaction.buyer?.name ?? "참여 대기"}</dd></div></dl>
          {can("share_invite") && transaction.invite_path && <div className={styles.invitation}>
            <Field id="invite-link" label="거래 초대 링크" hint="이 링크로 구매자 한 명만 참여할 수 있습니다."><Input id="invite-link" readOnly value={typeof window !== "undefined" ? `${window.location.origin}${transaction.invite_path}` : transaction.invite_path} onFocus={event => event.target.select()} aria-describedby="invite-link-hint" /></Field>
          </div>}
        </Section>
        {transaction.recipient && <Section title="배송 정보">
          <p>{transaction.recipient.name} · {transaction.recipient.phone}</p>
          <p className={styles.subtitle}>({transaction.recipient.postal_code}) {transaction.recipient.address} {transaction.recipient.address_detail}</p>
          {transaction.waybill_no && <p className={styles.waybill}><Icon name="truck" />{transaction.carrier} · {transaction.waybill_no}</p>}
        </Section>}
        <BankRecords item={transaction} />
        {readOnly && can("cancel") && <div className={styles.cancel}><Button ref={cancelAction} variant="destructive" disabled={busy || offline} onClick={() => { returnAction.current = "cancel"; setConfirmation("cancel"); }}>발송 전 거래 취소</Button></div>}
      </section>
      {readOnly && hasPrimary && <TaskActions hint={can("confirm_purchase") ? "상품을 받은 뒤 구매확정해 주세요." : can("test_deposit") ? `${won(transaction.amount)} · 입금 대기` : undefined}>
        <Button ref={primaryAction} size="lg" disabled={busy || offline} aria-busy={busy} onClick={() => {
          returnAction.current = "primary";
          if (can("share_invite")) void copyInvitation();
          else if (can("test_deposit")) action("test-deposit");
          else if (can("register_waybill")) setWaybillEditor(true);
          else if (can("confirm_purchase")) setConfirmation("confirm");
        }}><PendingLabel pending={busy} idle={can("share_invite") ? "초대 링크 복사" : can("test_deposit") ? "입금 확인하기" : can("register_waybill") ? "운송장 등록" : "구매확정하기"}>처리 중…</PendingLabel></Button>
      </TaskActions>}
    </> : <div className={styles.empty}><h1>거래를 찾을 수 없습니다</h1><p>접근할 수 있는 거래인지 확인하거나 목록에서 다시 선택해 주세요.</p><Button variant="outline" onClick={backToList}>거래 목록으로</Button></div> : <>
      <PageHeading title="내 거래" description={`진행 중 ${items.filter(item => !completed(item)).length}건 · 완료 ${items.filter(completed).length}건`}>
        <Button ref={createButton} onClick={() => { setCreate(true); setError(""); setNotice(""); }} disabled={busy}><Icon name="plus" />새 거래 등록</Button>
      </PageHeading>
      <section aria-label="거래 목록" className={styles.listSection}>
        <div className={styles.toolbar}>
          <div className={styles.filters} aria-label="거래 상태 필터">{[["all", "전체"], ["ongoing", "진행 중"], ["completed", "완료"]].map(([value, label]) => <Button key={value} variant={filter === value ? "secondary" : "ghost"} aria-pressed={filter === value} onClick={() => setFilter(value)}>{label}</Button>)}</div>
          <div className={styles.search}><label htmlFor="transaction-search" className="sr-only">상품명 또는 거래 번호 검색</label><Icon name="search" size={18} /><Input id="transaction-search" type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="상품명 또는 거래 번호" /></div>
        </div>
        {!visible.length ? <div className={styles.empty}><h2>{query || filter !== "all" ? "조건에 맞는 거래가 없습니다" : "아직 참여한 거래가 없습니다"}</h2><p>{query || filter !== "all" ? "검색어나 상태를 변경해 주세요." : "판매자는 거래를 등록하고, 구매자는 받은 초대 링크로 참여해 주세요."}</p></div> : <ul className={styles.list}>{visible.map(item => <li key={item.id}>
          <Link id={`transaction-${item.id}`} href={`/transactions?tx=${encodeURIComponent(item.id)}`} scroll={false} className={styles.row} onClick={event => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault(); openTransaction(item);
          }}>
            <span className={styles.rowBody}><strong>{item.title}</strong><span>{item.role === "seller" ? "판매" : "구매"} · {item.role === "seller" ? item.buyer?.name ?? "구매자 참여 대기" : item.seller.name}</span><Status item={item} /></span>
            <span className={styles.rowAmount}>{won(item.amount)}</span><Icon name="chevron" size={18} />
          </Link>
        </li>)}</ul>}
      </section>
    </>}
  </main></ServiceShell>;
}

export default function TransactionsPage() {
  return <Suspense fallback={<ServiceShell active="transactions"><main id="main-content" className={styles.main}><LoadingStatus>거래 화면을 준비하고 있습니다.</LoadingStatus></main></ServiceShell>}><TransactionsWorkspace /></Suspense>;
}
