// CMS e2e 1: the content editor's FIRST sign-in through the CMS screens (e-mailed code, forced password change),
// wrong password / wrong code messages, reload keeps the session, log out, a later sign-in.
// The new password is written to the scratchpad state only (never printed).
import fs from 'node:fs';
import crypto from 'node:crypto';
import * as L from './cms_lib.mjs';

const USER = 'e2eeditor';
const rec = L.recorder('01_signin_editor');
const st = L.loadState();
const me = st[USER];
const PENDING = `${L.E2E}/cms_editor_pending_pw.txt`;

const browser = await L.launch();
const ctx = await browser.newContext({ viewport: { width: 1366, height: 900 }, locale: 'en-GB' });
await L.installToastSpy(ctx);
const page = await ctx.newPage();
L.attach(page, rec, 'editor');
const formMessage = async () => (await page.locator('main form p.font-medium, main div.mt-8 p.font-medium').allInnerTexts().catch(() => [])).join(' | ');

async function waitText(text, timeout = 20000) {
  await page.getByText(text, { exact: false }).first().waitFor({ timeout });
}

try {
  // ---- 1. Not signed in: the CMS opens the login screen
  rec.screen = 'root-unauthenticated';
  await page.goto(`${L.CMS}/`, { waitUntil: 'networkidle' });
  await page.waitForURL(/\/login$/, { timeout: 20000 }).catch(() => {});
  L.check(rec, 'SIGNIN-01', page.url().endsWith('/login'), `GET / without a session ends on ${page.url()}`, [await L.shot(page, '01_login_screen')]);

  // ---- 2. Wrong password
  rec.screen = 'login-wrong-password';
  await page.getByLabel('Work email').fill(me.email);
  await page.getByLabel('Password').fill(`Wrong-${crypto.randomBytes(6).toString('hex')}`);
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.waitForResponse((r) => r.url().includes('/v1/auth/login'), { timeout: 20000 });
  await L.sleep(600);
  const wrongPw = await formMessage();
  L.check(rec, 'SIGNIN-02', /password|incorrect|invalid|not correct/i.test(wrongPw), `wrong password message: "${wrongPw}"`, [await L.shot(page, '01_wrong_password')]);

  // ---- 3. Right one-time password: choose how to get the code
  rec.screen = 'login-choose';
  await page.getByLabel('Password').fill(me.password);
  await page.getByRole('button', { name: 'Continue' }).click();
  await waitText('How do you want to get your code?');
  const hasApp = await page.getByRole('button', { name: 'Authenticator app' }).isVisible().catch(() => false);
  const hasMail = await page.getByRole('button', { name: 'Send code to my email' }).isVisible().catch(() => false);
  const setupHint = await page.getByText('Set up the authenticator app after signing in').isVisible().catch(() => false);
  L.check(rec, 'SIGNIN-03', hasMail && !hasApp, `CHOOSE step: email button=${hasMail}, authenticator button=${hasApp}, hint "Set up the authenticator app after signing in" shown=${setupHint}`, [await L.shot(page, '01_choose_method')]);
  if (setupHint) L.note(rec, 'CHOOSE step tells a user without TOTP: "Set up the authenticator app after signing in"');

  // ---- 4. E-mailed code (rate limits respected: on 429 wait 65 s)
  rec.screen = 'login-email-code';
  let sentAt = 0;
  for (let attempt = 0; attempt < 6; attempt++) {
    sentAt = Date.now();
    await page.getByRole('button', { name: 'Send code to my email' }).click();
    const resp = await page.waitForResponse((r) => r.url().includes('/v1/auth/mfa/email/send'), { timeout: 20000 });
    if (resp.status() === 429) {
      L.note(rec, `email code send refused 429 (rate limit); message "${await formMessage()}"; waiting 65 s`);
      await L.sleep(65000);
      continue;
    }
    break;
  }
  await waitText('Enter the code from your email.');
  const sentNote = await formMessage();
  const mail = await L.latestCode(USER, sentAt);
  L.check(rec, 'SIGNIN-04', Boolean(mail.code), `code e-mail received (subject "${mail.subject}", at ${mail.receivedAt}); screen says "${sentNote}"`, [await L.shot(page, '01_code_step')]);

  // ---- 5. Wrong code, then the right one
  rec.screen = 'login-wrong-code';
  const wrong = String((Number(mail.code) + 7) % 1_000_000).padStart(6, '0');
  await page.getByLabel('6-digit code').fill(wrong);
  await page.getByRole('button', { name: 'Log in' }).click();
  await page.waitForResponse((r) => r.url().includes('/v1/auth/mfa/email/verify'), { timeout: 20000 });
  await L.sleep(500);
  const wrongCode = await formMessage();
  L.check(rec, 'SIGNIN-05', wrongCode.length > 0, `wrong code message: "${wrongCode}"`, [await L.shot(page, '01_wrong_code')]);

  rec.screen = 'login-right-code';
  await page.getByLabel('6-digit code').fill(mail.code);
  const verify = page.waitForResponse((r) => r.url().includes('/v1/auth/mfa/email/verify'), { timeout: 20000 });
  await page.getByRole('button', { name: 'Log in' }).click();
  const v = await verify;
  L.check(rec, 'SIGNIN-06', v.status() === 200, `email code verify -> ${v.status()}`);

  // ---- 6. Forced password change
  rec.screen = 'forced-password-change';
  await waitText('Replace your one-time password before you start.');
  const forced = await L.shot(page, '01_forced_password_change');
  const newPw = `Live-${crypto.randomBytes(16).toString('hex')}`;
  fs.writeFileSync(PENDING, newPw); // in case the run dies between the change and the state save
  await page.getByLabel(/New password/).fill(newPw);
  const changed = page.waitForResponse((r) => r.url().includes('/v1/auth/password') && r.request().method() === 'POST', { timeout: 20000 });
  await page.getByRole('button', { name: 'Save and continue' }).click();
  const ch = await changed;
  if (ch.status() < 300) {
    const st2 = L.loadState();
    st2[USER].password = newPw;
    st2[USER].changed = '1';
    L.saveState(st2);
    fs.rmSync(PENDING, { force: true });
  }
  L.check(rec, 'SIGNIN-07', ch.status() < 300, `forced password change -> ${ch.status()} (new password stored in the scratchpad state only)`, [forced]);

  // ---- 7. Overview after the change
  rec.screen = 'overview-after-first-signin';
  await page.waitForURL(`${L.CMS}/`, { timeout: 20000 });
  await page.getByRole('heading', { level: 1 }).first().waitFor({ timeout: 20000 });
  await L.sleep(2500);
  const h1 = await page.getByRole('heading', { level: 1 }).first().innerText();
  const roleLabel = await page.locator('aside').innerText();
  const body = await page.locator('body').innerText();
  L.check(rec, 'SIGNIN-08', /^Hello,/.test(h1), `overview heading "${h1}"; sidebar shows role "${/Content editor/.test(roleLabel) ? 'Content editor' : roleLabel.slice(-60)}"`, [await L.shot(page, '01_overview_after_first_signin')]);
  L.check(rec, 'SIGNIN-09', !/authenticator|two-step|security/i.test(body), `CMS signed-in screens offer an authenticator (TOTP) set-up: ${/authenticator/i.test(body)}`);

  // ---- 8. Reload keeps the session (refresh cookie)
  rec.screen = 'reload';
  await page.reload({ waitUntil: 'networkidle' });
  await L.sleep(1500);
  const afterReload = page.url();
  const h1b = await page.getByRole('heading', { level: 1 }).first().innerText().catch(() => '');
  L.check(rec, 'SIGNIN-10', afterReload === `${L.CMS}/` && /^Hello,/.test(h1b), `after reload: ${afterReload}, heading "${h1b}"`, [await L.shot(page, '01_after_reload')]);
  const cookies = (await ctx.cookies()).map((c) => ({ name: c.name, domain: c.domain, path: c.path, httpOnly: c.httpOnly, secure: c.secure, sameSite: c.sameSite, expires: c.expires > 0 ? new Date(c.expires * 1000).toISOString() : 'session' }));
  L.note(rec, `cookies after sign-in (values not recorded): ${JSON.stringify(cookies)}`);
  rec.cookies = cookies;

  // ---- 9. Log out, then / again
  rec.screen = 'logout';
  const out = page.waitForResponse((r) => r.url().includes('/v1/auth/logout'), { timeout: 20000 });
  await page.getByRole('button', { name: 'Log out' }).click();
  const o = await out;
  await page.waitForURL(/\/login$/, { timeout: 20000 });
  L.check(rec, 'SIGNIN-11', o.status() < 300 && page.url().endsWith('/login'), `logout -> ${o.status()}, now on ${page.url()}`, [await L.shot(page, '01_after_logout')]);
  rec.screen = 'after-logout-root';
  await page.goto(`${L.CMS}/`, { waitUntil: 'networkidle' });
  await page.waitForURL(/\/login$/, { timeout: 20000 }).catch(() => {});
  L.check(rec, 'SIGNIN-12', page.url().endsWith('/login'), `after logout, / ends on ${page.url()}`);

  // ---- 10. A later sign-in: new password + e-mailed code, no forced change
  rec.screen = 'later-signin';
  const st3 = L.loadState();
  await page.getByLabel('Work email').fill(st3[USER].email);
  await page.getByLabel('Password').fill(st3[USER].password);
  await page.getByRole('button', { name: 'Continue' }).click();
  await waitText('How do you want to get your code?');
  for (let attempt = 0; attempt < 6; attempt++) {
    sentAt = Date.now();
    await page.getByRole('button', { name: 'Send code to my email' }).click();
    const resp = await page.waitForResponse((r) => r.url().includes('/v1/auth/mfa/email/send'), { timeout: 20000 });
    if (resp.status() === 429) {
      L.note(rec, `email code send refused 429 (rate limit) on the later sign-in; message "${await formMessage()}"; waiting 65 s`);
      await L.sleep(65000);
      continue;
    }
    break;
  }
  await waitText('Enter the code from your email.');
  const mail2 = await L.latestCode(USER, sentAt);
  await page.getByLabel('6-digit code').fill(mail2.code);
  await page.getByRole('button', { name: 'Log in' }).click();
  await page.waitForURL(`${L.CMS}/`, { timeout: 20000 });
  await page.getByRole('heading', { level: 1 }).first().waitFor({ timeout: 20000 });
  await L.sleep(2000);
  L.check(rec, 'SIGNIN-13', /^Hello,/.test(await page.getByRole('heading', { level: 1 }).first().innerText()), 'later sign-in (new password + e-mailed code) opens the overview without a password step', [await L.shot(page, '01_later_signin_overview')]);

  await ctx.storageState({ path: L.storageFile(USER) }); // scratchpad only: the session for the next scripts
  L.note(rec, 'editor session stored in the scratchpad for the next scripts');
} catch (e) {
  L.note(rec, `ERROR ${e?.stack || e}`);
  await L.shot(page, '01_error').catch(() => {});
  process.exitCode = 1;
} finally {
  L.saveRun(rec);
  await browser.close();
}
