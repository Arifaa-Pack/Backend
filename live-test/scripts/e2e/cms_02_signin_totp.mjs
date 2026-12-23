// CMS e2e 2: manager and MD sign in with the authenticator (TOTP) through the CMS screens; one wrong
// authenticator code for the manager; role label; log out. The manager's session is kept (scratchpad) for the
// two-editor tests.
import * as L from './cms_lib.mjs';

const rec = L.recorder('02_signin_totp');
const browser = await L.launch();

async function signIn(user, { wrongFirst = false, keep = false } = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1366, height: 900 }, locale: 'en-GB' });
  await L.installToastSpy(ctx);
  const page = await ctx.newPage();
  L.attach(page, rec, user);
  const me = L.loadState()[user];
  const formMessage = async () => (await page.locator('main form p.font-medium, main div.mt-8 p.font-medium').allInnerTexts().catch(() => [])).join(' | ');
  rec.screen = `${user}-login`;
  await page.goto(`${L.CMS}/login`, { waitUntil: 'networkidle' });
  await page.getByLabel('Work email').fill(me.email);
  await page.getByLabel('Password').fill(me.password);
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByText('How do you want to get your code?').waitFor({ timeout: 20000 });
  const hasApp = await page.getByRole('button', { name: 'Authenticator app' }).isVisible();
  const hasMail = await page.getByRole('button', { name: 'Send code to my email' }).isVisible();
  L.check(rec, `TOTP-${user}-choose`, hasApp && hasMail, `${user}: CHOOSE offers authenticator=${hasApp}, email=${hasMail}`, [await L.shot(page, `02_${user}_choose`)]);
  await page.getByRole('button', { name: 'Authenticator app' }).click();
  await page.getByText('Enter the code from your authenticator app.').waitFor({ timeout: 10000 });
  if (wrongFirst) {
    rec.screen = `${user}-wrong-totp`;
    const good = L.totp(me.totp_secret);
    const wrong = String((Number(good) + 500_000) % 1_000_000).padStart(6, '0');
    await page.getByLabel('6-digit code').fill(wrong);
    await page.getByRole('button', { name: 'Log in' }).click();
    await page.waitForResponse((r) => r.url().includes('/v1/auth/mfa/totp'), { timeout: 20000 });
    await L.sleep(500);
    const msg = await formMessage();
    L.check(rec, `TOTP-${user}-wrong`, msg.length > 0, `${user}: wrong authenticator code message "${msg}"`, [await L.shot(page, `02_${user}_wrong_totp`)]);
  }
  rec.screen = `${user}-totp`;
  const code = await L.freshTotp(user);
  await page.getByLabel('6-digit code').fill(code);
  const resp = page.waitForResponse((r) => r.url().includes('/v1/auth/mfa/totp'), { timeout: 20000 });
  await page.getByRole('button', { name: 'Log in' }).click();
  const r = await resp;
  await page.waitForURL(`${L.CMS}/`, { timeout: 20000 });
  await page.getByRole('heading', { level: 1 }).first().waitFor({ timeout: 20000 });
  await L.sleep(2500);
  const h1 = await page.getByRole('heading', { level: 1 }).first().innerText();
  const aside = await page.locator('aside').innerText();
  const roleShown = aside.split('\n').map((s) => s.trim()).filter(Boolean).pop();
  L.check(rec, `TOTP-${user}-in`, r.status() === 200 && /^Hello,/.test(h1), `${user}: TOTP verify ${r.status()}, overview "${h1}", sidebar role "${roleShown}"`, [await L.shot(page, `02_${user}_overview`)]);
  return { ctx, page, roleShown };
}

try {
  const m = await signIn('e2emanager', { wrongFirst: true, keep: true });
  L.check(rec, 'TOTP-manager-role', /Manager/.test(m.roleShown), `manager sidebar role label "${m.roleShown}"`);
  await m.ctx.storageState({ path: L.storageFile('e2emanager') });
  await m.ctx.close();

  const d = await signIn('e2emd');
  L.check(rec, 'TOTP-md-role', /MD/.test(d.roleShown), `MD sidebar role label "${d.roleShown}"`);
  rec.screen = 'e2emd-logout';
  const out = d.page.waitForResponse((r) => r.url().includes('/v1/auth/logout'), { timeout: 20000 });
  await d.page.getByRole('button', { name: 'Log out' }).click();
  const o = await out;
  await d.page.waitForURL(/\/login$/, { timeout: 20000 });
  L.check(rec, 'TOTP-md-logout', o.status() < 300, `MD log out -> ${o.status()}, on ${d.page.url()}`);
  await d.ctx.close();
} catch (e) {
  L.note(rec, `ERROR ${e?.stack || e}`);
  process.exitCode = 1;
} finally {
  L.saveRun(rec);
  await browser.close();
}
