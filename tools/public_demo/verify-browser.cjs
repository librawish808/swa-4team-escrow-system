/* Public-demo smoke: creates only unique synthetic accounts and one mock transaction. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH);
const base = process.env.PUBLIC_DEMO_URL;
assert(/^https:\/\/[a-z0-9-]+\.trycloudflare\.com$/.test(base), 'Expected the explicitly deployed Quick Tunnel origin');
const artifacts = process.env.PUBLIC_DEMO_ARTIFACT_DIR;
assert(artifacts && fs.statSync(artifacts).isDirectory());
const run = crypto.randomBytes(6).toString('hex');
const password = `Demo-${crypto.randomBytes(14).toString('base64url')}!`;
const title = `공개 데모 검증 상품 ${run}`;
const checks = {};
let browser;
const errors = [];
async function session(context) {
  const r = await context.request.get(`${base}/api/customer/session`);
  assert.equal(r.status(), 200);
  return r.json();
}
async function post(context, route, body={}) {
  const s = await session(context);
  return context.request.post(`${base}/api/customer${route}`, {data:body,headers:{Origin:base,'X-CSRF-Token':s.csrf_token}});
}
async function signup(page, name) {
  await page.getByRole('button',{name:'회원가입',exact:true}).click();
  const main = page.getByRole('main');
  await main.getByLabel('이름',{exact:true}).fill(`데모 ${name}`);
  await main.getByLabel('이메일',{exact:true}).fill(`${name}-${run}@example.com`);
  await main.getByLabel('비밀번호',{exact:true}).fill(password);
  await page.getByRole('button',{name:'회원가입하고 시작하기',exact:true}).click();
}
(async()=>{
  browser=await chromium.launch({channel:'chrome',headless:true});
  const seller=await browser.newContext({viewport:{width:1280,height:900},colorScheme:'light'});
  const buyer=await browser.newContext({viewport:{width:390,height:844},colorScheme:'dark'});
  const guest=await browser.newContext();
  for(const c of [seller,buyer,guest]) {
    c.setDefaultTimeout(20000);c.setDefaultNavigationTimeout(30000);
    c.on('page',p=>p.on('pageerror',e=>errors.push(e.message)));
  }
  const sp=await seller.newPage(),bp=await buyer.newPage();
  assert.equal((await sp.goto(base)).status(),200);
  await sp.getByText('공개 데모 · 실제 결제·송금·배송은 발생하지 않습니다. 가상의 계정·배송 정보를 사용해 주세요.',{exact:true}).waitFor();
  await sp.screenshot({path:path.join(artifacts,'home-desktop.png'),fullPage:true});
  await bp.goto(base);
  await bp.screenshot({path:path.join(artifacts,'home-mobile-dark.png'),fullPage:true});
  for(const p of [sp,bp])assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  checks.https_home_notice_and_mobile_layout=true;
  for(const route of ['/api/demo/qas-01','/api/demo/qas-01/stress','/api/transactions','/api/qas-03/scenarios']) {
    const r=await guest.request.post(base+route);assert.equal(r.status(),404);
  }
  checks.technical_routes_blocked=true;
  assert.equal((await guest.request.get(base+'/api/customer/transactions')).status(),401);
  const cookieResponse=await guest.request.get(base+'/api/customer/session');
  const cookie=(await guest.cookies()).find(c=>c.name==='escrow_customer_session');
  assert(cookie && cookie.secure && cookie.httpOnly && cookie.sameSite==='Lax');
  const token=(await cookieResponse.json()).csrf_token;
  assert.equal((await guest.request.post(base+'/api/customer/auth/signup',{data:{}})).status(),403);
  assert.equal((await guest.request.post(base+'/api/customer/auth/signup',{data:{},headers:{Origin:'https://evil.example.com','X-CSRF-Token':token}})).status(),403);
  checks.secure_cookie_guest_denial_csrf_and_origin=true;
  await sp.goto(base+'/account?next=%2Ftransactions');await signup(sp,'seller');
  await sp.waitForURL(u=>u.pathname==='/transactions');
  checks.seller_signup_via_browser=true;
  await sp.getByRole('button',{name:'새 거래 등록',exact:true}).click();
  await sp.getByRole('main').getByLabel('상품명',{exact:true}).fill(title);
  await sp.getByRole('main').getByLabel(/^상품 설명(?: \(선택\))?$/).fill('공개 배포 검증용 가상 상품이며 실제 거래가 아닙니다.');
  await sp.getByRole('main').getByLabel('거래 금액 (원)',{exact:true}).fill('125000');
  await sp.getByRole('button',{name:'거래 등록하기',exact:true}).click();
  const invite=sp.getByRole('main').getByLabel('거래 초대 링크',{exact:true});await invite.waitFor();
  const inviteUrl=new URL(await invite.inputValue(),base);assert.equal(inviteUrl.origin,base);
  const id=new URL(sp.url()).searchParams.get('tx');assert(id);
  await bp.goto(inviteUrl.href);
  await bp.getByRole('heading',{name:title,exact:true}).waitFor();
  await bp.getByRole('link',{name:'로그인하고 거래 참여하기'}).click();
  await bp.waitForURL(u=>u.pathname==='/account');await signup(bp,'buyer');
  await bp.waitForURL(u=>u.pathname==='/join');
  const main=bp.getByRole('main');
  for(const [label,value] of [['받는 분','가상 구매자'],['휴대전화','01012345678'],['우편번호','12345'],['주소','테스트시 테스트로 10'],['상세 주소 (선택)','가상 101호']])await main.getByLabel(label,{exact:true}).fill(value);
  await bp.getByRole('button',{name:'거래 참여하기',exact:true}).click();
  await bp.waitForURL(u=>u.pathname==='/transactions' && u.searchParams.get('tx')===id);
  checks.invitation_buyer_signup_and_join_via_mobile=true;
  assert.equal((await post(buyer,`/transactions/${id}/waybill`,{carrier:'CJ대한통운',waybill_no:'123456789012'})).status(),403);
  await bp.getByRole('button',{name:'입금 확인하기',exact:true}).click();
  await sp.getByRole('button',{name:'운송장 등록',exact:true}).click();
  await sp.getByRole('main').getByRole('combobox').selectOption('CJ대한통운');
  await sp.getByRole('main').getByLabel('운송장 번호',{exact:true}).fill(String(Date.now()));
  await sp.getByRole('button',{name:'운송장 등록하기',exact:true}).click();
  await bp.getByRole('button',{name:'구매확정하기',exact:true}).click();
  await bp.getByRole('button',{name:'확인했으며 구매확정합니다',exact:true}).click();
  await bp.getByRole('button',{name:'확인했으며 구매확정합니다',exact:true}).waitFor({state:'hidden'});
  const repeated=await post(buyer,`/transactions/${id}/confirm`);assert.equal(repeated.status(),200);
  const done=await repeated.json();assert.equal(done.status,'COMPLETED');
  assert.equal(done.events.filter(e=>e.kind==='COMPLETED').length,1);assert(done.bank.payout_reference);
  checks.mock_deposit_shipment_confirmation_and_idempotency=true;
  const strangerRead=await guest.request.get(base+`/api/customer/transactions/${id}`);assert.equal(strangerRead.status(),401);
  await bp.reload();await bp.getByRole('heading',{name:title,exact:true}).waitFor();
  assert.equal((await (await buyer.request.get(base+`/api/customer/transactions/${id}`)).json()).status,'COMPLETED');
  await bp.screenshot({path:path.join(artifacts,'completed-mobile-dark.png'),fullPage:true});
  checks.refresh_persistence=true;
  await sp.goto(base+'/demo/qas-01');await sp.waitForURL(u=>u.pathname==='/');
  checks.technical_page_redirect=true;
  assert.deepEqual(errors,[]);checks.no_browser_exceptions=true;
  const state=await seller.storageState();
  fs.writeFileSync('/tmp/escrow-public-demo-verification-session.json',JSON.stringify({base,id,storage:state}),{mode:0o600});
  const report={url:base,at:new Date().toISOString(),checks,synthetic_accounts:2,synthetic_transactions:1,transaction_id:id,final_status:done.status};
  fs.writeFileSync(path.join(artifacts,'browser-verification.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify(report,null,2));
})().catch(e=>{console.error(e.stack);process.exitCode=1}).finally(async()=>{if(browser)await browser.close()});
