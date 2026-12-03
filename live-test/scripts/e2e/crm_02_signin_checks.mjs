// Test 1b-1f: authenticator sign-in of the new account, wrong password, wrong code, an e-mailed-code session
// (mfa=false: the CRM must say it cannot approve), reload keeps the session, log out in one tab and a 401 in
// another (the CRM must return to the login screen), and the server-side end of the session.
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, API, log, loadState, sleep, writeJson,
  saveSession, signInUI, openLogin, fillStable, freshTotp, latestCode } from "./crm_lib.mjs";

const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 400)); };
const st = loadState();
await launch();

// ---------- A. e2esales2 signs in with the authenticator it just enrolled
const ctxA = await newContext("e2esales2-totp", { session: "e2esales2" });
const pA = await ctxA.newPage();
const recA = record(pA, ctxA);
try {
  recA.screen = "login-totp";
  const r = await signInUI(pA, "e2esales2", { method: "totp" });
  step("e2esales2 signs in with the new authenticator", r.ok, r);
  await settle(pA, { maxMs: 30000 });
  await sleep(1500);
  const notice = await pA.getByText("Signed in with an email code").isVisible().catch(() => false);
  step("authenticator session: no e-mail-code notice", !notice);
  await shot(pA, "02_A_home_totp");
  const mfaCall = recA.calls.find((c) => c.path.startsWith("/v1/auth/mfa/totp"));
  step("token answer says mfa=true", mfaCall?.body?.mfa === true, { mfa: mfaCall?.body?.mfa, amr: mfaCall?.body?.amr });

  // reload keeps the session (refresh cookie through the :3100 proxy)
  recA.screen = "reload";
  await pA.reload({ waitUntil: "domcontentloaded" });
  await settle(pA, { maxMs: 30000 });
  await sleep(1000);
  const refresh = recA.calls.filter((c) => c.screen === "reload" && c.path === "/v1/auth/refresh");
  const stillIn = !pA.url().includes("/login");
  step("reload keeps the session (POST /v1/auth/refresh through :3100)", stillIn && refresh.some((c) => c.status === 200), { url: pA.url(), refresh: refresh.map((c) => c.status), mfaAfterRefresh: refresh.at(-1)?.body?.mfa });
  const notice2 = await pA.getByText("Signed in with an email code").isVisible().catch(() => false);
  step("after reload the authenticator session is still mfa (no e-mail-code notice)", !notice2);
  const cookies = await ctxA.cookies(`${CRM}/v1/auth/refresh`); // the cookie is scoped to /v1/auth
  const kx = cookies.find((c) => c.name === "kx_refresh");
  step("refresh cookie attributes", Boolean(kx), kx ? { path: kx.path, httpOnly: kx.httpOnly, sameSite: kx.sameSite, secure: kx.secure, domain: kx.domain, expiresInHours: Math.round((kx.expires - Date.now() / 1000) / 3600) } : {});
  await saveSession(ctxA);
} catch (e) { step("A error", false, { error: String(e).slice(0, 400) }); await shot(pA, "02_A_error").catch(() => {}); }

