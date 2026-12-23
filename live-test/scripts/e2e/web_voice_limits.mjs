// S3: voice with no voice server (the mic tap = the visitor's consent to talk, the site's "Enter the factory"),
// where the Turnstile widget sits, and a REAL 429 from the documented per-session / per-IP limits (D39), then what
// the visitor sees when a message is refused. No AI turn is spent: the limits refuse before the AI is called.
//   node live-test/scripts/e2e/web_voice_limits.mjs
import { launch, record, shot, writeJson, sleep, SITE, API } from './web_lib.mjs';
import { panelState, waitFor, saveTab } from './web_chat_lib.mjs';

const out = { when: new Date().toISOString() };
// 0. Turnstile: a session without a token is refused (no session is used: the check runs before the daily count)
{
  const r = await fetch(`${API}/v1/public/sessions`, { method: 'POST', headers: { 'content-type': 'application/json', origin: SITE }, body: JSON.stringify({ turnstile_token: '', language: 'en', voice_consent: false }) });
  out.session_without_token = { status: r.status, content_type: r.headers.get('content-type'), body: (await r.text()).slice(0, 300) };
}

const { browser, context } = await launch();
const page = await context.newPage();
await page.mouse.move(720, 450);
const rec = record(page);
await page.goto(SITE + '/', { waitUntil: 'load', timeout: 120_000 });
await page.waitForSelector('[data-assist]:not([hidden])', { timeout: 60_000 }).catch(() => {});
await sleep(1500);
out.before = { voiceLabel: (await panelState(page))?.voiceLabel, micVisible: await page.isVisible('[data-assist-mic]'), turnstileScriptLoadedBeforeUse: rec.other3p.length };

// 1. the mic, first tap: no session yet, so the tap starts one (with voice consent), then asks for a voice room
const t0 = Date.now();
await page.click('[data-assist-mic]');
const first = await waitFor(async () => { const s = await panelState(page); return s && ['unavailable', 'listening', 'speaking'].includes(s.voice) ? s : null; }, 60_000, 300);
out.first_tap = {
  ms: Date.now() - t0, voice_state: first?.voice, label: first?.voiceLabel, mic_pressed: await page.getAttribute('[data-assist-mic]', 'aria-pressed'),
  calls: rec.api.map((a) => ({ path: a.path, status: a.status, request: a.request, response: a.response })),
  console: rec.console.filter((c) => /voice|Arifa|livekit/i.test(c.text)).map((c) => `${c.type}: ${c.text.slice(0, 200)}`),
  whatsapp_offered: !!(await page.$('[data-assist] a.assist__wa')),
};
out.first_tap.screenshot = await shot(page, 'web_voice_01_first_tap');
// 2. second tap: the site now knows voice_available is false
const apiAt = rec.api.length;
await page.click('[data-assist-mic]');
await sleep(1500);
const second = await panelState(page);
out.second_tap = { voice_state: second?.voice, label: second?.voiceLabel, new_calls: rec.api.slice(apiAt).map((a) => `${a.method} ${a.path} ${a.status}`), mic_still_shown: await page.isVisible('[data-assist-mic]') };
// the session the tap started
out.session = await page.evaluate(() => { try { const s = JSON.parse(sessionStorage.getItem('arifa-api-session')); return { voice_available: s.voice_available, voice_consent: s.voice_consent, language: s.language, expires_at: s.expires_at }; } catch { return null; } });
// 3. the Turnstile widget the session start used
out.turnstile = await page.evaluate(() => {
  const b = document.getElementById('arifa-turnstile');
  if (!b) return { exists: false };
  const r = b.getBoundingClientRect();
  const f = b.querySelector('iframe');
  return { exists: true, style: b.getAttribute('style'), rect: { left: Math.round(r.left), top: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) }, iframes: b.querySelectorAll('iframe').length, iframe_src_host: f ? new URL(f.src).host : null, on_screen: r.right > 0 && r.left < innerWidth && r.bottom > 0 && r.top < innerHeight, hidden_input_with_token: !!b.querySelector('input[name="cf-turnstile-response"]') };
});
out.turnstile.network = rec.other3p.slice(0, 10);
out.turnstile.console = rec.console.filter((c) => /turnstile|cloudflare/i.test(c.text)).map((c) => `${c.type}: ${c.text.slice(0, 300)}`);
await saveTab(page, 'S3');

// 4. a REAL 429: a burst of page_view events on this session (each is cheap: it only saves the place), then the
// visitor types a message while the bucket is empty. The limits run before the AI, so no AI turn is spent.
const burst = await page.evaluate(async (api) => {
  const s = JSON.parse(sessionStorage.getItem('arifa-api-session'));
  const ctx = { path: '/', page: 'home', locale: 'en', enquiry_list: [], input: 'text' };
  const one = () => fetch(`${api}/v1/public/sessions/${s.session_id}/events`, { method: 'POST', headers: { 'content-type': 'application/json', authorization: `Bearer ${s.session_token}` }, body: JSON.stringify({ type: 'page_view', context: ctx }) })
    .then(async (r) => ({ status: r.status, ct: r.headers.get('content-type'), body: r.status === 429 ? (await r.text()).slice(0, 300) : null, retry_after: r.headers.get('retry-after') }));
  const res = await Promise.all(Array.from({ length: 32 }, one));
  return { statuses: res.map((r) => r.status), first_429: res.find((r) => r.status === 429) || null };
}, API);
out.real_429_burst = { ...burst, counts: burst.statuses.reduce((m, s) => ({ ...m, [s]: (m[s] || 0) + 1 }), {}) };
const conAt = rec.console.length;
const apiAt2 = rec.api.length;
await page.fill('#assist-text', 'Hello, do you make aluminium foil rolls?');
await page.press('#assist-text', 'Enter');
await waitFor(() => rec.console.slice(conAt).find((c) => c.text.startsWith('[Arifa]')), 30_000);
await sleep(6000);
const after429 = await panelState(page);
out.message_while_limited = {
  calls: rec.api.slice(apiAt2).map((a) => ({ path: a.path, status: a.status, response: a.response })),
  console: rec.console.slice(conAt).map((c) => `${c.type}: ${c.text.slice(0, 200)}`),
  panel_last_lines: after429?.log?.slice(-2), voice_label: after429?.voiceLabel,
};
out.message_while_limited.screenshot = await shot(page, 'web_limits_01_real_429');
// the documented advice: wait and retry once
await sleep(62_000);
out.retry_after_wait = { note: 'not re-sent: a retry would spend a real AI turn; the bucket refill is checked with one cheap page_view event' };
out.retry_after_wait.event_status = await page.evaluate(async (api) => { const s = JSON.parse(sessionStorage.getItem('arifa-api-session')); const r = await fetch(`${api}/v1/public/sessions/${s.session_id}/events`, { method: 'POST', headers: { 'content-type': 'application/json', authorization: `Bearer ${s.session_token}` }, body: JSON.stringify({ type: 'page_view', context: { path: '/', page: 'home', locale: 'en', enquiry_list: [], input: 'text' } }) }); return r.status; }, API);
out.console_errors = rec.console.filter((c) => c.type === 'error').map((c) => c.text.slice(0, 200));
out.page_errors = rec.pageErrors;
writeJson('voice_limits.json', out);
console.log(JSON.stringify(out, null, 1).slice(0, 6000));
await browser.close();
