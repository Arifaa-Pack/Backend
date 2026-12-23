// Shared helpers for the CMS end-to-end test (2 Dec 2026): browser, recording, TOTP, e-mailed codes, state.
// Secrets (passwords, TOTP seeds, codes, tokens, cookies) are never printed or written under the repo:
// staff state and browser storage live in the scratchpad only, and every logged text goes through redact().
import { createRequire } from 'node:module';
import fs from 'node:fs';
import crypto from 'node:crypto';

export const R = 'C:/Users/head user/Desktop/Hamthan/Clinets/client-4-aluminium-coil/kairox-platform-v1/kairox-platform';
export const OUT = `${R}/live-test/results/e2e/cms`;
export const SP = 'C:/Users/HEADUS~1/AppData/Local/Temp/claude/9921b7e85efa223a/b1c750fd-6e6c-48fa-8489-c50ea6af4387/scratchpad';
export const E2E = `${SP}/e2e`;
const require = createRequire(`${SP}/pw/package.json`);
export const { chromium } = require('playwright-core');
export const CHROME = 'C:/Users/head user/AppData/Local/ms-playwright/chromium-1243/chrome-win64/chrome.exe';
export const CMS = 'http://localhost:3300';
export const API = 'http://localhost:38000';
export const SITE = 'http://localhost:3000';
export const JMAP = 'http://localhost:38090';

fs.mkdirSync(OUT, { recursive: true });

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const now = () => new Date().toISOString();

// ---------------------------------------------------------------- redaction
export function redact(text) {
  return String(text ?? '')
    .replace(/eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}/g, '<jwt>')
    .replace(/("(?:access_token|refresh_token|challenge_token|token|secret|password|code|new_password|current_password)"\s*:\s*)"[^"]*"/gi, '$1"<redacted>"')
    .replace(/([?&](?:token|preview|X-Amz-Signature|X-Amz-Credential|X-Amz-Security-Token)=)[^&\s"']+/gi, '$1<redacted>');
}
export const redactUrl = (u) => redact(u);

// ---------------------------------------------------------------- staff state (scratchpad only)
const STATE = `${E2E}/staff_state.json`;
export const loadState = () => JSON.parse(fs.readFileSync(STATE, 'utf8'));
export function saveState(st) {
  fs.writeFileSync(STATE, JSON.stringify(st));
}
export const storageFile = (user) => `${E2E}/cms_storage_${user}.json`;

// ---------------------------------------------------------------- TOTP (RFC 6238, SHA1, 30 s, 6 digits)
function b32(secret) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const c of secret.toUpperCase().replace(/=+$/, '')) {
    const v = alphabet.indexOf(c);
    if (v < 0) throw new Error('bad base32');
    bits += v.toString(2).padStart(5, '0');
  }
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}
export function totp(secret, atSec = Date.now() / 1000) {
  const buf = Buffer.alloc(8);
  buf.writeBigUInt64BE(BigInt(Math.floor(atSec / 30)));
  const h = crypto.createHmac('sha1', b32(secret)).update(buf).digest();
  const o = h[h.length - 1] & 0x0f;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, '0');
}
// A TOTP code is accepted once per 30 s step (replay protection): wait for a step this run has not used.
const STEPS = `${E2E}/cms_totp_steps.json`;
// The CRM tester signs in as the same manager / MD: their last step (read only) is respected too.
const CRM_STEPS = `${E2E}/crm_totp_last.json`;
function crmStep(user) {
  try {
    const v = JSON.parse(fs.readFileSync(CRM_STEPS, 'utf8'))[user];
    if (typeof v !== 'number') return 0;
    return v > 1e9 ? Math.floor(v / 30) : v;
  } catch { return 0; }
}
export async function freshTotp(user) {
  const used = fs.existsSync(STEPS) ? JSON.parse(fs.readFileSync(STEPS, 'utf8')) : {};
  for (;;) {
    const t = Date.now() / 1000;
    const step = Math.floor(t / 30);
    const left = 30 - (t % 30);
    if (step > Math.max(used[user] ?? 0, crmStep(user)) && left > 6) {
      used[user] = step;
      fs.writeFileSync(STEPS, JSON.stringify(used));
      return totp(loadState()[user].totp_secret, t);
    }
    await sleep((left + 1) * 1000);
  }
}