// ---------- B. e2esales: wrong password, wrong authenticator code, then an e-mailed-code session
const ctxB = await newContext("e2esales-emailcode", { session: "e2esales-emailcode" });
const pB = await ctxB.newPage();
const recB = record(pB, ctxB);
try {
  recB.screen = "wrong-password";
  await openLogin(pB);
  await fillStable(pB.locator('input[type="email"]'), st.e2esales.email);
  await fillStable(pB.locator('input[type="password"]'), "Wrong-Password-123!");
  await pB.getByRole("button", { name: "Continue" }).click();
  await sleep(2500);
  const msgWrong = (await pB.locator("main p.text-sm.font-medium").allInnerTexts()).join(" | ");
  const loginCall = recB.calls.find((c) => c.path === "/v1/auth/login");
  step("wrong password: refused with a message on the form", Boolean(msgWrong) && loginCall?.status >= 400, { status: loginCall?.status, message: msgWrong });
  await shot(pB, "02_B_wrong_password");

  recB.screen = "wrong-code";
  await fillStable(pB.locator('input[type="password"]'), st.e2esales.password);
  await pB.getByRole("button", { name: "Continue" }).click();
  await pB.getByText("How do you want to get your code?").waitFor({ timeout: 20000 });
  const choiceButtons = await pB.locator("main button").allInnerTexts();
  const choiceHint = await pB.locator("main p.text-xs").allInnerTexts();
  step("enrolled user: both code ways offered, with the e-mail warning", choiceButtons.some((b) => /Authenticator/.test(b)) && choiceButtons.some((b) => /email/.test(b)), { buttons: choiceButtons, hint: choiceHint });
  await shot(pB, "02_B_choose");
  await pB.getByRole("button", { name: "Authenticator app" }).click();
  const good = await freshTotp("e2esales", st.e2esales.totp_secret); // a valid code exists; send a different one
  const wrong = String((Number(good) + 500000) % 1000000).padStart(6, "0");
  await pB.locator('input[autocomplete="one-time-code"]').fill(wrong);
  await pB.getByRole("button", { name: "Log in" }).click();
  await sleep(2500);
  const msgCode = (await pB.locator("main p.text-sm.font-medium").allInnerTexts()).join(" | ");
  const codeCall = recB.calls.find((c) => c.path === "/v1/auth/mfa/totp");
  step("wrong authenticator code: refused with a message", Boolean(msgCode) && codeCall?.status >= 400, { status: codeCall?.status, message: msgCode });
  await shot(pB, "02_B_wrong_code");

  recB.screen = "email-code";
  await pB.getByRole("button", { name: "Use another way" }).click();
  const t0 = Date.now();
  await pB.getByRole("button", { name: /Send code to my email/ }).click();
  let sent = await pB.getByText("Enter the code from your email.").waitFor({ timeout: 20000 }).then(() => true).catch(() => false);
  if (!sent) {
    const m = (await pB.locator("main p.text-sm.font-medium").allInnerTexts()).join(" | ");
    step("e-mail code send", false, { message: m });
    if (/too many|try again/i.test(m)) { await sleep(65000); await pB.getByRole("button", { name: /Send code to my email/ }).click(); sent = await pB.getByText("Enter the code from your email.").waitFor({ timeout: 20000 }).then(() => true).catch(() => false); }
  }
  const warnOnCode = await pB.getByText("An emailed code can’t approve quotes").isVisible().catch(() => false);
  const mail = await latestCode("e2esales", t0);
  await pB.locator('input[autocomplete="one-time-code"]').fill(mail.code);
  await pB.getByRole("button", { name: "Log in" }).click();
  await pB.waitForURL((u) => !u.pathname.startsWith("/login"), { timeout: 20000 });
  await settle(pB, { maxMs: 30000 });
  await sleep(1500);
  const verify = recB.calls.find((c) => c.path === "/v1/auth/mfa/email/verify");
  const banner = await pB.getByText("Signed in with an email code: approvals need the authenticator app").isVisible().catch(() => false);
  step("e-mailed code session: mfa=false and the top bar warns it cannot approve", verify?.body?.mfa === false && banner && warnOnCode, { mfa: verify?.body?.mfa, banner, warnOnCodeStep: warnOnCode });
  await shot(pB, "02_B_home_emailcode");
  // the warning on a phone-sized screen
  await pB.setViewportSize({ width: 390, height: 844 });
  await sleep(800);
  const bannerMobile = await pB.getByText("Signed in with an email code").isVisible().catch(() => false);
  step("e-mailed code warning visible on a phone-sized screen", bannerMobile, { width: 390 });
  await shot(pB, "02_B_home_emailcode_mobile");
  await pB.setViewportSize({ width: 1440, height: 900 });
  recB.screen = "email-reload";
  await pB.reload({ waitUntil: "domcontentloaded" });
  await settle(pB, { maxMs: 30000 });
  await sleep(1200);
  const banner2 = await pB.getByText("Signed in with an email code").isVisible().catch(() => false);
  const ref = recB.calls.filter((c) => c.screen === "email-reload" && c.path === "/v1/auth/refresh").at(-1);
  step("after reload the e-mail-code session keeps its warning (refresh says mfa=false)", banner2 && ref?.body?.mfa === false, { mfaAfterRefresh: ref?.body?.mfa });
  await saveSession(ctxB);
} catch (e) { step("B error", false, { error: String(e).slice(0, 400) }); await shot(pB, "02_B_error").catch(() => {}); }

