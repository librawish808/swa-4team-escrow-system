#!/usr/bin/env node
/* eslint-disable @typescript-eslint/no-require-imports -- Existing external Playwright contract. */
"use strict";
const assert = require("node:assert/strict");
const { before, after, describe, it } = require("node:test");
const path = require("node:path");
const modulePath = process.env.PLAYWRIGHT_MODULE_PATH;
assert(modulePath && path.isAbsolute(modulePath), "Set PLAYWRIGHT_MODULE_PATH to an existing Playwright module; no installation is attempted.");
const { chromium } = require(modulePath);
const web = new URL(process.env.CUSTOMER_WEB_BASE_URL || "http://127.0.0.1:3000");
assert(["http:", "https:"].includes(web.protocol) && ["127.0.0.1", "localhost", "[::1]"].includes(web.hostname), "Use a local test frontend.");
const user = { id: "motion-buyer", name: "모션 구매자", email: "motion@example.com" };
const errors = [];
const contexts = [];
let browser;
function deferred() { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; }
function transaction(index, status) {
  return { id: `motion-${index}`, title: `모션 검증 헤드폰 ${index}`, description: "브라우저 모션 회귀용 응답", amount: 100000, status, role: "buyer", seller: { id: "motion-seller", name: "모션 판매자" }, buyer: user, created_at: "2026-11-30T00:00:00Z", updated_at: "2026-11-30T00:00:00Z", invite_path: null, recipient: null, carrier: "테스트 택배", waybill_no: "123456789012", events: [], bank: { mode: "test", deposit_received: true, deposit_reference: "motion-deposit", payout_reference: status === "COMPLETED" ? "motion-payout" : null, refund_reference: null }, available_actions: status === "WAYBILL_REGISTERED" ? ["confirm_purchase"] : [] };
}
async function fixture({ authenticated = true, reducedMotion = "no-preference", width = 390, count = 1 } = {}) {
  const context = await browser.newContext({ viewport: { width, height: 844 }, reducedMotion });
  contexts.push(context);
  const model = { status: "WAYBILL_REGISTERED", reads: 0, authCalls: 0, confirms: 0, authStarted: deferred(), authRelease: deferred(), confirmStarted: deferred(), confirmRelease: deferred() };
  // Every customer request is intercepted: these tests cannot write to a backend.
  await context.route("**/api/customer/**", async route => {
    const request = route.request();
    const endpoint = new URL(request.url()).pathname.replace("/api/customer", "");
    let data, status = 200;
    if (endpoint === "/session") data = { user: authenticated ? user : null, csrf_token: "motion-test-csrf" };
    else if (endpoint === "/transactions" && request.method() === "GET") { model.reads++; data = { transactions: Array.from({ length: count }, (_, i) => transaction(i, model.status)) }; }
    else if (endpoint === "/auth/login") { model.authCalls++; model.authStarted.resolve(); await model.authRelease.promise; status = 401; data = { detail: "로그인 정보를 확인해 주세요." }; }
    else if (endpoint === "/transactions/motion-0/confirm") { model.confirms++; model.confirmStarted.resolve(); await model.confirmRelease.promise; model.status = "PAYOUT_PROCESSING"; data = transaction(0, model.status); }
    else { status = 501; data = { detail: `Unexpected test request: ${request.method()} ${endpoint}` }; errors.push(data.detail); }
    await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
  });
  const page = await context.newPage(); page.setDefaultTimeout(10000);
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => { if (message.type() === "error" && /hydrat/i.test(message.text())) errors.push(message.text()); });
  return { context, page, model };
}
async function finish(locator) { await locator.evaluate(el => Promise.all(el.getAnimations({ subtree: true }).filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished.catch(() => {})))); }
async function nextPoll(page) { await page.waitForResponse(response => response.request().method() === "GET" && new URL(response.url()).pathname === "/api/customer/transactions"); await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))); }

