// Shared harness for the CRM end-to-end test (2 Dec 2026): a real Chromium against the CRM on :3100, which forwards
// /v1/* to the live backend. Records per screen: console errors, failed calls (status >= 400 with a body excerpt),
// every /v1 call with its timing, and screenshots. Secrets (passwords, codes, tokens, TOTP seeds) and ERP cost
// figures are never written to disk: they are replaced by "<redacted>" (presence is kept, for the role checks).
import { createRequire } from "node:module";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

export const PW_DIR = "C:/Users/HEADUS~1/AppData/Local/Temp/claude/9921b7e85efa223a/b1c750fd-6e6c-48fa-8489-c50ea6af4387/scratchpad/pw";
export const SP = "C:/Users/HEADUS~1/AppData/Local/Temp/claude/9921b7e85efa223a/b1c750fd-6e6c-48fa-8489-c50ea6af4387/scratchpad/e2e";
export const R = "c:/Users/head user/Desktop/Hamthan/Clinets/client-4-aluminium-coil/kairox-platform-v1/kairox-platform";
export const OUT = path.join(R, "live-test/results/e2e/crm");
export const CRM = "http://localhost:3100";
export const API = "http://localhost:38000";
export const JMAP = "http://localhost:38090";
const CHROME = "C:/Users/head user/AppData/Local/ms-playwright/chromium-1243/chrome-win64/chrome.exe";

const require = createRequire(path.join(PW_DIR, "package.json"));
const { chromium } = require("playwright-core");

fs.mkdirSync(OUT, { recursive: true });
const SESS_DIR = path.join(SP, "crm_sessions");
fs.mkdirSync(SESS_DIR, { recursive: true });

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);

// ---------------------------------------------------------------- state (secrets stay in the scratchpad)
const STATE = path.join(SP, "staff_state.json");
export const loadState = () => JSON.parse(fs.readFileSync(STATE, "utf8"));
export function saveState(st) {
  fs.writeFileSync(STATE, JSON.stringify(st));
}

// ---------------------------------------------------------------- TOTP (RFC 6238, SHA1, 30 s, 6 digits)
function b32decode(s) {
  const alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const c of s.toUpperCase().replace(/=+$/, "")) bits += alpha.indexOf(c).toString(2).padStart(5, "0");
  const out = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(out);
}
export function totp(secret, at = Date.now() / 1000) {
  const counter = Math.floor(at / 30);
  const buf = Buffer.alloc(8);
  buf.writeBigUInt64BE(BigInt(counter));
  const h = crypto.createHmac("sha1", b32decode(secret)).update(buf).digest();
  const o = h[h.length - 1] & 0x0f;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}
const TOTP_LAST = path.join(SP, "crm_totp_last.json");
/** A TOTP step can be used once (backend totp_last_step): wait for a fresh 30 s window for this user. */
export async function freshTotp(user, secret) {
  let last = {};
  try { last = JSON.parse(fs.readFileSync(TOTP_LAST, "utf8")); } catch { /* first use */ }
  const now = Date.now() / 1000;
  const lastStep = last[user] ?? -1;
  if (Math.floor(now / 30) <= lastStep) {
    const wait = (lastStep + 1) * 30 - now + 1.5;
    log(`  waiting ${wait.toFixed(0)} s for a fresh TOTP window (${user})`);
    await sleep(wait * 1000);
  } else if (30 - (now % 30) < 3) {
    await sleep((30 - (now % 30) + 1) * 1000); // too close to the edge of the window
  }
  const at = Date.now() / 1000;
  last[user] = Math.floor(at / 30);
  fs.writeFileSync(TOTP_LAST, JSON.stringify(last));
  return totp(secret, at);
}

