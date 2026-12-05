const sessionMarkerKey = "escrow-session-change";
const invalidators = new Set<() => void>();

export function registerSessionCacheInvalidator(fn: () => void): () => void {
  invalidators.add(fn);
  return () => {
    invalidators.delete(fn);
  };
}

export function notifyCustomerSessionChanged() {
  for (const invalidate of invalidators) {
    invalidate();
  }
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent("customer-session-changed"));
  try {
    localStorage.setItem(sessionMarkerKey, crypto.randomUUID());
  } catch {
    /* Same-tab updates still work without storage. */
  }
}

export function subscribeCustomerSessionChanges(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  const onStorage = (event: StorageEvent) => {
    if (event.key === sessionMarkerKey) {
      for (const invalidate of invalidators) {
        invalidate();
      }
      listener();
    }
  };
  window.addEventListener("customer-session-changed", listener);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener("customer-session-changed", listener);
    window.removeEventListener("storage", onStorage);
  };
}
