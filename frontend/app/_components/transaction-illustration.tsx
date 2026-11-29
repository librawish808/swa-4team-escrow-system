"use client";

import { useEffect, useRef } from "react";
import { Icon } from "./service-shell";
import styles from "./transaction-illustration.module.css";

export function TransactionIllustration() {
  const illustration = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = illustration.current;
    if (!element || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    // Keep the server-rendered example visible; motion starts once it enters view.
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      element.dataset.revealed = "true";
      observer.disconnect();
    }, { threshold: 0.25 });

    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return (
    <div className={styles.illustration} ref={illustration} role="img" aria-label="무선 헤드폰 100,000원 거래 예시. 입금 확인 완료, 상품 발송 대기, 구매확정 후 판매자에게 대금 지급.">
      <div className={styles.heading}><span>함께 확인하는 거래</span><span>예시</span></div>
      <div className={styles.product}>
        <div className={styles.headphones}>
          <svg viewBox="0 0 140 140" fill="none" aria-hidden="true">
            <ellipse cx="70" cy="119" rx="38" ry="7" className={styles.shadow} />
            <path d="M35 77V61a35 35 0 0 1 70 0v16" stroke="var(--input)" strokeWidth="12" />
            <path d="M35 61a35 35 0 0 1 70 0" stroke="var(--muted-foreground)" strokeWidth="5" />
            <path d="M39 72V59a31 31 0 0 1 62 0v13" stroke="var(--foreground)" strokeWidth="4" />
            <rect x="24" y="64" width="26" height="43" rx="12" fill="var(--primary)" transform="rotate(-9 24 64)" />
            <rect x="28" y="67" width="16" height="36" rx="8" fill="var(--primary-foreground)" opacity=".65" transform="rotate(-9 28 67)" />
            <rect x="91" y="62" width="26" height="43" rx="12" fill="var(--primary)" transform="rotate(9 91 62)" />
            <rect x="94" y="66" width="16" height="36" rx="8" fill="var(--primary-foreground)" opacity=".65" transform="rotate(9 94 66)" />
          </svg>
        </div>
        <div className={styles.productInfo}>
          <h2>무선 헤드폰</h2>
          <p className={styles.price}>100,000<span>원</span></p>
          <p className={styles.parties}>판매자 · 구매자 1:1</p>
        </div>
      </div>
      <div className={styles.status}>
        <div className={`${styles.statusRow} ${styles.complete}`}><Icon name="check" size={18} /><span>입금 확인</span><span className={styles.value}>완료</span></div>
        <div className={styles.statusRow}><Icon name="clock" size={18} /><span>상품 발송</span><span className={styles.value}>대기</span></div>
        <div className={styles.statusRow}><Icon name="lock" size={18} /><span>판매자 대금 지급</span><span className={styles.value}>구매확정 후</span></div>
      </div>
      <p className={styles.caption}>상품을 확인할 때까지 <strong>대금 보관 중</strong></p>
    </div>
  );
}
