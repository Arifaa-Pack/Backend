// Test 1a: first sign-in of e2esales2 entirely in the CRM: one-time password, e-mailed code, forced password
// change, then the authenticator enrolment on /account. The new password and TOTP seed go to the scratchpad
// state file only (never printed, never in results; the QR and the key are hidden before any screenshot).
import crypto from "node:crypto";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, loadState, saveState, latestCode,
  freshTotp, sleep, writeJson, saveSession, jmapList, openLogin, fillStable } from "./crm_lib.mjs";

const USER = "e2esales2";
const results = { user: USER, steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 300)); };

await launch();
const ctx = await newContext("first-signin", { session: USER });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  const st = loadState();
  const me = st[USER];
  if (me.changed && me.totp_secret) throw new Error("e2esales2 already done: nothing to test");

  // 1. e-mail + one-time password
  rec.screen = "login";
  await openLogin(page);
  await fillStable(page.locator('input[type="email"]'), me.email);
  await fillStable(page.locator('input[type="password"]'), me.password);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByText("How do you want to get your code?").waitFor({ timeout: 20000 });
  const choices = await page.locator("main button").allInnerTexts();
  const hint = await page.locator("main p.text-xs").allInnerTexts();
  step("one-time password accepted; code choice shown", true, { buttons: choices, hint });
  await shot(page, "01_first_signin_choose");
  step("no authenticator offered before enrolment", !choices.some((c) => /Authenticator app/.test(c)), { buttons: choices });

  // 2. e-mailed code
  const t0 = Date.now();
  await page.getByRole("button", { name: /Send code to my email/ }).click();
  await page.getByText("Enter the code from your email.").waitFor({ timeout: 30000 });
  const sentNote = await page.locator("main p.text-sm.font-medium").allInnerTexts();
  step("code sent; screen asks for it", true, { note: sentNote });
  const mail = await latestCode(USER, t0);
  step("code e-mail arrived", true, { subject: mail.subject.replace(/\d{6}/, "######"), receivedAt: mail.receivedAt, seconds: Math.round((Date.parse(mail.receivedAt) - t0) / 1000) });
  await shot(page, "01_first_signin_code");
  await page.locator('input[autocomplete="one-time-code"]').fill(mail.code);
  await page.getByRole("button", { name: "Log in" }).click();

  // 3. forced password change
  const forced = await page.getByText("Set a new password").waitFor({ timeout: 20000 }).then(() => true).catch(() => false);
  step("password change forced after first sign-in", forced, { url: page.url() });
  await shot(page, "01_first_signin_new_password");
  // Before changing: is anything outside /v1/auth refused (security review L7)? Read from the recorded calls.
  const newPw = "E2e-Crm-" + crypto.randomBytes(9).toString("base64url");
  await page.locator('input[autocomplete="new-password"]').fill(newPw);
  await page.getByRole("button", { name: "Save and continue" }).click();
  const pwResp = await page.waitForResponse((r) => r.url().includes("/v1/auth/password") && r.request().method() === "POST", { timeout: 20000 });
  if (pwResp.status() < 300) {
    me.password = newPw;
    me.changed = "1";
    saveState(st); // at once: the one-time password is gone now
  }
  step("new password saved (POST /v1/auth/password)", pwResp.status() < 300, { status: pwResp.status() });
  await page.waitForURL((u) => !u.pathname.startsWith("/login"), { timeout: 20000 });
  rec.screen = "home-after-first-signin";
  await settle(page, { maxMs: 30000 });
  await sleep(1500);
  const banner = await page.getByText("Signed in with an email code").isVisible().catch(() => false);
  step("home opens after the password change; e-mail-code notice shown", banner, { url: page.url() });
  await shot(page, "01_first_signin_home");
  await saveSession(ctx);

  // 4. authenticator enrolment on /account
  rec.screen = "account";
  await page.goto(`${CRM}/account`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "Set up authenticator app" }).waitFor({ timeout: 30000 });
  await settle(page);
  await shot(page, "01_account_before_enrol");
  await page.getByRole("button", { name: "Set up authenticator app" }).click();
  const keyBox = page.locator("p.font-mono");
  await keyBox.waitFor({ timeout: 20000 });
  const secret = (await keyBox.innerText()).replace(/\s+/g, "");
  const qr = await page.locator('svg title, svg[title]').count();
  const otpLink = await page.getByText("Open in the authenticator app").count();
  // hide the QR and the key before taking the screenshot (no picture of a seed)
  await page.addStyleTag({ content: "p.font-mono, .ring-black\\/5 svg, svg:has(title) { visibility: hidden !important; }" });
  await shot(page, "01_account_enrol_form_masked");
  step("enrolment shows QR + key + otpauth link", secret.length >= 16 && qr > 0 && otpLink > 0, { qrTitleCount: qr, keyLength: secret.length, otpLink });
  const code = await freshTotp(USER, secret);
  await page.getByLabel("6-digit code").fill(code);
  await page.getByRole("button", { name: "Turn on" }).click();
  const conf = await page.waitForResponse((r) => r.url().includes("/v1/auth/totp/confirm"), { timeout: 20000 });
  if (conf.status() < 300) {
    me.totp_secret = secret;
    saveState(st);
  }
  await sleep(1200);
  const toast = await page.locator("body").innerText();
  step("authenticator confirmed (POST /v1/auth/totp/confirm)", conf.status() < 300, { status: conf.status(), toast: (toast.match(/Authenticator on[^\n]*/) ?? [""])[0] });
  await shot(page, "01_account_after_enrol");
  // After enrolment: does the account screen say the authenticator is on?
  await page.reload({ waitUntil: "domcontentloaded" });
  await settle(page);
  await sleep(1000);
  const stillOffers = await page.getByRole("button", { name: "Set up authenticator app" }).isVisible().catch(() => false);
  const accountText = await page.locator("main").innerText();
  step("account screen after enrolment", true, { offersSetupAgain: stillOffers, mentionsAuthenticatorOn: /authenticator (is )?(on|set up|active)/i.test(accountText) });
  await shot(page, "01_account_after_reload");
  await saveSession(ctx);

  // 5. log out, then sign in with the authenticator
  rec.screen = "logout";
  await page.goto(`${CRM}/`, { waitUntil: "domcontentloaded" });
  await settle(page);
  results.mailboxAfter = (await jmapList(USER, 5)).list.map((e) => ({ subject: e.subject.replace(/\d{6}/, "######"), receivedAt: e.receivedAt }));
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 400) });
  await shot(page, "01_first_signin_error").catch(() => {});
}
writeJson("01_first_signin_results.json", results);
log(dumpRec(ctx, "01_first_signin_rec"));
await saveSession(ctx);
await closeBrowser();
