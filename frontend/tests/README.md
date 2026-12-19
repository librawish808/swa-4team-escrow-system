# Customer browser regression

`customer-flow.cjs` uses Node's built-in test runner and an **already installed** Playwright module and browser. It never installs packages, downloads a browser, starts a server, or deletes data.

## Isolation and prerequisites

- Start a separate backend with **both** `CUSTOMER_DB_PATH` and `ESCROW_DB_PATH` pointing to distinct disposable database files. Do not use the normal preview database.
- Start a separate frontend with `BACKEND_URL` pointing to that backend. Use a separate frontend working directory/build output so the normal preview's `.next` files do not race.
- Set the backend's `CUSTOMER_ALLOWED_ORIGINS` to the test frontend origin.
- Pass the same two database paths to this script as run metadata. `CUSTOMER_TEST_ISOLATED=1` is the operator's explicit assertion that the servers use those disposable files; the browser cannot inspect the backend process environment.
- `PLAYWRIGHT_MODULE_PATH` must be an absolute path to an existing module exporting `chromium`. `PLAYWRIGHT_BROWSER_CHANNEL` defaults to installed Google Chrome (`chrome`). A missing module/browser/server causes an actionable failure, with no automatic installation.
- URLs must be local loopback URLs. The script creates uniquely named test accounts and transactions, and intentionally leaves them in the disposable database for investigation.

## Run

Example values below are **test server** values, not defaults embedded in the script:

```sh
CUSTOMER_TEST_ISOLATED=1 \
CUSTOMER_DB_PATH=/absolute/test-run/customer.sqlite3 \
ESCROW_DB_PATH=/absolute/test-run/qas.sqlite3 \
PLAYWRIGHT_MODULE_PATH=/absolute/path/to/playwright \
CUSTOMER_WEB_BASE_URL=http://127.0.0.1:3100 \
CUSTOMER_API_BASE_URL=http://127.0.0.1:3100/api/customer \
node frontend/tests/customer-flow.cjs
```

Set `CUSTOMER_TEST_ARTIFACT_DIR` to an existing output directory to control screenshots and `result.json`; otherwise the script creates a fresh directory under the OS temporary directory. The run logs its frontend/API URLs, browser channel and database paths. No account password, invitation token, recipient details or session cookie is written to the result file.

## Coverage

The baseline locks the current customer story before design changes: seller signup and registration, guest invitation/login return, one buyer/address despite a repeated UI tap, wrong-role shipping rejection, test deposit, polling-preserved waybill input/focus, seller shipment, explicit two-stage purchase confirmation, idempotent payout, refresh persistence, guest denial, cross-tab logout, and login restoration. Tests use accessible labels, visible actions and server results rather than CSS class names.

The customer product currently has **no separate delivery-arrival mutation**: shipment registration enables the buyer's explicit confirmation. The test preserves that contract rather than inventing a delivery-complete endpoint. The existing backend tests cover cancellation/refund, concurrent invitation races, CSRF/origin checks and broader API edge cases.

After the UI refactor, append `--ux` to also enforce the history query/filter/scroll/focus restoration including forward navigation, confirmation focus return, and explicit light/dark viewport overflow checks:

```sh
# Use the same environment variables as above.
node frontend/tests/customer-flow.cjs --ux
```

The history check creates ten additional isolated transactions to exercise a real scrolled list and independently verify filtering. Theme checks explicitly set `document.documentElement.dataset.theme` and verify rendered foreground colors change; they do not rely on the OS color preference. Screenshots preserve the caret to avoid injecting Playwright caret styles during hydration.

These extra checks are deliberately skipped in baseline mode because they describe the intended UX improvement, not all existing behavior. Neither mode proves physical thumb reach, safe-area behavior or iOS/Android virtual-keyboard behavior. Those require the real-device evidence described in `.omx/plans/test-spec-customer-design-refactor.md`.

This harness has no fresh-clone/CI browser installation contract. Providing Playwright, Chrome and the isolated servers remains an explicit prerequisite.

## Motion and stable interaction

`customer-motion.cjs` complements the real API story with controlled browser responses. It intercepts **every** `/api/customer/*` request, rejects unexpected endpoints, and never writes to a backend. Run it against an existing local frontend with the same external Playwright/browser prerequisites:

```sh
PLAYWRIGHT_MODULE_PATH=/absolute/path/to/playwright \
CUSTOMER_WEB_BASE_URL=http://127.0.0.1:3100 \
node frontend/tests/customer-motion.cjs
```

Coverage includes rapid account-tab changes without remounting password inputs, stationary press targets, stable pending-button width and duplicate-submit rejection, mobile menu Escape/focus return, consent focus and return, actual response-driven status changes, no replay on same-state polls, normal-motion history restoration, and reduced-motion pending feedback. Held responses explicitly distinguish request acceptance from payout completion. These controlled responses supplement `customer-flow.cjs --ux`; they do not prove backend behavior or physical-device keyboard/safe-area behavior.
