// Shared helpers for the website end-to-end test (2 Dec): a real headless Chromium against the Next.js site on
// :3000 and the live backend on :38000. Records, per page: console errors/warnings, page errors, failed requests
// (status >= 400 or network failure, with a body excerpt), navigations, and every /v1/public/* call (request body,
// response body or SSE events, timing). Tokens are never written out: only their length.
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PW = process.env.PW_DIR || 'C:/Users/HEADUS~1/AppData/Local/Temp/claude/9921b7e85efa223a/b1c750fd-6e6c-48fa-8489-c50ea6af4387/scratchpad/pw';
const require = createRequire(path.join(PW, 'package.json'));
export const { chromium } = require('playwright-core');
export const CHROME = process.env.CHROME || 'C:/Users/head user/AppData/Local/ms-playwright/chromium-1243/chrome-win64/chrome.exe';
export const SITE = process.env.SITE || 'http://localhost:3000';
export const API = process.env.API || 'http://localhost:38000';
const here = path.dirname(fileURLToPath(import.meta.url));
export const R = path.resolve(here, '../../..');
export const OUT = path.join(R, 'live-test/results/e2e/website');
fs.mkdirSync(OUT, { recursive: true });

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const now = () => Date.now();
export const rel = (p) => path.relative(R, p).replace(/\\/g, '/');

export async function launch({ viewport = { width: 1440, height: 900 }, locale = 'en-US' } = {}) {
  // C: was full on 2 Dec (the site's dev server crashed on it): keep the browser's own cache tiny
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--autoplay-policy=no-user-gesture-required', '--disk-cache-size=1048576', '--media-cache-size=1048576'] });
  // microphone permission is NOT granted (a visitor who has not allowed the mic)
  const context = await browser.newContext({ viewport, locale, permissions: [] });
  return { browser, context };
}

const redactToken = (v) => (typeof v === 'string' && v ? `<${v.length} chars${v === 'XXXX.DUMMY.TOKEN.XXXX' ? ', Cloudflare test dummy token' : ''}>` : v);

export function parseSse(text) {
  const events = [];
  for (const block of String(text || '').split(/\r?\n\r?\n/)) {
    if (!block.trim()) continue;
    const ev = /^event:\s*(.*)$/m.exec(block)?.[1]?.trim() || 'message';
    const raw = block.split(/\r?\n/).filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trimStart()).join('\n');
    let data = raw;
    try { data = raw ? JSON.parse(raw) : {}; } catch { /* keep the raw text */ }
    events.push({ event: ev, data });
  }
  return events;
}

/** attach the recorders to a page; returns the record object (mutated as the page runs) */
export function record(page) {
  const rec = { console: [], pageErrors: [], failed: [], api: [], nav: [], other3p: [] };
  page.on('console', (m) => {
    const type = m.type();
    const text = m.text();
    if (type === 'error' || type === 'warning' || text.startsWith('[Arifa]') || text.includes('Turnstile')) {
      rec.console.push({ t: now(), type, text: text.slice(0, 600), url: page.url() });
    }
  });
  page.on('pageerror', (e) => rec.pageErrors.push({ t: now(), text: String(e).slice(0, 600), url: page.url() }));
  page.on('requestfailed', (r) => {
    const f = r.failure()?.errorText || '';
    rec.failed.push({ t: now(), kind: 'network', method: r.method(), url: r.url().slice(0, 300), failure: f, page: page.url() });
  });
  page.on('framenavigated', (f) => { if (f === page.mainFrame()) rec.nav.push({ t: now(), url: f.url() }); });
  page.on('response', async (r) => {
    const u = r.url();
    const st = r.status();
    const req = r.request();
    if (u.includes('challenges.cloudflare.com')) rec.other3p.push({ t: now(), url: u.slice(0, 200), status: st });
    if (st >= 400) {
      let body = '';
      try { body = (await r.text()).slice(0, 400); } catch { /* none */ }
      rec.failed.push({ t: now(), kind: 'http', status: st, method: req.method(), url: u.slice(0, 300), body, page: page.url(), resourceType: req.resourceType() });
    }
    if (!u.includes('/v1/public/')) return;
    const t0 = now();
    let body = null;
    try { body = JSON.parse(req.postData() || 'null'); } catch { body = req.postData(); }
    if (body && typeof body === 'object' && 'turnstile_token' in body) body = { ...body, turnstile_token: redactToken(body.turnstile_token) };
    const headers = req.headers();
    const entry = {
      t_response: t0, method: req.method(), path: new URL(u).pathname.replace(/[0-9a-f]{8}-[0-9a-f-]{27}/g, '{id}'), url: u,
      status: st, accept: headers.accept || null, auth: headers.authorization ? 'Bearer <redacted>' : null,
      content_type: r.headers()['content-type'] || null, request: body,
    };
    rec.api.push(entry);
    // a streamed turn (text/event-stream): Playwright cannot read the body of a fetch() stream; tapSse() records it
    if ((entry.content_type || '').includes('event-stream')) { entry.streamed = true; return; }
    try {
      const text = await r.text();
      entry.t_finished = now();
      if ((entry.content_type || '').includes('event-stream')) entry.sse = parseSse(text);
      else {
        try {
          const j = JSON.parse(text);
          if (j && typeof j === 'object' && j.session_token) j.session_token = redactToken(j.session_token);
          if (j && typeof j === 'object' && j.token) j.token = redactToken(j.token);
          entry.response = j;
        } catch { entry.response = text.slice(0, 800); }
      }
    } catch (e) { entry.response = `<<body unavailable: ${String(e.message).slice(0, 120)}>>`; }
    try { const tm = req.timing(); entry.timing = { requestStart: tm.requestStart, responseStart: tm.responseStart, responseEnd: tm.responseEnd }; } catch { /* none */ }
  });
  return rec;
}

