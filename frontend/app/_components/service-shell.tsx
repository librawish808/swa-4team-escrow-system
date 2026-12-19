"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { CustomerApiError, customerRequest, getCustomerSession, notifyCustomerSessionChanged, subscribeCustomerSessionChanges, type CustomerUser } from "../_lib/customer-api";
import { signOutSupabase } from "../_lib/supabase-client";
import { Button, buttonVariants } from "@/components/ui/button";
import { PendingLabel } from "./customer-ui";
import styles from "./service-shell.module.css";

type IconName = "shield" | "arrow" | "check" | "package" | "wallet" | "truck" | "chevron" | "help" | "plus" | "clock" | "refresh" | "search" | "close" | "lock" | "link" | "back" | "sun" | "moon";

export function Icon({ name, size = 20, className }: { name: IconName; size?: number; className?: string }) {
  const paths: Record<IconName, ReactNode> = {
    back: <path d="M20 12H5m6-6-6 6 6 6" />,
    sun: <><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/></>,
    moon: <path d="M20 15a8 8 0 0 1-11-11 9 9 0 1 0 11 11Z"/>,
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
  return <span className={styles.logo}>escrow</span>;
}

export function ServiceShell({ children, active }: { children: ReactNode; active?: "home" | "transactions" | "admin" }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [user, setUser] = useState<CustomerUser | null>(null);
  const [signingOut, setSigningOut] = useState(false);
  const [sessionError, setSessionError] = useState("");
  const shell = useRef<HTMLDivElement>(null);
  const header = useRef<HTMLElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const navigation = useRef<HTMLElement>(null);
  const signOutLock = useRef(false);
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    let current = true;
    let epoch = 0;
    const refresh = () => {
      const request = ++epoch;
      getCustomerSession().then((session) => {
        if (current && request === epoch) setUser(session.user);
      }).catch(() => { if (current && request === epoch) setUser(null); });
    };
    refresh();
    const unsubscribe = subscribeCustomerSessionChanges(refresh);
    return () => { current = false; unsubscribe(); };
  }, [pathname]);

  useEffect(() => {
    if (!menuOpen) return;
    navigation.current?.querySelector<HTMLAnchorElement>("a")?.focus();
    const outside = (event: PointerEvent) => {
      if (!header.current?.contains(event.target as Node)) setMenuOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [menuOpen]);

  function toggleTheme() {
    const theme = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]')?.setAttribute("content", theme);
    try { localStorage.setItem("color-scheme", theme); } catch { /* Session-only preference when storage is unavailable. */ }
  }

  async function signOut() {
    if (signOutLock.current) return;
    signOutLock.current = true;
    setSigningOut(true);
    setSessionError("");
    try {
      await signOutSupabase();
      try {
        await customerRequest("/auth/logout", { method: "POST", body: "{}" });
      } catch (error) {
        if (!(error instanceof CustomerApiError && error.status === 401)) {
          throw error;
        }
      }
      setUser(null);
      setMenuOpen(false);
      notifyCustomerSessionChanged();
      router.replace("/account");
    } catch (error) {
      setSessionError(error instanceof Error ? error.message : "로그아웃하지 못했습니다. 다시 시도해 주세요.");
    } finally { signOutLock.current = false; setSigningOut(false); }
  }

  return (
    <div className={`${styles.shell} customer-scope`} ref={shell} data-customer-shell>
      <a className={styles.skip} href="#main-content" onClick={(event) => {
        const main = shell.current?.querySelector("main");
        if (main) { event.preventDefault(); main.tabIndex = -1; main.focus(); main.scrollIntoView(); }
      }}>본문으로 바로가기</a>
      <header className={styles.header} ref={header} onBlur={(event) => {
        const next = event.relatedTarget as Node | null;
        if (next && !event.currentTarget.contains(next)) setMenuOpen(false);
      }} onKeyDown={(event) => {
        if (event.key === "Escape" && menuOpen) { setMenuOpen(false); menuButton.current?.focus(); }
      }}>
        <div className={styles.headerInner}>
          <Link href="/" className={styles.brandLink} aria-label="Escrow 홈"><Logo /></Link>
          <nav ref={navigation} className={`${styles.nav} ${menuOpen ? styles.navOpen : ""}`} id="service-navigation" aria-label="주 메뉴">
            <Link href="/#how-it-works" onClick={() => setMenuOpen(false)}>이용 방법</Link>
            <Link href="/#faq" onClick={() => setMenuOpen(false)}>도움말</Link>
            <Button variant="ghost" size="icon" className={styles.themeButton} onClick={toggleTheme} aria-label="화면 테마 전환">
              <span className={styles.sun}><Icon name="sun" /></span><span className={styles.moon}><Icon name="moon" /></span>
            </Button>
            <div className={styles.mobileAccount}>
              {user ? (
                <>
                  <span>{user.name}님</span>
                  <div className="flex flex-wrap items-center gap-2">
                    {user.is_admin && (
                      <Link
                        href="/admin"
                        className={buttonVariants({ variant: active === "admin" ? "default" : "secondary", size: "sm" })}
                        aria-current={active === "admin" ? "page" : undefined}
                        onClick={() => setMenuOpen(false)}
                      >
                        <Icon name="shield" size={16} />
                        관리자 대시보드
                      </Link>
                    )}
                    <Button variant="ghost" onClick={signOut} disabled={signingOut} aria-busy={signingOut}><PendingLabel pending={signingOut} idle="로그아웃">로그아웃 중</PendingLabel></Button>
                  </div>
                </>
              ) : (
                <Link href="/account" className={buttonVariants({ variant: "outline" })} onClick={() => setMenuOpen(false)}>로그인 · 회원가입</Link>
              )}
            </div>
          </nav>
          <div className={styles.headerActions}>
            {user ? <div className={styles.account}><span title={user.name}>{user.name}님</span><Button variant="ghost" onClick={signOut} disabled={signingOut} aria-busy={signingOut}><PendingLabel pending={signingOut} idle="로그아웃">로그아웃 중</PendingLabel></Button></div> : <Link href="/account" className={`${buttonVariants({ variant: "ghost" })} ${styles.accountLink}`}>로그인</Link>}
            {user?.is_admin && (
              <Link
                href="/admin"
                className={`${buttonVariants({ variant: active === "admin" ? "default" : "secondary", size: "sm" })} ${styles.accountLink}`}
                aria-current={active === "admin" ? "page" : undefined}
              >
                <Icon name="shield" size={16} />
                관리자 대시보드
              </Link>
            )}
            <Link href="/transactions" className={buttonVariants({ variant: "outline" })} aria-current={active === "transactions" ? "page" : undefined}>내 거래</Link>
            <Button variant="ghost" size="icon" className={styles.menuButton} ref={menuButton} onClick={() => setMenuOpen(!menuOpen)} aria-label={menuOpen ? "메뉴 닫기" : "메뉴 열기"} aria-expanded={menuOpen} aria-controls="service-navigation">
              {menuOpen ? <Icon name="close" /> : <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" /></svg>}
            </Button>
          </div>
        </div>
      </header>
      {sessionError && <p role="alert" className={styles.sessionError}>{sessionError}</p>}
      {children}
      <footer className={styles.footer}>
        <div className={styles.footerLinks}><span>© Escrow</span><Link href="/#faq">도움말</Link><Link href="/#how-it-works">이용 방법</Link></div>
      </footer>
    </div>
  );
}
