"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { customerRequest, getCustomerSession, notifyCustomerSessionChanged, subscribeCustomerSessionChanges, type CustomerUser } from "../_lib/customer-api";
import styles from "./service-shell.module.css";

type IconName = "shield" | "arrow" | "check" | "package" | "wallet" | "truck" | "chevron" | "help" | "plus" | "clock" | "refresh" | "search" | "close" | "lock" | "link";

export function Icon({ name, size = 20, className }: { name: IconName; size?: number; className?: string }) {
  const paths: Record<IconName, ReactNode> = {
    shield: <><path d="m12 3 8 3v6c0 4-4 7-8 9-4-2-8-5-8-9V6l8-3Z" /><path d="m8.5 12 2.3 2.3 4.7-4.8" /></>,
    arrow: <><path d="M4 12h15M13 6l6 6-6 6" /></>,
    check: <path d="m5 12 4 4L19 6" />,
    package: <><path d="m12 3 9 5-9 5-9-5 9-5ZM3 8v9l9 5 9-5V8M12 13v9M7.5 5.5l9 5" /></>,
    wallet: <><rect x="3" y="5" width="18" height="15" rx="3" /><path d="M3 8V6a2 2 0 0 1 1.5-2L17 2v3M21 11h-5v5h5" /><path d="M17.5 13.5h.1" /></>,
    truck: <><path d="M3 5h11v12H3zM14 9h4l3 4v4h-7M14 13h7" /><circle cx="6" cy="18" r="2" /><circle cx="18" cy="18" r="2" /></>,
    chevron: <path d="m9 5 7 7-7 7" />,
    help: <><circle cx="12" cy="12" r="9" /><path d="M9.5 9a2.5 2.5 0 1 1 4 2c-1 .6-1.5 1-1.5 2M12 17h.01" /></>,
    plus: <path d="M12 5v14M5 12h14" />,
    clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
    refresh: <><path d="M20 8a8 8 0 0 0-14-3L3 8m0-5v5h5M4 16a8 8 0 0 0 14 3l3-3m0 5v-5h-5" /></>,
    search: <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 5 5" /></>,
    close: <path d="m6 6 12 12M6 18 18 6" />,
    lock: <><rect x="5" y="10" width="14" height="11" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3" /></>,
    link: <><path d="m10 13 4-4M8 15l-1 1a3 3 0 0 1-4-4l4-4a3 3 0 0 1 4 0M13 16a3 3 0 0 0 4 0l4-4a3 3 0 0 0-4-4l-1 1" /></>,
  };
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={className}>{paths[name]}</svg>;
}

export function Logo() {
  return <span className={styles.logo}><span className={styles.logoMark}><Icon name="shield" size={28} /></span>escrow<span className={styles.logoDot}>.</span></span>;
}

export function ServiceShell({ children, active }: { children: ReactNode; active?: "home" | "transactions" }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [user, setUser] = useState<CustomerUser | null>(null);
  const [signingOut, setSigningOut] = useState(false);
  const [sessionError, setSessionError] = useState("");
  const shell = useRef<HTMLDivElement>(null);
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    let current = true;
    const refresh = () => {
      getCustomerSession().then((session) => {
        if (current) setUser(session.user);
      }).catch(() => { if (current) setUser(null); });
    };
    refresh();
    const unsubscribe = subscribeCustomerSessionChanges(refresh);
    return () => { current = false; unsubscribe(); };
  }, [pathname]);

  async function signOut() {
    setSigningOut(true);
    setSessionError("");
    try {
      await customerRequest("/auth/logout", { method: "POST", body: "{}" });
      setUser(null);
      notifyCustomerSessionChanged();
      router.replace("/account");
    } catch (error) {
      setSessionError(error instanceof Error ? error.message : "로그아웃하지 못했습니다. 다시 시도해 주세요.");
    } finally { setSigningOut(false); }
  }
  return (
    <div className={styles.shell} ref={shell}>
      <a className={styles.skip} href="#main-content" onClick={(event) => {
        const main = shell.current?.querySelector("main");
        if (main) { event.preventDefault(); main.tabIndex = -1; main.focus(); main.scrollIntoView(); }
      }}>본문으로 바로가기</a>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <Link href="/" aria-label="Escrow 홈"><Logo /></Link>
          <nav className={`${styles.nav} ${menuOpen ? styles.navOpen : ""}`} id="service-navigation" aria-label="주 메뉴">
            <Link href="/#about" onClick={() => setMenuOpen(false)}>서비스 소개</Link>
            <Link href="/#how-it-works" onClick={() => setMenuOpen(false)}>이용 방법</Link>
            <Link href="/#faq" onClick={() => setMenuOpen(false)}>자주 묻는 질문</Link>
            {user ? <span className={styles.mobileAccount}>{user.name}님 <button type="button" onClick={signOut} disabled={signingOut}>{signingOut ? "로그아웃 중" : "로그아웃"}</button></span> : <Link href="/account" className={styles.mobileAccount} onClick={() => setMenuOpen(false)}>로그인 · 회원가입</Link>}
          </nav>
          <div className={styles.headerActions}>
            {user ? <span className={styles.account}><span title={user.name}>{user.name}님</span><button type="button" onClick={signOut} disabled={signingOut}>{signingOut ? "로그아웃 중" : "로그아웃"}</button></span> : <Link href="/account" className={styles.accountLink}>로그인</Link>}
            <Link href="/transactions" className={styles.myTransactions} aria-current={active === "transactions" ? "page" : undefined}>내 거래</Link>
            <button type="button" className={styles.menuButton} onClick={() => setMenuOpen(!menuOpen)} aria-label={menuOpen ? "메뉴 닫기" : "메뉴 열기"} aria-expanded={menuOpen} aria-controls="service-navigation">
              {menuOpen ? <Icon name="close" /> : <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" /></svg>}
            </button>
          </div>
        </div>
      </header>
      {sessionError ? <p role="alert" className={styles.sessionError}>{sessionError}</p> : null}
      {children}
      <footer className={styles.footer}>
        <div className={styles.footerMain}>
          <div><Link href="/" aria-label="Escrow 홈"><Logo /></Link><p>사람과 사람 사이, 안심을 잇다.</p></div>
          <div className={styles.footerLinks}><Link href="/#how-it-works">이용 가이드</Link><Link href="/#faq">도움말</Link><Link href="/transactions">내 거래</Link></div>
        </div>
        <div className={styles.footerBottom}><p>© Escrow. Built for peace of mind.</p><p>은행·택배 테스트 연동 · 실제 입금 및 송금은 발생하지 않습니다.</p></div>
      </footer>
    </div>
  );
}
