"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { Label } from "@/components/ui/label";
import styles from "./customer-ui.module.css";

export function Field({ id, label, hint, error, reveal = false, children }: {
  id: string; label: string; hint?: string; error?: string; reveal?: boolean; children: ReactNode;
}) {
  return <div className={`${styles.field} ${reveal ? styles.reveal : ""}`}>
    <Label htmlFor={id}>{label}</Label>
    {children}
    {hint && <p id={`${id}-hint`} className={styles.hint}>{hint}</p>}
    {error && <p id={`${id}-error`} className={styles.fieldError}>{error}</p>}
  </div>;
}

/** Both labels occupy the same cell so pending text never changes button width. */
export function PendingLabel({ pending, idle, children }: {
  pending: boolean; idle: string; children: string;
}) {
  return <span className={styles.actionLabel} data-pending={pending}>
    <span aria-hidden={pending}>{idle}</span>
    <span className={styles.pendingLabel} aria-hidden={!pending}><span className={styles.spinner} aria-hidden="true" />{children}</span>
  </span>;
}

export function LoadingStatus({ children }: { children: ReactNode }) {
  return <span className={styles.loading} role="status"><span className={styles.spinner} aria-hidden="true" />{children}</span>;
}

export function Notice({ tone = "info", children }: {
  tone?: "error" | "info" | "success"; children: ReactNode;
}) {
  return <div className={`${styles.notice} ${styles[tone]}`} role={tone === "error" ? "alert" : "status"}>{children}</div>;
}

export function PageHeading({ title, description, children }: {
  title: string; description?: string; children?: ReactNode;
}) {
  return <div className={styles.heading}>
    <div><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {children && <div className={styles.headingAction}>{children}</div>}
  </div>;
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return <section className={styles.section}><h2>{title}</h2>{children}</section>;
}

/** Read-only tasks only: editing and consent screens use actions in document flow. */
export function TaskActions({ children, hint }: { children: ReactNode; hint?: string }) {
  const bar = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = bar.current;
    const shell = node?.closest<HTMLElement>("[data-customer-shell]");
    if (!node || !shell) return;
    const measure = () => shell.style.setProperty("--task-actions-height", `${node.getBoundingClientRect().height}px`);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => { observer.disconnect(); shell.style.removeProperty("--task-actions-height"); };
  }, []);
  return <div className={styles.taskActions} ref={bar} data-task-actions>
    <div className={styles.taskInner}>{hint && <p>{hint}</p>}{children}</div>
  </div>;
}