// ---------- C. log out in a second tab; the first tab meets a 401 and must go to the login screen
try {
  recA.screen = "tab1-pipeline";
  await pA.goto(`${CRM}/pipeline`, { waitUntil: "domcontentloaded" });
  await settle(pA, { maxMs: 30000 });
  const cookieBefore = (await ctxA.cookies(CRM)).find((c) => c.name === "kx_refresh")?.value;
  const p2 = await ctxA.newPage();
  record(p2, ctxA);
  recA.screen = "tab2-open";
  await p2.goto(`${CRM}/`, { waitUntil: "domcontentloaded" });
  await settle(p2, { maxMs: 30000 });
  await sleep(1000);
  const tab2In = !p2.url().includes("/login");
  step("second tab opens signed in (shares the refresh cookie)", tab2In, { url: p2.url() });
  recA.screen = "tab2-logout";
  // the profile button is the last button of the sidebar (md:flex-col): open it and click Log out
  await p2.locator('button[aria-haspopup="menu"]').first().click();
  await p2.getByRole("menuitem", { name: "Log out" }).click();
  await p2.waitForURL((u) => u.pathname.startsWith("/login"), { timeout: 20000 });
  const lo = ctxA._rec.calls.filter((c) => c.path === "/v1/auth/logout").at(-1);
  step("log out (profile menu) ends the session and opens /login", Boolean(lo) && lo.status === 204, { status: lo?.status, url: p2.url() });
  await shot(p2, "02_C_tab2_after_logout");
  const cookieAfter = (await ctxA.cookies(CRM)).find((c) => c.name === "kx_refresh");
  step("log out clears the refresh cookie", !cookieAfter, { cookieLeft: Boolean(cookieAfter) });
  // the old refresh token no longer works on the server
  if (cookieBefore) {
    const rr = await fetch(`${API}/v1/auth/refresh`, { method: "POST", headers: { cookie: `kx_refresh=${cookieBefore}`, origin: CRM } });
    step("the refresh token from before the log-out is refused by the server", rr.status === 401, { status: rr.status });
  }
  // tab 1 still shows the pipeline; moving to another screen must end on /login (401 then refresh 401)
  recA.screen = "tab1-after-logout";
  await sleep(11000); // the session guard caches the session state for up to 10 s
  await pA.locator('a[aria-label="Contacts"]').click();
  const toLogin = await pA.waitForURL((u) => u.pathname.startsWith("/login"), { timeout: 30000 }).then(() => true).catch(() => false);
  const after = ctxA._rec.calls.filter((c) => c.screen === "tab1-after-logout").map((c) => `${c.method} ${c.path} ${c.status}${c.excerpt ? " " + (c.excerpt.match(/"detail":"([^"]+)"/)?.[1] ?? "") : ""}`);
  step("tab 1: the next call gets 401 and the CRM opens the login screen", toLogin, { url: pA.url(), calls: after });
  await shot(pA, "02_C_tab1_after_401");
  // reload of a protected route after log-out stays on /login
  await pA.goto(`${CRM}/deals/00000000-0000-0000-0000-000000000000`, { waitUntil: "domcontentloaded" });
  const prot = await pA.waitForURL((u) => u.pathname.startsWith("/login"), { timeout: 30000 }).then(() => true).catch(() => false);
  step("protected route after log-out goes to /login", prot, { url: pA.url() });
} catch (e) { step("C error", false, { error: String(e).slice(0, 400) }); await shot(pA, "02_C_error").catch(() => {}); }

writeJson("02_signin_checks_results.json", results);
log(dumpRec(ctxA, "02_signin_checks_recA"));
log(dumpRec(ctxB, "02_signin_checks_recB"));
await saveSession(ctxA);
await saveSession(ctxB);
await closeBrowser();