// ---------------------------------------------------------------- e-mailed codes (Stalwart JMAP)
export async function jmapList(mailbox, limit = 10) {
  const pw = fs.readFileSync(path.join(SP, "staff_mailbox_pw.txt"), "utf8").trim();
  const auth = "Basic " + Buffer.from(`${mailbox}:${pw}`).toString("base64");
  const sess = await (await fetch(`${JMAP}/.well-known/jmap`, { headers: { authorization: auth }, redirect: "follow" })).json();
  const acct = sess.primaryAccounts["urn:ietf:params:jmap:mail"];
  const r = await fetch(`${JMAP}/jmap/`, {
    method: "POST",
    headers: { authorization: auth, "content-type": "application/json" },
    body: JSON.stringify({
      using: ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"],
      methodCalls: [
        ["Email/query", { accountId: acct, sort: [{ property: "receivedAt", isAscending: false }], limit }, "q"],
        ["Email/get", { accountId: acct, "#ids": { resultOf: "q", name: "Email/query", path: "/ids" },
          properties: ["id", "receivedAt", "subject", "preview", "from", "to", "hasAttachment", "attachments", "textBody", "bodyValues"],
          fetchTextBodyValues: true, maxBodyValueBytes: 6000 }, "g"],
      ],
    }),
  });
  const j = await r.json();
  return { acct, auth, list: j.methodResponses[1][1].list };
}
/** The newest 6-digit code mailed to <mailbox> at or after `afterMs` (polls up to 90 s). */
export async function latestCode(mailbox, afterMs) {
  for (let i = 0; i < 90; i++) {
    try {
      const { list } = await jmapList(mailbox, 5);
      for (const e of list) {
        const ts = Date.parse(e.receivedAt);
        const m = `${e.subject ?? ""} ${e.preview ?? ""}`.match(/\b(\d{6})\b/);
        if (m && ts >= afterMs - 3000) return { code: m[1], subject: e.subject, receivedAt: e.receivedAt };
      }
    } catch { /* busy: ask again */ }
    await sleep(1000);
  }
  throw new Error(`no code mailed to ${mailbox}`);
}

// ---------------------------------------------------------------- redaction
const SECRET_KEYS = new Set(["password", "current_password", "new_password", "code", "challenge_token", "access_token",
  "refresh_token", "secret", "otpauth_uri", "totp_secret", "token"]);
const COST_KEYS = new Set(["cost_per_pack", "cost_per_unit", "stock_value", "unit_cost", "markup_pct", "markup_min_pct",
  "markup_max_pct", "material_rate", "production_per_1000", "packaging_per_1000", "freight_per_1000", "kg_per_1000",
  "yield_pct", "cost", "cost_price", "costprice", "min_price", "minimum_price", "lowest_minimum", "floor_price"]);
