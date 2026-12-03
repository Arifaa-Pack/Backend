// What the visitor sees when the backend refuses, fails, is slow or hands over (WEBSITE_API.md §4), driven on the
// real site with the API answers simulated in the browser (Playwright request interception): no real session, no
// AI turn. Each case is a fresh tab (a fresh simulated session).
//   node live-test/scripts/e2e/web_failures_mock.mjs
import { launch, record, shot, writeJson, sleep, SITE, API } from './web_lib.mjs';
import { panelState, waitFor } from './web_chat_lib.mjs';

const CORS = { 'access-control-allow-origin': SITE, 'access-control-allow-headers': '*', 'access-control-allow-methods': 'POST, OPTIONS', 'access-control-expose-headers': '*' };
const problem = (status, detail, reason = null) => ({ status, headers: { ...CORS, 'content-type': 'application/problem+json' }, body: JSON.stringify({ type: 'about:blank', title: detail, status, detail, ...(reason ? { reason } : {}) }) });
const sse = (events) => ({ status: 200, headers: { ...CORS, 'content-type': 'text/event-stream', 'cache-control': 'no-store' }, body: events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join('') });
const fakeSession = { session_id: '0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12', session_token: 'mock.session.token', expires_at: new Date(Date.now() + 7200_000).toISOString(), language: 'en', voice_available: false };

const CASES = [
  { name: '429_message', message: () => problem(429, 'too many requests; slow down') },
  { name: '503_message', message: () => problem(503, 'the assistant is busy; please continue on WhatsApp') },
  { name: 'sse_error_503', message: () => sse([['error', { status: 503, code: 'unavailable', message: 'the assistant is busy' }]]) },
  { name: 'network_down', message: 'abort' },
  { name: 'handed_over_true', message: () => sse([['delta', { text: 'Thank you, our sales team will take it from here.' }], ['done', { language: 'en', handed_over: true }]]) },
  { name: 'reply_null', message: () => sse([['done', { language: 'en', handed_over: false }]]) },
  { name: 'turnstile_blocked', blockTurnstile: true, message: () => sse([['delta', { text: 'never reached' }], ['done', { language: 'en', handed_over: false }]]) },
  { name: 'slow_25s_and_two_more_messages', delayMs: 25_000, extraTexts: ['second message typed while waiting', 'third message typed while waiting'], message: () => sse([['delta', { text: 'Here is the slow answer.' }], ['done', { language: 'en', handed_over: false }]]) },
  { name: 'silent_50s_watchdog', delayMs: 50_000, message: () => sse([['delta', { text: 'too late' }], ['done', { language: 'en', handed_over: false }]]) },
];

const results = [];
const { browser, context } = await launch();
for (const c of CASES) {
  const page = await context.newPage();
  await page.mouse.move(720, 450);
  const rec = record(page);
  const seen = [];
  if (c.blockTurnstile) await page.route('https://challenges.cloudflare.com/**', (r) => r.abort('blockedbyclient'));
  await page.route(`${API}/v1/public/**`, async (route) => {
    const req = route.request();
    const u = new URL(req.url());
    seen.push({ t: Date.now(), method: req.method(), path: u.pathname });
    if (req.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS });
    if (u.pathname === '/v1/public/sessions') return route.fulfill({ status: 201, headers: { ...CORS, 'content-type': 'application/json' }, body: JSON.stringify(fakeSession) });
    if (u.pathname.endsWith('/events')) return route.fulfill({ status: 200, headers: { ...CORS, 'content-type': 'application/json' }, body: JSON.stringify({ reply: null, actions: [] }) });
    if (u.pathname.endsWith('/messages')) {
      if (c.delayMs) await sleep(c.delayMs);
      if (c.message === 'abort') return route.abort('connectionrefused');
      return route.fulfill(c.message()).catch(() => {});
    }
    return route.fulfill({ status: 404, headers: CORS, body: '' });
  });
  await page.goto(SITE + '/', { waitUntil: 'load', timeout: 120_000 });
  await page.waitForSelector('#assist-text', { state: 'visible', timeout: 60_000 }).catch(() => {});
  await sleep(1200);
  const conAt = rec.console.length;
  const t0 = Date.now();
  await page.fill('#assist-text', 'Do you make aluminium foil rolls?');
  await page.press('#assist-text', 'Enter');
  const during = [];
  if (c.extraTexts) {
    await sleep(3000);
    for (const x of c.extraTexts) { await page.fill('#assist-text', x); await page.press('#assist-text', 'Enter'); await sleep(1500); }
  }
  if (c.delayMs) {
    await sleep(8000);
    const s = await panelState(page);
    during.push({ at_ms: Date.now() - t0, voice: s?.voice, label: s?.voiceLabel, status: s?.status, last: s?.log?.slice(-2), input_enabled: await page.isEnabled('#assist-text') });
    during.push({ screenshot: await shot(page, `web_fail_${c.name}_waiting`) });
  }
  const answered = await waitFor(() => rec.console.slice(conAt).find((m) => /^\[Arifa\] (answered by the backend|backend did not answer)/.test(m.text)), (c.delayMs || 0) + 70_000);
  await sleep((c.extraTexts ? 30_000 : 0) + 7000);
  const s = await panelState(page);
  const msgCalls = seen.filter((x) => x.path.endsWith('/messages') && x.method === 'POST');
  results.push({
    case: c.name, ms_until_answer: answered ? answered.t - t0 : null, console: rec.console.slice(conAt).filter((m) => m.text.startsWith('[Arifa]')).map((m) => m.text.slice(0, 160)),
    panel_last_lines: s?.log?.slice(-3), whatsapp_link: s?.log?.slice(-2).map((l) => l.wa).find(Boolean) || null, voice_label: s?.voiceLabel, panel_tag: s?.tag,
    message_posts: msgCalls.length, during, api_calls: seen.map((x) => `${x.method} ${x.path}`), session_posts: seen.filter((x) => x.path === '/v1/public/sessions' && x.method === 'POST').length,
    screenshot: await shot(page, `web_fail_${c.name}`),
  });
  console.log(`${c.name}: ${JSON.stringify(results.at(-1)).slice(0, 700)}`);
  await page.close();
}
await browser.close();
writeJson('failures_mock.json', { when: new Date().toISOString(), note: 'API answers simulated with Playwright interception on the real site (home page); no real session or AI turn', results });