// ---------------------------------------------------------------- e-mailed sign-in code (Stalwart JMAP)
async function jmapFetch(url, init, auth, hops = 0) {
  const r = await fetch(url, { ...init, headers: { ...(init?.headers || {}), Authorization: auth }, redirect: 'manual' });
  if (r.status >= 300 && r.status < 400 && hops < 5) {
    const next = new URL(r.headers.get('location'), url).toString();
    return jmapFetch(next, init, auth, hops + 1);
  }
  return r;
}
/** The newest 6-digit code mailed to <user> after `afterMs` (polls up to ~90 s). */
export async function latestCode(user, afterMs) {
  const pw = fs.readFileSync(`${E2E}/staff_mailbox_pw.txt`, 'utf8').trim();
  const auth = 'Basic ' + Buffer.from(`${user}:${pw}`).toString('base64');
  const sess = await (await jmapFetch(`${JMAP}/.well-known/jmap`, {}, auth)).json();
  const acct = sess.primaryAccounts['urn:ietf:params:jmap:mail'];
  for (let i = 0; i < 90; i++) {
    try {
      const r = await jmapFetch(`${JMAP}/jmap/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          using: ['urn:ietf:params:jmap:core', 'urn:ietf:params:jmap:mail'],
          methodCalls: [
            ['Email/query', { accountId: acct, sort: [{ property: 'receivedAt', isAscending: false }], limit: 5 }, 'q'],
            ['Email/get', { accountId: acct, '#ids': { resultOf: 'q', name: 'Email/query', path: '/ids' }, properties: ['receivedAt', 'subject', 'preview'] }, 'g'],
          ],
        }),
      }, auth);
      const j = await r.json();
      for (const e of j.methodResponses[1][1].list) {
        const ts = Date.parse(e.receivedAt);
        const m = `${e.subject || ''} ${e.preview || ''}`.match(/\b(\d{6})\b/);
        if (m && ts >= afterMs - 2000) return { code: m[1], subject: e.subject, receivedAt: e.receivedAt };
      }
    } catch { /* busy stack: ask again */ }
    await sleep(1000);
  }
  throw new Error(`no sign-in code for ${user}`);
}

// ---------------------------------------------------------------- browser and recording
export async function launch() {
  return chromium.launch({ executablePath: CHROME, headless: true, args: ['--lang=en-GB'] });
}

/** One recorder per test run: console errors, page errors, failed requests, every /v1 call, >=400 bodies. */
export function recorder(run) {
  return { run, screen: 'start', console: [], pageErrors: [], failed: [], calls: [], notes: [], checks: [], tokens: {} };
}

export function attach(page, rec, label = '') {
  const tag = () => `${rec.screen}${label ? ` [${label}]` : ''}`;
  page.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning') rec.console.push({ screen: tag(), type: m.type(), text: redact(m.text()).slice(0, 600), url: redactUrl(page.url()) });
  });
  page.on('pageerror', (e) => rec.pageErrors.push({ screen: tag(), text: redact(String(e?.stack || e)).slice(0, 800) }));
  page.on('requestfailed', (q) => {
    const f = q.failure()?.errorText || '';
    // a navigation that replaces a still-loading document aborts its requests: not a fault of the app
    rec.failed.push({ screen: tag(), method: q.method(), url: redactUrl(q.url()), failure: f });
  });
  page.on('request', (q) => {
    const a = q.headers()['authorization'];
    if (a && a.startsWith('Bearer ') && /\/v1\/(cms|auth)\//.test(q.url())) rec.tokens[label || 'main'] = a.slice(7); // memory only
  });
  page.on('response', async (resp) => {
    const q = resp.request();
    const url = resp.url();
    const isApi = /\/v1\//.test(url) || /:39500\//.test(url);
    if (!isApi && resp.status() < 400) return;
    const entry = { screen: tag(), t: now(), method: q.method(), url: redactUrl(url), status: resp.status(), type: q.resourceType() };
    if (resp.status() >= 400 && !/\/v1\/auth\/(login|mfa|password|refresh)/.test(url)) {
      try { entry.body = redact((await resp.text()).slice(0, 500)); } catch { /* body gone */ }
    } else if (resp.status() >= 400) {
      try { entry.body = redact((await resp.text()).slice(0, 300)); } catch { /* body gone */ }
    }
    rec.calls.push(entry);
  });
}

/** Free bytes on the drive of the results folder (C: filled up during the run on 2 Dec). */
export function freeBytes() {
  try { const s = fs.statfsSync(OUT); return s.bavail * s.bsize; } catch { return 0; }
}
export const diskEvents = [];
export async function shot(page, name, fullPage = false) {
  const free = freeBytes();
  if (free < (fullPage ? 150 : 40) * 1024 * 1024) {
    diskEvents.push({ t: now(), name, freeMB: Math.round(free / 1048576) });
    console.log(`SKIP screenshot ${name}: only ${Math.round(free / 1048576)} MB free on C:`);
    return `(screenshot ${name} skipped: C: drive full, ${Math.round(free / 1048576)} MB free)`;
  }
  try {
    await page.screenshot({ path: `${OUT}/${name}.png`, fullPage });
    return `live-test/results/e2e/cms/${name}.png`;
  } catch (e) {
    diskEvents.push({ t: now(), name, error: String(e).slice(0, 120) });
    return `(screenshot ${name} failed: ${String(e).slice(0, 80)})`;
  }
}
export const shotFull = (page, name) => shot(page, name, true);

export function check(rec, id, ok, detail, evidence = []) {
  rec.checks.push({ id, ok, detail: redact(detail), evidence, t: now() });
  console.log(`${ok ? 'PASS' : 'FAIL'} ${id}: ${redact(detail)}`);
}
export function note(rec, text) {
  rec.notes.push({ t: now(), text: redact(text) });
  console.log(`NOTE ${redact(text)}`);
}

export function saveRun(rec) {
  const { tokens, ...out } = rec; // never the tokens
  out.diskEvents = diskEvents;
  for (let i = 0; i < 20; i++) {
    try { fs.writeFileSync(`${OUT}/run_${rec.run}.json`, JSON.stringify(out, null, 2)); return; } catch (e) {
      console.log(`saveRun retry (${String(e).slice(0, 60)})`);
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 3000);
    }
  }
}
/** Writes a small file, retrying while the drive is full. */
export function writeRetry(file, text) {
  for (let i = 0; i < 20; i++) {
    try { fs.writeFileSync(file, text); return true; } catch {
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 3000);
    }
  }
  return false;
}

/**
 * A signed-in context from the stored session (scratchpad). The refresh cookie rotates on every renewal and a
 * replayed (rotated) cookie ends EVERY session of the user, so the state is saved again right after the first
 * load and again by closeAs().
 */
export async function openAs(browser, user, rec, label = user, viewport = { width: 1440, height: 900 }) {
  const ctx = await browser.newContext({ viewport, locale: 'en-GB', ...(fs.existsSync(storageFile(user)) ? { storageState: storageFile(user) } : {}) });
  await installToastSpy(ctx);
  // every renewal rotates the refresh cookie: store the newest one at once (a crash must not leave a stale one)
  let saving = Promise.resolve();
  ctx.on('response', (r) => {
    if (r.url().includes('/v1/auth/') && /refresh|totp|email\/verify/.test(r.url()) && r.status() === 200) {
      saving = saving.then(() => sleep(300)).then(() => saveSession(ctx, user)).catch((e) => console.log(`WARN session save ${e}`));
    }
  });
  const page = await ctx.newPage();
  attach(page, rec, label);
  await page.goto(`${CMS}/`, { waitUntil: 'networkidle' });
  await page.getByRole('heading', { level: 1 }).first().waitFor({ timeout: 30000 });
  if (page.url().endsWith('/login')) {
    console.log(`NOTE ${user}: stored session not valid any more, signing in through the CMS again`);
    rec.notes.push({ t: now(), text: `${user}: stored session not valid; signed in again through the login screen` });
    await uiSignIn(page, user, rec);
  }
  await saveSession(ctx, user);
  return { ctx, page };
}

/** Sign in through the CMS login screen (password already changed): TOTP when enrolled, else an e-mailed code. */
export async function uiSignIn(page, user, rec) {
  const me = loadState()[user];
  if (!page.url().endsWith('/login')) await page.goto(`${CMS}/login`, { waitUntil: 'networkidle' });
  await page.getByLabel('Work email').fill(me.email);
  await page.getByLabel('Password').fill(me.password);
  await page.getByRole('button', { name: 'Continue' }).click();
  await page.getByText('How do you want to get your code?').waitFor({ timeout: 20000 });
  if (me.totp_secret) {
    await page.getByRole('button', { name: 'Authenticator app' }).click();
    await page.getByLabel('6-digit code').fill(await freshTotp(user));
  } else {
    let sentAt = 0;
    for (let attempt = 0; attempt < 8; attempt++) {
      sentAt = Date.now();
      await page.getByRole('button', { name: 'Send code to my email' }).click();
      const resp = await page.waitForResponse((r) => r.url().includes('/v1/auth/mfa/email/send'), { timeout: 20000 });
      if (resp.status() !== 429) break;
      rec?.notes.push({ t: now(), text: `${user}: e-mail code send 429 (rate limit), waiting 65 s` });
      await sleep(65000);
    }
    await page.getByText('Enter the code from your email.').waitFor({ timeout: 20000 });
    await page.getByLabel('6-digit code').fill((await latestCode(user, sentAt)).code);
  }
  await page.getByRole('button', { name: 'Log in' }).click();
  await page.waitForURL(`${CMS}/`, { timeout: 30000 });
  await page.getByRole('heading', { level: 1 }).first().waitFor({ timeout: 30000 });
}
/** The rotated refresh cookie must reach the scratchpad, or the next run replays an old one (ends all sessions). */
export async function saveSession(ctx, user) {
  const state = JSON.stringify(await ctx.storageState());
  if (!writeRetry(storageFile(user), state)) throw new Error(`could not store the ${user} session (disk full)`);
}
export async function closeAs(ctx, user) {
  try { await saveSession(ctx, user); } catch (e) { console.log(`WARN ${e}`); } finally { await ctx.close().catch(() => {}); }
}

/** Records every toast the CMS shows (they vanish after 2.8 s): window.__toasts = [{t, text}]. */
export async function installToastSpy(ctx) {
  await ctx.addInitScript(() => {
    window.__toasts = [];
    const start = () => {
      new MutationObserver((muts) => {
        for (const m of muts) for (const n of m.addedNodes) {
          if (n.nodeType === 1 && n.tagName === 'P' && n.parentElement && n.parentElement.getAttribute('aria-live') === 'polite') {
            window.__toasts.push({ t: Date.now(), text: n.textContent });
          }
        }
      }).observe(document.documentElement, { childList: true, subtree: true });
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
  });
}
export const toastCount = (page) => page.evaluate(() => (window.__toasts || []).length).catch(() => 0);
/** Waits for the first toast after index `since`; returns its text ('' on timeout). */
export async function waitToast(page, since, timeout = 20000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    const list = await page.evaluate(() => window.__toasts || []).catch(() => []);
    if (list.length > since) return list.slice(since).map((x) => x.text).join(' | ');
    await sleep(150);
  }
  return '';
}

/** The last toast text on the CMS (Toaster). */
export async function lastToast(page, timeout = 15000) {
  const loc = page.locator('[role="status"], [aria-live]');
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    const texts = (await loc.allInnerTexts().catch(() => [])).map((s) => s.trim()).filter(Boolean);
    if (texts.length) return texts.join(' | ');
    await sleep(250);
  }
  return '';
}

// ---------------------------------------------------------------- publish, then time the website and the revalidate call
export const WEBLOG = `${E2E}/logs/website-dev.log`;
const logSize = () => { try { return fs.statSync(WEBLOG).size; } catch { return 0; } };
const logSince = (pos) => { try { return fs.readFileSync(WEBLOG).subarray(pos).toString('utf8'); } catch { return ''; } };
// A plain visitor request: NO Cache-Control header (the Next dev server treats "no-cache" as a hard refresh and
// skips its data cache, which would hide whether revalidation works).
export const sitePage = async (path, base = SITE) => (await fetch(`${base}${path}`)).text();
/**
 * Clicks Publish (with a note) on an open editor page, then polls the live website page every second until
 * `contains(html)` and the website's log shows the revalidate call for `tag`. Times are seconds after the publish.
 */
export async function publishAndTime(p, { note, path, contains, tag, maxS = 240 }) {
  const pos = logSize();
  const n0 = await toastCount(p);
  await p.getByRole('textbox', { name: 'Publish note' }).fill(note);
  const resp = p.waitForResponse((r) => /\/publish$/.test(r.url()) && r.request().method() === 'POST', { timeout: 30000 });
  await p.getByRole('button', { name: 'Publish', exact: true }).click();
  const r = await resp;
  const tPub = Date.now();
  const body = redact(await r.text().catch(() => '')).slice(0, 300);
  const toast = await waitToast(p, n0);
  let tRevalidate = null;
  let tLive = null;
  for (let i = 0; i < maxS && (tLive === null || tRevalidate === null); i++) {
    if (tRevalidate === null && logSince(pos).split(/\r?\n/).some((l) => l.includes('[revalidate] publish received') && l.includes(tag))) tRevalidate = Date.now();
    if (tLive === null) {
      const html = await sitePage(path).catch(() => '');
      if (contains(html)) tLive = Date.now();
    }
    if (tLive === null || tRevalidate === null) await sleep(1000);
  }
  const revalidateLog = logSince(pos).split(/\r?\n/).filter((l) => /revalidate/.test(l) && (l.includes(tag) || /POST \/api\/revalidate/.test(l))).join('\n');
  return { publishStatus: r.status(), body, toast, revalidateAfterS: tRevalidate ? (tRevalidate - tPub) / 1000 : null, liveAfterS: tLive ? (tLive - tPub) / 1000 : null, revalidateLog };
}

/** Direct API call with a bearer token (for probes the screens cannot make). Body excerpts are redacted. */
export async function apiCall(token, method, path, body, extraHeaders = {}) {
  let r;
  for (let i = 0; ; i++) {
    try {
      r = await fetch(`${API}${path}`, {
        method,
        headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), ...extraHeaders },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
      break;
    } catch (e) {
      if (i >= 3 || method !== 'GET') throw e; // only reads are retried (a write might have landed)
      await sleep(1000);
    }
  }
  let text = '';
  try { text = await r.text(); } catch { /* none */ }
  let json = null;
  try { json = JSON.parse(text); } catch { /* not json */ }
  return { status: r.status, json, text: redact(text).slice(0, 600), headers: Object.fromEntries(r.headers.entries()) };
}