export function redact(v, depth = 0, maxItems = 4) {
  if (Array.isArray(v)) {
    const head = v.slice(0, maxItems).map((x) => redact(x, depth + 1, maxItems));
    if (v.length > maxItems) head.push(`<+${v.length - maxItems} more>`);
    return head;
  }
  if (v && typeof v === "object") {
    const o = {};
    for (const [k, x] of Object.entries(v)) {
      const kl = k.toLowerCase();
      if (SECRET_KEYS.has(kl)) o[k] = x == null ? x : "<redacted-secret>";
      else if (COST_KEYS.has(kl)) o[k] = x == null ? x : "<redacted-present>";
      else o[k] = redact(x, depth + 1, maxItems);
    }
    return o;
  }
  if (typeof v === "string" && /^ey[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(v)) return "<redacted-jwt>";
  return v;
}
/** Every key name found anywhere in a JSON value (to prove a cost field is or is not in a response). */
export function allKeys(v, acc = new Set()) {
  if (Array.isArray(v)) v.forEach((x) => allKeys(x, acc));
  else if (v && typeof v === "object") for (const [k, x] of Object.entries(v)) { acc.add(k); allKeys(x, acc); }
  return acc;
}

// ---------------------------------------------------------------- browser and recorders
let browser;
export async function launch() {
  browser = await chromium.launch({ executablePath: CHROME, headless: true });
  return browser;
}
export async function closeBrowser() {
  if (browser) await browser.close();
}

/**
 * A browser context for one staff member (own cookie jar). `session` reuses the saved refresh cookie
 * (scratchpad only), so a script need not sign in again.
 */
export async function newContext(label, { session = null, viewport = { width: 1440, height: 900 }, acceptDownloads = true } = {}) {
  const opts = { viewport, acceptDownloads, locale: "en-GB", timezoneId: "Asia/Dubai" };
  const sessFile = session ? path.join(SESS_DIR, `${session}.json`) : null;
  if (sessFile && fs.existsSync(sessFile)) opts.storageState = sessFile;
  const ctx = await browser.newContext(opts);
  ctx._label = label;
  ctx._sessFile = sessFile;
  ctx._rec = { calls: [], console: [], pageErrors: [], failed: [], bodies: [] };
  ctx._token = null;
  return ctx;
}
export async function saveSession(ctx) {
  if (ctx._sessFile) await ctx.storageState({ path: ctx._sessFile });
}

const isApi = (u) => /\/v1\//.test(u) || /\/\.well-known\//.test(u);

/** Attach recorders to a page. `screen` is updated by the caller (rec.screen = "...") to tag calls. */
export function record(page, ctx) {
  const rec = ctx._rec;
  const started = new Map();
  page.on("console", (m) => {
    if (m.type() === "error" || m.type() === "warning") {
      const text = m.text();
      rec.console.push({ screen: rec.screen ?? "", type: m.type(), text: text.slice(0, 600), url: page.url() });
    }
  });
  page.on("pageerror", (e) => rec.pageErrors.push({ screen: rec.screen ?? "", text: String(e).slice(0, 600), url: page.url() }));
  page.on("request", (q) => { if (isApi(q.url())) started.set(q, Date.now()); });
  page.on("requestfailed", (q) => {
    if (!isApi(q.url())) return;
    rec.failed.push({ screen: rec.screen ?? "", method: q.method(), url: q.url().replace(CRM, ""), error: q.failure()?.errorText });
  });
  page.on("response", async (resp) => {
    const q = resp.request();
    const url = resp.url();
    if (!isApi(url)) return;
    const t0 = started.get(q) ?? Date.now();
    const entry = {
      at: new Date(t0).toISOString(),
      screen: rec.screen ?? "",
      method: q.method(),
      path: url.replace(CRM, "").replace(API, ""),
      status: resp.status(),
      ms: Date.now() - t0,
      type: resp.headers()["content-type"] ?? "",
    };
    let reqBody = null;
    try { const t = q.postData(); if (t && /json/.test(q.headers()["content-type"] ?? "")) reqBody = JSON.parse(t); } catch { /* binary */ }
    if (reqBody) entry.request = redact(reqBody);
    try {
      if (/json/.test(entry.type)) {
        const body = await resp.json();
        if (/\/v1\/auth\/(mfa\/totp|mfa\/email\/verify|refresh)$/.test(entry.path.split("?")[0]) && body?.access_token) {
          ctx._token = body.access_token; // in memory only, for API-level checks in this run
          ctx._mfa = body.mfa;
        }
        entry.keys = [...allKeys(body)].sort();
        entry.body = redact(body);
        if (entry.status >= 400) entry.excerpt = JSON.stringify(redact(body)).slice(0, 700);
      } else if (entry.status >= 400) {
        entry.excerpt = (await resp.text()).slice(0, 400);
      } else {
        entry.size = Number(resp.headers()["content-length"] ?? 0) || undefined;
      }
    } catch { /* body unavailable (download, redirect) */ }
    rec.calls.push(entry);
  });
  return rec;
}

/** Write the recorder of a context to OUT/<name>.json and return a short summary. */
export function dumpRec(ctx, name) {
  const rec = ctx._rec;
  const file = path.join(OUT, `${name}.json`);
  fs.writeFileSync(file, JSON.stringify(rec, null, 1));
  const bad = rec.calls.filter((c) => c.status >= 400);
  return { file, calls: rec.calls.length, failed: bad.length, console: rec.console.filter((c) => c.type === "error").length, pageErrors: rec.pageErrors.length };
}

export async function shot(page, name, { fullPage = true } = {}) {
  const file = path.join(OUT, `${name}.png`);
  await page.screenshot({ path: file, fullPage }).catch(async () => page.screenshot({ path: file }));
  return path.relative(R, file).replaceAll("\\", "/");
}

/** Waits until the CRM has no /v1 call in flight for `quietMs` (or `maxMs` passed). */
export async function settle(page, { quietMs = 1200, maxMs = 20000 } = {}) {
  const inflight = new Set();
  const on = (q) => { if (isApi(q.url())) inflight.add(q); };
  const off = (q) => inflight.delete(q);
  page.on("request", on);
  page.on("requestfinished", off);
  page.on("requestfailed", off);
  const t0 = Date.now();
  let quietSince = Date.now();
  while (Date.now() - t0 < maxMs) {
    await sleep(200);
    if (inflight.size > 0) quietSince = Date.now();
    else if (Date.now() - quietSince >= quietMs) break;
  }
  page.off("request", on);
  page.off("requestfinished", off);
  page.off("requestfailed", off);
}

// ---------------------------------------------------------------- sign-in through the CRM's own screen
/** Fills a controlled React input and checks the value stuck (the dev server hydrates late: an early value is reset). */
export async function fillStable(locator, value) {
  for (let i = 0; i < 10; i++) {
    await locator.fill(value);
    await sleep(400);
    if ((await locator.inputValue()) === value) return;
    await sleep(600);
  }
  throw new Error("input value does not stick");
}
/** Opens /login and waits until the form is hydrated (a typed value survives). */
export async function openLogin(page) {
  await page.goto(`${CRM}/login`, { waitUntil: "domcontentloaded" });
  await page.locator('input[type="email"]').first().waitFor({ timeout: 60000 });
  await page.waitForLoadState("networkidle", { timeout: 20000 }).catch(() => {});
  await sleep(800);
}

async function loginMessage(page) {
  return (await page.locator("main form p.text-sm.font-medium, main p.text-sm.font-medium").allInnerTexts().catch(() => [])).join(" | ");
}

/**
 * Signs `user` in on /login. method "totp" (mfa=true) or "email" (mfa=false; the code is read from the user's
 * mailbox). Returns {ok, message}. Waits and retries once on "too many attempts".
 */
export async function signInUI(page, user, { method = "totp", password = null } = {}) {
  const st = loadState()[user];
  for (let attempt = 0; attempt < 3; attempt++) {
    await openLogin(page);
    await fillStable(page.locator('input[type="email"]').first(), st.email);
    await fillStable(page.locator('input[type="password"]').first(), password ?? st.password);
    await page.getByRole("button", { name: "Continue" }).click();
    const chooser = page.getByText("How do you want to get your code?");
    await Promise.race([chooser.waitFor({ timeout: 20000 }).catch(() => {}), sleep(20000)]);
    if (!(await chooser.isVisible().catch(() => false))) {
      const msg = await loginMessage(page);
      if (/too many|try again/i.test(msg) && attempt < 2) { log(`  429 at sign-in (${user}): waiting 65 s`); await sleep(65000); continue; }
      return { ok: false, step: "password", message: msg };
    }
    if (method === "totp") {
      await page.getByRole("button", { name: "Authenticator app" }).click();
      const code = await freshTotp(user, st.totp_secret);
      await page.locator('input[autocomplete="one-time-code"]').fill(code);
    } else {
      const t0 = Date.now();
      await page.getByRole("button", { name: /Send code to my email/ }).click();
      await Promise.race([page.getByText("Enter the code from your email.").waitFor({ timeout: 20000 }).catch(() => {}), sleep(20000)]);
      if (!(await page.getByText("Enter the code from your email.").isVisible().catch(() => false))) {
        const msg = await loginMessage(page);
        if (/too many|try again/i.test(msg) && attempt < 2) { log(`  429 at code send (${user}): waiting 65 s`); await sleep(65000); continue; }
        return { ok: false, step: "send", message: msg };
      }
      const { code } = await latestCode(user, t0);
      await page.locator('input[autocomplete="one-time-code"]').fill(code);
    }
    await page.getByRole("button", { name: "Log in" }).click();
    const left = await page.waitForURL((u) => !u.pathname.startsWith("/login"), { timeout: 20000 }).then(() => true).catch(() => false);
    if (left) return { ok: true };
    const newPw = await page.getByText("Set a new password").isVisible().catch(() => false);
    if (newPw) return { ok: true, mustChangePassword: true };
    return { ok: false, step: "code", message: await loginMessage(page) };
  }
  return { ok: false, step: "retries", message: "rate limited" };
}

/** Opens the CRM home with the saved session; signs in (TOTP) when the saved cookie no longer works. */
export async function ensureSignedIn(page, ctx, user) {
  await page.goto(`${CRM}/`, { waitUntil: "domcontentloaded" });
  const onLogin = await page.waitForURL((u) => u.pathname.startsWith("/login"), { timeout: 12000 }).then(() => true).catch(() => false);
  if (!onLogin) {
    await settle(page);
    if (!page.url().includes("/login")) { await saveSession(ctx); return { reused: true }; }
  }
  const r = await signInUI(page, user, { method: "totp" });
  if (!r.ok) throw new Error(`sign-in failed for ${user}: ${r.step} ${r.message}`);
  await settle(page);
  await saveSession(ctx);
  return { reused: false };
}

/** API call with the access token the browser received (Bearer, through the :3100 proxy like the CRM). */
export async function apiCall(ctx, method, p, body, { raw = false, headers = {} } = {}) {
  const h = { ...headers };
  if (ctx._token) h.authorization = `Bearer ${ctx._token}`;
  let payload;
  if (body instanceof Buffer) payload = body;
  else if (body !== undefined) { h["content-type"] = "application/json"; payload = JSON.stringify(body); }
  const t0 = Date.now();
  const r = await fetch(`${CRM}${p}`, { method, headers: h, body: payload });
  const ms = Date.now() - t0;
  if (raw) return { status: r.status, ms, headers: Object.fromEntries(r.headers), buf: Buffer.from(await r.arrayBuffer()) };
  const text = await r.text();
  let json = null;
  try { json = JSON.parse(text); } catch { /* not json */ }
  return { status: r.status, ms, json, text: json ? null : text.slice(0, 500) };
}

export function writeJson(name, data) {
  const file = path.join(OUT, name);
  fs.writeFileSync(file, JSON.stringify(data, null, 1));
  return path.relative(R, file).replaceAll("\\", "/");
}