describe("customer motion and stable interaction", { concurrency: false, timeout: 120000 }, () => {
  before(async () => { browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_BROWSER_CHANNEL || "chrome", headless: true }); });
  after(async () => { for (const context of contexts) await context.close(); await browser?.close(); });

  it("rapid account switches preserve existing fields and passwords", async () => {
    const { page } = await fixture({ authenticated: false }); await page.goto(new URL("/account", web).href);
    const email = page.getByLabel("이메일", { exact: true }); const password = page.getByLabel("비밀번호", { exact: true });
    await email.fill("retained@example.com"); await password.fill("Retained-password!");
    await password.evaluate(el => { el.dataset.retained = "yes"; });
    for (let i = 0; i < 3; i++) { await page.getByRole("button", { name: "회원가입", exact: true }).click(); await page.getByRole("button", { name: "로그인", exact: true }).first().click(); }
    assert.equal(await email.inputValue(), "retained@example.com"); assert.equal(await password.inputValue(), "Retained-password!");
    assert.equal(await password.getAttribute("data-retained"), "yes", "Password DOM must not remount.");
    await password.focus(); await password.evaluate(el => el.setSelectionRange(2, 6));
    await finish(page.getByRole("main"));
    assert.deepEqual(await password.evaluate(el => [el.selectionStart, el.selectionEnd, document.activeElement === el]), [2, 6, true]);
  });

  it("press feedback keeps the touch target fixed", async () => {
    const { page } = await fixture({ authenticated: false, width: 1440 }); await page.goto(new URL("/account", web).href);
    const button = page.getByRole("button", { name: "회원가입", exact: true }); const before = await button.boundingBox();
    await page.mouse.move(before.x + before.width / 2, before.y + before.height / 2); await page.mouse.down();
    const pressed = await button.boundingBox(); await page.mouse.up();
    assert.deepEqual(pressed, before); assert(before.height >= 48);
  });

  it("pending feedback preserves button width, blocks duplicate posts and retains inputs on error", async () => {
    const { page, model } = await fixture({ authenticated: false }); await page.goto(new URL("/account", web).href);
    await page.getByLabel("이메일", { exact: true }).fill("retained@example.com"); await page.getByLabel("비밀번호", { exact: true }).fill("Retained-password!");
    const button = page.locator("form").getByRole("button", { name: "로그인", exact: true }); const before = await button.boundingBox();
    await button.evaluate(el => { el.click(); el.click(); }); await model.authStarted.promise;
    const pending = page.getByRole("button", { name: "확인 중…", exact: true }); await pending.waitFor();
    assert.equal(await pending.isDisabled(), true); assert.equal(await pending.getAttribute("aria-busy"), "true");
    assert.equal((await pending.boundingBox()).width, before.width); assert.equal(model.authCalls, 1);
    model.authRelease.resolve(); await page.getByRole("alert").filter({ hasText: "로그인 정보를 확인해 주세요." }).waitFor();
    assert.equal(await page.getByLabel("이메일", { exact: true }).inputValue(), "retained@example.com");
  });

  it("mobile menu can close immediately and restores trigger focus", async () => {
    const { page } = await fixture({ authenticated: false }); await page.goto(web.href);
    for (let i = 0; i < 3; i++) {
      await page.getByRole("button", { name: "메뉴 열기", exact: true }).click();
      assert.equal(await page.getByRole("navigation", { name: "주 메뉴" }).isVisible(), true);
      await page.keyboard.press("Escape");
      assert.equal(await page.getByRole("navigation", { name: "주 메뉴" }).isVisible(), false);
      assert.equal(await page.getByRole("button", { name: "메뉴 열기", exact: true }).evaluate(el => document.activeElement === el), true);
    }
  });

  it("server status changes animate once, same-state polls do not replay, and confirmation is immediate", async () => {
    const { page, model } = await fixture(); await page.goto(new URL("/transactions?tx=motion-0", web).href);
    await page.getByRole("heading", { name: "모션 검증 헤드폰 0", exact: true }).waitFor();
    const live = page.locator("main [data-state][aria-live=polite]"); await finish(live);
    await page.evaluate(() => { window.motionStarts = []; document.addEventListener("animationstart", e => { if (e.target.closest('[data-state][aria-live="polite"]')) window.motionStarts.push(e.animationName); }); });
    for (let i = 0; i < 2; i++) {
      await page.getByRole("button", { name: "구매확정하기", exact: true }).click(); const consent = page.getByRole("region", { name: "상품을 확인하셨나요?" });
      assert.equal(await consent.evaluate(el => document.activeElement === el), true); assert.equal(model.confirms, 0);
      await page.getByRole("button", { name: "돌아가기", exact: true }).click();
      assert.equal(await page.getByRole("button", { name: "구매확정하기", exact: true }).evaluate(el => document.activeElement === el), true);
    }
    const fixed = page.locator("[data-task-actions]");
    assert(await fixed.evaluate(el => { for (let p = el.parentElement; p; p = p.parentElement) if (getComputedStyle(p).transform !== "none") return false; return true; }), "Fixed actions must have no transformed ancestors.");
    await page.getByRole("button", { name: "구매확정하기", exact: true }).click();
    await page.getByRole("button", { name: "확인했으며 구매확정합니다", exact: true }).evaluate(el => { el.click(); el.click(); }); await model.confirmStarted.promise;
    assert.equal(model.confirms, 1); assert.equal(await page.getByRole("button", { name: "처리 중…", exact: true }).isDisabled(), true);
    assert.equal(await live.getAttribute("data-state"), "WAYBILL_REGISTERED"); model.confirmRelease.resolve();
    await page.waitForFunction(() => document.querySelector('[aria-live="polite"][data-state="PAYOUT_PROCESSING"]'));
    await finish(live); const started = await page.evaluate(() => window.motionStarts.length); assert(started >= 1, "A genuine server change must animate.");
    await nextPoll(page); assert.equal(await page.evaluate(() => window.motionStarts.length), started, "Same status must not replay.");
    assert.equal(await live.getAttribute("data-state"), "PAYOUT_PROCESSING");
    model.status = "COMPLETED";
    await page.waitForFunction(() => document.querySelector('[aria-live="polite"][data-state="COMPLETED"]'));
    await finish(live); const completedStarts = await page.evaluate(() => window.motionStarts); assert(completedStarts.includes("customer-check"));
    await nextPoll(page); assert.equal(await page.evaluate(() => window.motionStarts.length), completedStarts.length);
    assert.equal(await page.getByRole("button", { name: "구매확정하기", exact: true }).count(), 0);
  });

  it("normal-motion history restores filter, search, scroll and row focus without list entry motion", async () => {
    const { page } = await fixture({ count: 20 }); await page.goto(new URL("/transactions", web).href);
    const search = page.getByRole("searchbox"); await search.fill("헤드폰"); await page.getByRole("button", { name: "진행 중", exact: true }).click();
    const row = page.locator("#transaction-motion-19"); await row.scrollIntoViewIfNeeded(); await row.focus(); const top = await page.evaluate(() => scrollY); assert(top > 100);
    await row.click(); await page.getByRole("heading", { name: "모션 검증 헤드폰 19", exact: true }).waitFor(); await page.goBack();
    await page.waitForFunction(y => document.activeElement?.id === "transaction-motion-19" && Math.abs(scrollY - y) <= 4, top);
    assert.equal(await search.inputValue(), "헤드폰"); assert.equal(await page.getByRole("button", { name: "진행 중", exact: true }).getAttribute("aria-pressed"), "true");
    assert.equal(await row.evaluate(el => el.getAnimations({ subtree: true }).filter(a => a instanceof CSSAnimation).length), 0);
    await search.focus(); await nextPoll(page); assert.equal(await search.evaluate(el => document.activeElement === el), true);
  });

  it("reduced motion keeps pending feedback and navigation usable without animations", async () => {
    const { page, model } = await fixture({ authenticated: false, reducedMotion: "reduce" }); await page.goto(new URL("/account", web).href);
    await page.getByRole("button", { name: "회원가입", exact: true }).click(); await page.getByRole("button", { name: "로그인", exact: true }).first().click();
    await page.getByLabel("이메일", { exact: true }).fill("motion@example.com"); await page.getByLabel("비밀번호", { exact: true }).fill("Motion-password!");
    await page.locator("form").getByRole("button", { name: "로그인", exact: true }).click(); await model.authStarted.promise;
    await page.getByRole("button", { name: "확인 중…", exact: true }).waitFor();
    assert.equal(await page.evaluate(() => document.getAnimations().filter(a => a.playState === "running").length), 0);
    model.authRelease.resolve(); await page.getByRole("alert").waitFor();
    await page.getByRole("button", { name: "메뉴 열기", exact: true }).click(); assert.equal(await page.evaluate(() => document.getAnimations().length), 0); await page.keyboard.press("Escape");
  });

  it("has no uncaught browser errors or unhandled mock endpoints", () => { assert.deepEqual(errors, []); });
});
