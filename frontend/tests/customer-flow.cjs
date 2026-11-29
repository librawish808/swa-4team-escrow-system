#!/usr/bin/env node
/* eslint-disable @typescript-eslint/no-require-imports -- CommonJS harness intentionally loads an externally supplied Playwright module. */
"use strict";

// External Playwright is intentional: this project does not silently install a runner.
const assert = require("node:assert/strict");
const { after, before, describe, it: nativeIt } = require("node:test");
const { mkdtempSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");

function required(name) {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required. See frontend/tests/README.md.`);
  return value;
}

function localUrl(name, fallback) {
  const value = new URL(process.env[name] || fallback || required(name));
  assert(["http:", "https:"].includes(value.protocol), `${name} must be HTTP(S).`);
  assert(["localhost", "127.0.0.1", "[::1]"].includes(value.hostname), `${name} must point to an isolated local server.`);
  return value.toString().replace(/\/$/, "");
}

assert.equal(required("CUSTOMER_TEST_ISOLATED"), "1", "Set CUSTOMER_TEST_ISOLATED=1 only for servers using disposable test databases.");
const customerDb = required("CUSTOMER_DB_PATH");
const escrowDb = required("ESCROW_DB_PATH");
assert(path.isAbsolute(customerDb) && path.isAbsolute(escrowDb), "Test DB paths must be absolute.");
assert.notEqual(customerDb, escrowDb, "Customer and QAS test databases must be distinct.");
const modulePath = required("PLAYWRIGHT_MODULE_PATH");
assert(path.isAbsolute(modulePath), "PLAYWRIGHT_MODULE_PATH must be an absolute path to an existing Playwright module.");
let chromium;
try { ({ chromium } = require(modulePath)); }
catch (error) { throw new Error(`Cannot load Playwright at PLAYWRIGHT_MODULE_PATH. No installation was attempted. ${error.message}`); }
assert(chromium?.launch, "PLAYWRIGHT_MODULE_PATH did not export chromium.launch.");

const web = localUrl("CUSTOMER_WEB_BASE_URL");
const api = localUrl("CUSTOMER_API_BASE_URL", `${web}/api/customer`);
const channel = process.env.PLAYWRIGHT_BROWSER_CHANNEL || "chrome";
const ux = process.argv.includes("--ux");
const artifacts = process.env.CUSTOMER_TEST_ARTIFACT_DIR || mkdtempSync(path.join(tmpdir(), "escrow-customer-flow-"));
const runId = `${Date.now()}-${process.pid}`;
const password = "Regression-pass-2026!";
const title = `회귀 확인용 무선 헤드폰 ${runId}`;
const description = "판매자와 구매자가 상품 상태·구성품·금액을 합의한 테스트 상품입니다.";
const emails = { seller: `seller-${runId}@example.com`, buyer: `buyer-${runId}@example.com` };
const address = { name: "회귀 구매자", phone: "01012345678", postal: "12345", street: "테스트시 테스트로 10", detail: "101호" };

let browser, seller, buyer, sellerPage, buyerPage, txId, invitePath, completed;
const contexts = [];
const browserErrors = [];
let prerequisiteFailure;

// The story shares a transaction; skip dependent steps after a failed prerequisite
// instead of reporting a long chain of unrelated locator timeouts.
function it(name, options, callback) {
  if (typeof options === "function") { callback = options; options = {}; }
  const { terminalCheck, ...testOptions } = options;
  return nativeIt(name, testOptions, async test => {
    if (prerequisiteFailure) { test.skip(`Prerequisite failed: ${prerequisiteFailure}`); return; }
    try { await callback(test); }
    catch (error) { if (!terminalCheck) prerequisiteFailure = name; console.error(`${name}: ${error.stack}`); throw error; }
  });
}

async function context(viewport) {
  const value = await browser.newContext({ viewport, reducedMotion: "reduce", colorScheme: "dark" });
  value.setDefaultTimeout(12000);
  value.setDefaultNavigationTimeout(20000);
  value.on("page", page => {
    page.on("pageerror", error => browserErrors.push(error.message));
    page.on("console", message => {
      if (message.type() === "error" && /hydrat|server.rendered/i.test(message.text())) browserErrors.push(`Hydration: ${message.text()}`);
    });
  });
  contexts.push(value);
  return value;
}

async function session(client) {
  const response = await client.request.get(`${api}/session`);
  assert.equal(response.status(), 200, `Session request failed: ${response.status()}`);
  return response.json();
}

async function post(client, route, body = {}) {
  const value = await session(client);
  return client.request.post(`${api}${route}`, { data: body, headers: { "X-CSRF-Token": value.csrf_token } });
}

async function transaction(client) {
  const response = await client.request.get(`${api}/transactions/${encodeURIComponent(txId)}`);
  assert.equal(response.status(), 200, `Transaction read failed: ${response.status()}`);
  return response.json();
}

async function waitStatus(client, status) {
  const deadline = Date.now() + 15000;
  let value;
  do {
    value = await transaction(client);
    if (value.status === status) return value;
    // Poll the observable server result; no fixed sleep is used to decide success.
    await new Promise(resolve => setTimeout(resolve, 100));
  } while (Date.now() < deadline);
  assert.equal(value.status, status, `Transaction did not reach ${status}.`);
}

async function signupOnCurrentPage(page, role) {
  await page.getByRole("button", { name: "회원가입", exact: true }).click();
  const main = page.getByRole("main");
  await main.getByLabel("이름", { exact: true }).fill(role === "seller" ? "회귀 판매자" : "회귀 구매자");
  await main.getByLabel("이메일", { exact: true }).fill(emails[role]);
  await main.getByLabel("비밀번호", { exact: true }).fill(password);
  await page.getByRole("button", { name: "회원가입하고 시작하기", exact: true }).click();
}

async function fillRecipient(page) {
  const main = page.getByRole("main");
  await main.getByLabel("받는 분", { exact: true }).fill(address.name);
  await main.getByLabel("휴대전화", { exact: true }).fill(address.phone);
  await main.getByLabel("우편번호", { exact: true }).fill(address.postal);
  await main.getByLabel("주소", { exact: true }).fill(address.street);
  await main.getByLabel("상세 주소 (선택)", { exact: true }).fill(address.detail);
}

async function duplicateClick(locator) {
  await locator.evaluate(button => { button.click(); button.click(); });
}

async function logout(page) {
  let button = page.getByRole("button", { name: "로그아웃", exact: true });
  if (!await button.count()) {
    await page.getByRole("button", { name: "메뉴 열기", exact: true }).click();
    button = page.getByRole("button", { name: "로그아웃", exact: true });
  }
  await button.first().click();
  await page.waitForURL(url => url.pathname === "/account");
}

async function tick(page) {
  await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
}

async function capture(page, name) {
  await tick(page);
  await page.screenshot({ path: path.join(artifacts, `${name}.png`), fullPage: true, animations: "disabled", caret: "initial" });
}

describe("customer escrow browser regression", { concurrency: false, timeout: 240000 }, () => {
  before(async () => {
    for (const url of [web, `${api}/session`]) {
      let response;
      try { response = await fetch(url, { signal: AbortSignal.timeout(10000) }); }
      catch (error) { throw new Error(`Required local server is unavailable (${url}): ${error.message}. No server or dependency was installed.`); }
      assert(response.ok, `Required local server returned ${response.status}: ${url}`);
    }
    console.log(JSON.stringify({ mode: ux ? "baseline+ux" : "baseline", web, api, customerDb, escrowDb, channel, artifacts }));
    try { browser = await chromium.launch({ headless: true, channel }); }
    catch (error) { throw new Error(`Cannot launch installed browser channel '${channel}'. No browser download was attempted. ${error.message}`); }
    seller = await context({ width: 1440, height: 1000 });
    buyer = await context({ width: 390, height: 844 });
    sellerPage = await seller.newPage();
    buyerPage = await buyer.newPage();
  });

  after(async () => {
    if (browser) {
      for (const [name, page] of [["seller", sellerPage], ["buyer", buyerPage]]) {
        if (page && !page.isClosed()) await page.screenshot({ path: path.join(artifacts, `${name}-final.png`), fullPage: true, animations: "disabled", caret: "initial" }).catch(() => {});
      }
      await Promise.all(contexts.map(value => value.close()));
      await browser.close();
    }
    writeFileSync(path.join(artifacts, "result.json"), JSON.stringify({ txId, status: completed?.status, browserErrors, web, api, customerDb, escrowDb, channel, ux }, null, 2));
  });

  it("seller signup opens the authenticated transaction list", async () => {
    await sellerPage.goto(`${web}/account?next=%2Ftransactions`);
    await capture(sellerPage, "account-before-signup");
    await signupOnCurrentPage(sellerPage, "seller");
    await sellerPage.waitForURL(url => url.pathname === "/transactions");
    await sellerPage.getByRole("button", { name: "새 거래 등록", exact: true }).waitFor();
    assert.equal((await session(seller)).user.email, emails.seller);
  });

  it("seller registration saves the agreed terms and creates a private invitation", async () => {
    await sellerPage.getByRole("button", { name: "새 거래 등록", exact: true }).click();
    const main = sellerPage.getByRole("main");
    await main.getByLabel("상품명", { exact: true }).fill(title);
    await main.getByLabel(/^상품 설명(?: \(선택\))?$/).fill(description);
    await main.getByLabel("거래 금액 (원)", { exact: true }).fill("125000");
    await capture(sellerPage, "seller-registration");
    await sellerPage.getByRole("button", { name: "거래 등록하기", exact: true }).click();
    const invitation = main.getByLabel("거래 초대 링크", { exact: true });
    await invitation.waitFor();
    const url = new URL(await invitation.inputValue(), web);
    assert.equal(url.pathname, "/join");
    assert(url.searchParams.get("token"));
    invitePath = `${url.pathname}${url.search}`;
    txId = new URL(sellerPage.url()).searchParams.get("tx");
    assert(txId, "Created transaction must be addressable by URL.");
    const value = await transaction(seller);
    assert.deepEqual([value.title, value.description, value.amount, value.status], [title, description, 125000, "WAITING_BUYER"]);
  });

  it("a guest invitation sends login back to the same invitation", async () => {
    await buyerPage.goto(`${web}${invitePath}`);
    await buyerPage.getByRole("heading", { name: title, exact: true }).waitFor();
    await capture(buyerPage, "guest-invitation-mobile");
    await buyerPage.getByRole("link", { name: "로그인하고 거래 참여하기" }).click();
    await buyerPage.waitForURL(url => url.pathname === "/account");
    assert.equal(new URL(buyerPage.url()).searchParams.get("next"), invitePath);
    await signupOnCurrentPage(buyerPage, "buyer");
    await buyerPage.waitForURL(url => `${url.pathname}${url.search}` === invitePath);
    await buyerPage.getByRole("main").getByLabel("받는 분", { exact: true }).waitFor();
  });

  it("double-tapping invitation acceptance stores one buyer and the entered address", async () => {
    await fillRecipient(buyerPage);
    await capture(buyerPage, "buyer-recipient-mobile");
    const requests = [];
    const captureRequest = request => { if (request.method() === "POST" && /\/invitations\/[^/]+\/join$/.test(new URL(request.url()).pathname)) requests.push(request.url()); };
    buyerPage.on("request", captureRequest);
    try {
      await duplicateClick(buyerPage.getByRole("button", { name: "거래 참여하기", exact: true }));
      await buyerPage.waitForURL(url => url.pathname === "/transactions" && url.searchParams.get("tx") === txId);
      const value = await waitStatus(buyer, "WAITING_DEPOSIT");
      assert.equal(value.buyer.name, "회귀 구매자");
      assert.deepEqual(value.recipient, { name: address.name, phone: address.phone, postal_code: address.postal, address: address.street, address_detail: address.detail });
      assert.equal(requests.length, 1, "One UI acceptance must make one mutation request.");
    } finally { buyerPage.off("request", captureRequest); }
  });

  it("a buyer cannot submit seller-only shipment actions", async () => {
    const response = await post(buyer, `/transactions/${txId}/waybill`, { carrier: "CJ대한통운", waybill_no: "123456789012" });
    assert.equal(response.status(), 403);
    assert.equal(await buyerPage.getByRole("main").getByLabel("운송장 번호", { exact: true }).count(), 0);
  });

  it("test deposit makes the transaction ready for seller shipment", async () => {
    await buyerPage.getByRole("button", { name: "테스트 입금하기", exact: true }).click();
    const value = await waitStatus(buyer, "DEPOSIT_CONFIRMED");
    assert(value.bank.deposit_received && value.bank.deposit_reference);
    await sellerPage.getByRole("button", { name: "운송장 등록", exact: true }).click({ timeout: 15000 });
    await sellerPage.getByRole("main").getByLabel("운송장 번호", { exact: true }).waitFor();
    await capture(sellerPage, "seller-shipment-desktop");
  });

  it("polling preserves an in-progress seller waybill and its focus", async () => {
    const input = sellerPage.getByRole("main").getByLabel("운송장 번호", { exact: true });
    const number = `${Date.now()}`;
    await input.fill(number);
    await sellerPage.waitForResponse(response => response.request().method() === "GET" && new URL(response.url()).pathname === "/api/customer/transactions", { timeout: 12000 });
    await tick(sellerPage);
    assert.equal(await input.inputValue(), number);
    assert.equal(await input.evaluate(element => document.activeElement === element), true);
  });

  it("seller shipment enables buyer purchase confirmation", async () => {
    await sellerPage.getByRole("main").getByRole("combobox").selectOption("CJ대한통운");
    await sellerPage.getByRole("button", { name: "운송장 등록하기", exact: true }).click();
    await waitStatus(seller, "WAYBILL_REGISTERED");
    await buyerPage.getByRole("button", { name: "구매확정하기", exact: true }).waitFor({ timeout: 15000 });
  });

  it("opening purchase confirmation does not transfer funds", async () => {
    await buyerPage.getByRole("button", { name: "구매확정하기", exact: true }).click();
    await buyerPage.getByRole("button", { name: "확인했으며 구매확정합니다", exact: true }).waitFor();
    await capture(buyerPage, "buyer-confirmation-mobile");
    const value = await transaction(buyer);
    assert.equal(value.status, "WAYBILL_REGISTERED");
    assert.equal(value.bank.payout_reference, null);
  });

  it("backing out of purchase confirmation preserves the transaction", async () => {
    await buyerPage.getByRole("button", { name: "돌아가기", exact: true }).click();
    assert.equal(await buyerPage.getByRole("button", { name: "확인했으며 구매확정합니다", exact: true }).count(), 0);
    assert.equal((await transaction(buyer)).status, "WAYBILL_REGISTERED");
    if (ux) assert.equal(await buyerPage.getByRole("button", { name: "구매확정하기", exact: true }).evaluate(element => document.activeElement === element), true, "Closing confirmation should restore trigger focus.");
  });

  it("explicit confirmation and repeated requests produce one payout", async () => {
    await buyerPage.getByRole("button", { name: "구매확정하기", exact: true }).click();
    await duplicateClick(buyerPage.getByRole("button", { name: "확인했으며 구매확정합니다", exact: true }));
    completed = await waitStatus(buyer, "COMPLETED");
    assert(completed.bank.payout_reference);
    assert.equal(completed.bank.refund_reference, null);
    const response = await post(buyer, `/transactions/${txId}/confirm`);
    assert.equal(response.status(), 200);
    const replayed = await response.json();
    assert.equal(replayed.bank.payout_reference, completed.bank.payout_reference);
    assert.equal(replayed.events.filter(event => event.kind === "COMPLETED").length, 1);
  });

  it("refresh preserves completed transaction state for both participants", async () => {
    for (const [page, client] of [[sellerPage, seller], [buyerPage, buyer]]) {
      await page.reload();
      await page.getByRole("heading", { name: title, exact: true }).waitFor();
      assert.equal((await transaction(client)).bank.payout_reference, completed.bank.payout_reference);
    }
    if (ux) {
      const button = buyerPage.getByRole("button", { name: "구매확정하기", exact: true });
      assert.equal(await button.count(), 0, "Completed transactions must not retain a stale confirmation action.");
    }
  });

  it("a guest cannot read the participants' transaction", async () => {
    const guest = await context({ width: 390, height: 844 });
    const response = await guest.request.get(`${api}/transactions/${txId}`);
    assert.equal(response.status(), 401);
  });

  it("logout in another tab clears participant data without a page refresh", async () => {
    const tab = await seller.newPage();
    await tab.goto(`${web}/transactions?tx=${encodeURIComponent(txId)}`);
    await tab.getByRole("heading", { name: title, exact: true }).waitFor();
    await logout(sellerPage);
    await tab.getByRole("link", { name: "로그인 / 회원가입", exact: true }).waitFor({ timeout: 15000 });
    assert.equal(await tab.getByText(address.street, { exact: false }).count(), 0);
    await tab.close();
  });

  it("buyer login after logout restores access to the persisted transaction", async () => {
    await logout(buyerPage);
    assert.equal((await buyer.request.get(`${api}/transactions/${txId}`)).status(), 401);
    const main = buyerPage.getByRole("main");
    await main.getByLabel("이메일", { exact: true }).fill(emails.buyer);
    await main.getByLabel("비밀번호", { exact: true }).fill(password);
    await main.locator("form").getByRole("button", { name: "로그인", exact: true }).click();
    await buyerPage.waitForURL(url => url.pathname === "/transactions");
    await buyerPage.locator("a,button").filter({ hasText: title }).first().click();
    await buyerPage.getByRole("heading", { name: title, exact: true }).waitFor();
    assert.equal((await transaction(buyer)).bank.payout_reference, completed.bank.payout_reference);
  });

  it("back and forward restore list query, filter, scroll and row focus", { skip: !ux, terminalCheck: true }, async () => {
    // Extra rows make scroll restoration observable; all data stays in the disposable DB.
    const fixtures = [];
    for (let index = 0; index < 10; index++) {
      const matching = index !== 9;
      const response = await post(buyer, "/transactions", {
        title: matching ? `목록 복원 ${runId} ${index}` : "검색에서 제외할 테스트 거래",
        description: "목록 탐색 회귀용", amount: 1000,
      });
      assert.equal(response.status(), 201);
      const fixture = await response.json();
      fixtures.push(fixture);
      if (index !== 8) assert.equal((await post(buyer, `/transactions/${fixture.id}/cancel`)).status(), 200);
    }
    await buyerPage.goto(`${web}/transactions`);
    const main = buyerPage.getByRole("main");
    const search = main.getByRole("searchbox");
    const completedFilter = main.getByRole("button", { name: "완료", exact: true });
    await completedFilter.click();
    await search.fill(runId);
    const row = buyerPage.locator(`#transaction-${txId}`);
    await row.waitFor();
    assert.equal(await main.locator(`#transaction-${fixtures[8].id}`).count(), 0, "Completed filter excludes the matching ongoing transaction.");
    assert.equal(await main.locator(`#transaction-${fixtures[9].id}`).count(), 0, "Search excludes a completed transaction with a different title.");
    await row.scrollIntoViewIfNeeded();
    await row.focus();
    const scrollY = await buyerPage.evaluate(() => scrollY);
    assert(scrollY > 100, "Fixtures must create a meaningful scroll position.");
    await row.click();
    await buyerPage.waitForURL(url => url.searchParams.get("tx") === txId);
    await buyerPage.getByRole("heading", { name: title, exact: true }).waitFor();
    for (let visit = 0; visit < 2; visit++) {
      await buyerPage.goBack();
      await buyerPage.waitForURL(url => url.pathname === "/transactions" && !url.searchParams.has("tx"));
      try {
        await buyerPage.waitForFunction(({ id, top }) => document.activeElement?.id === id && Math.abs(window.scrollY - top) <= 4, { id: `transaction-${txId}`, top: scrollY });
      } catch (error) {
        console.error("History restoration diagnostic", { visit, expectedFocus: `transaction-${txId}`, expectedScrollY: scrollY, ...await buyerPage.evaluate(() => ({ actualFocus: document.activeElement?.outerHTML.slice(0, 350), actualScrollY: window.scrollY, savedList: history.state?.escrowList })) });
        throw error;
      }
      assert.equal(await search.inputValue(), runId);
      assert.equal(await completedFilter.getAttribute("aria-pressed"), "true");
      if (visit === 0) {
        await buyerPage.goForward();
        await buyerPage.waitForURL(url => url.searchParams.get("tx") === txId);
        const heading = buyerPage.getByRole("heading", { name: title, exact: true });
        await heading.waitFor();
        await buyerPage.waitForFunction(() => document.activeElement?.tagName === "H1");
        assert.equal(await search.count(), 0, "Forward returns to transaction detail.");
      }
    }
  });

  it("customer pages render explicit light and dark themes without viewport overflow", { skip: !ux, terminalCheck: true }, async () => {
    const guest = await context({ width: 390, height: 844 });
    const guestPage = await guest.newPage();
    const themeColors = {};
    for (const scheme of ["light", "dark"]) {
      for (const width of [320, 375, 390, 430, 768, 1440]) {
        for (const route of ["/", "/account", "/join?token=not-an-invitation", `/transactions?tx=${txId}`]) {
          const page = route.startsWith("/transactions") ? buyerPage : guestPage;
          await page.setViewportSize({ width, height: 844 });
          await page.goto(`${web}${route}`);
          await page.getByRole("main").waitFor();
          // Customer default is dark; OS emulation alone does not select a theme.
          await page.evaluate(theme => {
            document.documentElement.dataset.theme = theme;
            localStorage.setItem("color-scheme", theme);
          }, scheme);
          await tick(page);
          assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), scheme);
          assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, `${route} overflows at ${width}px (${scheme}).`);
          if (width === 390 && route === "/account") themeColors[scheme] = await page.getByRole("main").evaluate(element => getComputedStyle(element).color);
        }
      }
    }
    assert.notEqual(themeColors.light, themeColors.dark, "Theme selection must change rendered foreground colors.");
    await guestPage.close();
  });

  it("customer flow has no uncaught exceptions or hydration errors", () => {
    assert.deepEqual(browserErrors, []);
  });
});