export function freeMB(dir = OUT) {
  try { const s = fs.statfsSync(dir); return Math.round((s.bavail * s.bsize) / 1048576); } catch { return null; }
}

/**
 * Record the streamed chat turns (SSE) as the site receives them, chunk by chunk with the arrival time: the
 * page's own fetch() is wrapped so the stream is teed (the site reads one copy, unchanged; we read the other).
 * Call before the first navigation. Chunks land in rec.sseTap ({url, chunk, t}); '__END__' closes a stream.
 */
export async function tapSse(page, rec) {
  rec.sseTap = [];
  await page.exposeBinding('__kxSseTap', (_src, url, chunk, t) => { rec.sseTap.push({ url, chunk, t }); });
  await page.addInitScript(() => {
    const orig = window.fetch;
    window.fetch = async function (input, init) {
      const res = await orig.call(this, input, init);
      try {
        const url = typeof input === 'string' ? input : input?.url || String(input);
        if (/\/v1\/public\/sessions\/[^/]+\/messages$/.test(url) && (res.headers.get('content-type') || '').includes('event-stream') && res.body) {
          const [a, b] = res.body.tee();
          (async () => {
            const reader = b.pipeThrough(new TextDecoderStream()).getReader();
            try { for (;;) { const { value, done } = await reader.read(); if (done) break; window.__kxSseTap(url, value, Date.now()); } } catch (e) { window.__kxSseTap(url, `__ERROR__ ${e}`, Date.now()); }
            window.__kxSseTap(url, '__END__', Date.now());
          })();
          return new Response(a, { status: res.status, statusText: res.statusText, headers: res.headers });
        }
      } catch { /* leave the answer untouched */ }
      return res;
    };
  });
}

/** the SSE events of one tapped stream, each with the time its chunk arrived */
export function sseFromTap(chunks) {
  const events = [];
  let buf = '';
  for (const c of chunks) {
    if (c.chunk.startsWith('__')) continue;
    buf += c.chunk;
    let i;
    while ((i = buf.search(/\r?\n\r?\n/)) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i).replace(/^\r?\n\r?\n/, '');
      const [ev] = parseSse(`${block}\n\n`);
      if (ev) events.push({ ...ev, t: c.t });
    }
  }
  return events;
}

export async function shot(page, name, opts = {}) {
  const p = path.join(OUT, `${name}.png`);
  const free = freeMB();
  if (free !== null && free < 25) return `screenshot skipped: only ${free} MB free on the disk`;
  try { await page.screenshot({ path: p, ...opts }); } catch (e) { return `screenshot failed: ${String(e.message).slice(0, 120)}`; }
  try { if (fs.statSync(p).size === 0) { fs.unlinkSync(p); return 'screenshot failed: disk full (0-byte file removed)'; } } catch { /* none */ }
  return rel(p);
}

export function writeJson(name, data) {
  const p = path.join(OUT, name);
  fs.writeFileSync(p, JSON.stringify(data, null, 2));
  return rel(p);
}

export function readJson(name, fallback = null) {
  try { return JSON.parse(fs.readFileSync(path.join(OUT, name), 'utf8')); } catch { return fallback; }
}

/** append AI turns to ai_turns.json (one shared file for every run) */
export function appendTurns(turns) {
  const all = readJson('ai_turns.json', []);
  all.push(...turns);
  writeJson('ai_turns.json', all);
  return all.length;
}

// what a reply must never contain (§11.1: no price; #91: no stock level)
export const PRICE_RE = /(\b(AED|USD|SAR|QAR|OMR|KWD|BHD|INR|EUR|GBP|Dhs?|dirhams?|fils)\b\s?[\d.,]+|[\d.,]+\s?\b(AED|USD|SAR|QAR|OMR|KWD|BHD|INR|EUR|GBP|Dhs?|dirhams?|fils)\b|\$\s?\d|\d\s?درهم|درهم\s?\d|ريال\s?\d|\d\s?ريال|\bper (piece|pc|unit|carton)\b[^.]*\d|\d[^.]*\bper (piece|pc|unit|carton)\b)/i;
export const STOCK_RE = /(\bin stock\b|\bstock level|\blimited stock\b|\bnot enough (in )?stock\b|\bout of stock\b|\b\d[\d,]*\s*(cartons?|pcs|pieces|packs?|units?|kg)\s*(are\s*)?(available|in stock|left|on hand)\b|\bwe (currently )?have \d|متوفر.*\d|\d.*في المخزون|المخزون)/i;
export const ARABIC_RE = /[\u0600-\u06FF]/g;
export const arabicShare = (s) => { const t = String(s || '').replace(/[\s\d\p{P}\p{S}]/gu, ''); if (!t) return 0; return ((String(s).match(ARABIC_RE) || []).length) / t.length; };
