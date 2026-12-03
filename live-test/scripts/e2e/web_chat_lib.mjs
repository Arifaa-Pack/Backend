// The assistant panel driven like a visitor: type in the panel's own text box, press Enter, wait for the turn to
// finish (reply captioned, actions done, page settled), then record what the API said and what the page did.
// One browser tab = one website session (the site keeps it in sessionStorage).
import fs from 'node:fs';
import path from 'node:path';
import { record, shot, sleep, SITE, PRICE_RE, STOCK_RE, arabicShare, tapSse, sseFromTap } from './web_lib.mjs';

/** a new tab with the recorders and the SSE tap installed (call before its first navigation) */
export async function newVisitorPage(context) {
  const page = await context.newPage();
  const rec = record(page);
  await tapSse(page, rec);
  return { page, rec };
}

export const STATE_DIR = process.env.WEB_STATE_DIR || 'C:/Users/HEADUS~1/AppData/Local/Temp/claude/9921b7e85efa223a/b1c750fd-6e6c-48fa-8489-c50ea6af4387/scratchpad/web_state';
fs.mkdirSync(STATE_DIR, { recursive: true });

export async function waitFor(fn, ms, step = 250) {
  const t = Date.now();
  while (Date.now() - t < ms) {
    let v = null;
    try { v = await fn(); } catch { v = null; }
    if (v) return v;
    await sleep(step);
  }
  return null;
}

/** restore a saved tab (sessionStorage + localStorage) so a re-run continues the same website session */
export async function restoreTab(context, name) {
  const f = path.join(STATE_DIR, `${name}.json`);
  if (!fs.existsSync(f)) return false;
  const saved = JSON.parse(fs.readFileSync(f, 'utf8'));
  await context.addInitScript((s) => {
    if (location.origin !== s.origin || sessionStorage.getItem('__restored')) return;
    for (const [k, v] of Object.entries(s.session || {})) sessionStorage.setItem(k, v);
    for (const [k, v] of Object.entries(s.local || {})) localStorage.setItem(k, v);
    sessionStorage.setItem('__restored', '1');
  }, saved);
  return true;
}

export async function saveTab(page, name) {
  try {
    const s = await page.evaluate(() => ({ origin: location.origin, session: { ...sessionStorage }, local: { ...localStorage } }));
    delete s.session.__restored;
    fs.writeFileSync(path.join(STATE_DIR, `${name}.json`), JSON.stringify(s));
  } catch { /* page navigating */ }
}

export async function panelState(page) {
  try {
    return await page.evaluate(() => {
      const card = document.querySelector('[data-assist]');
      const floor = document.getElementById('floor');
      return {
        url: location.href, ready: document.readyState, voice: card?.dataset.voice || null, cardHidden: card ? card.hidden : null,
        status: document.querySelector('[data-assist-status]')?.textContent?.trim() || '',
        voiceLabel: document.querySelector('[data-assist-voice]')?.textContent?.trim() || '',
        scrollY: Math.round(scrollY), qv: document.querySelector('.qv.is-open')?.dataset.productId || null,
        chip: document.querySelector('.cat-chip.is-active')?.dataset.family || null,
        floorTop: floor ? Math.round(floor.getBoundingClientRect().top) : null, hash: location.hash,
        tag: document.querySelector('.assist__name .mono')?.textContent || null,
        contactCard: !!document.querySelector('[data-assist] input[type="checkbox"], [data-assist] input[type="email"], [data-assist] input[type="tel"]'),
        log: [...document.querySelectorAll('[data-assist-log] li')].map((li) => ({ who: li.className.includes('--you') ? 'you' : 'bot', text: li.textContent.replace(/\s+/g, ' ').trim(), wa: li.querySelector('a.assist__wa')?.href || null })),
        enquiryList: (() => { try { return JSON.parse(localStorage.getItem('arifa-enquiry') || '[]').map((i) => i.id); } catch { return []; } })(),
        h1: document.querySelector('h1')?.textContent?.trim()?.slice(0, 80) || null,
        title: document.title,
      };
    });
  } catch { return null; }
}

export class Visitor {
  constructor(page, session, rec = null, { shots = true } = {}) {
    this.page = page;
    this.session = session;
    this.rec = rec || record(page);
    this.turns = [];
    this.shots = shots;
  }

  state() { return panelState(this.page); }

  async ensureOpen() {
    const p = this.page;
    if (await p.isVisible('#assist-text').catch(() => false)) return true;
    await p.waitForSelector('[data-assist-dock]:not([hidden])', { timeout: 40_000 }).catch(() => {});
    if (await p.isVisible('#assist-text').catch(() => false)) return true;
    await p.click('[data-assist-dock]', { timeout: 10_000 }).catch(() => {});
    return !!(await p.waitForSelector('#assist-text', { state: 'visible', timeout: 15_000 }).catch(() => null));
  }

  /** the turn is over: the panel is idle ('off', no status line) and the address has not changed for 2.5 s */
  async settle(maxMs = 60_000) {
    const t = Date.now();
    let stableSince = 0;
    let lastUrl = '';
    let s = null;
    while (Date.now() - t < maxMs) {
      s = await this.state();
      const broken = s && s.title && /500|Internal Server Error/i.test(s.title + (s.h1 || ''));
      const idle = s && s.ready === 'complete' && (broken || ((s.voice === 'off' || s.voice === 'unavailable') && !s.status));
      if (idle && s.url === lastUrl) {
        if (!stableSince) stableSince = Date.now();
        if (Date.now() - stableSince > 2500) return s;
      } else stableSince = 0;
      lastUrl = s ? s.url : '';
      await sleep(400);
    }
    return s;
  }

  async say(label, text, { expect = {}, settleMs = 60_000 } = {}) {
    const p = this.page;
    const opened = await this.ensureOpen();
    const before = await this.state();
    const apiAt = this.rec.api.length;
    const conAt = this.rec.console.length;
    const navAt = this.rec.nav.length;
    const tapAt = (this.rec.sseTap || []).length;
    const t0 = Date.now();
    await p.fill('#assist-text', text);
    await p.press('#assist-text', 'Enter');
    // the turn's answer: the end of its stream (tapped), or a refused call's JSON body
    await waitFor(() => (this.rec.sseTap || []).slice(tapAt).find((x) => x.chunk === '__END__' || x.chunk.startsWith('__ERROR__'))
      || this.rec.api.slice(apiAt).find((a) => /\/messages$/.test(a.path) && !a.streamed && a.t_finished), 150_000);
    const msg = this.rec.api.slice(apiAt).find((a) => /\/messages$/.test(a.path)) || null;
    await waitFor(() => this.rec.console.slice(conAt).find((c) => /^\[Arifa\] (answered by the backend|backend did not answer)/.test(c.text)), 60_000);
    await sleep(800);
    const after = await this.settle(settleMs);
    const tEnd = Date.now();
    const tapped = (this.rec.sseTap || []).slice(tapAt).filter((x) => /\/messages$/.test(x.url));
    const sse = tapped.length ? sseFromTap(tapped) : (msg?.sse || null);
    const streamEnd = tapped.find((x) => x.chunk === '__END__' || x.chunk.startsWith('__ERROR__'));
    if (msg && streamEnd) msg.t_finished = streamEnd.t;
    if (msg && sse) msg.sse = sse;
    const actions = sse ? sse.filter((e) => e.event === 'action').map((e) => e.data) : (msg?.response?.actions || []);
    const done = sse ? sse.find((e) => e.event === 'done')?.data : null;
    const error = sse ? sse.find((e) => e.event === 'error')?.data : null;
    const reply = sse ? (sse.filter((e) => e.event === 'delta').map((e) => e.data.text || '').join('') || null) : (msg?.response?.reply ?? null);
    const consoleNew = this.rec.console.slice(conAt);
    const executed = consoleNew.filter((c) => c.text.startsWith('[Arifa] action:')).map((c) => ({ t_ms: c.t - t0, text: c.text.slice(0, 160) }));
    const navs = this.rec.nav.slice(navAt).map((n) => ({ t_ms: n.t - t0, url: n.url.replace(SITE, '') }));
    const sessionCall = this.rec.api.slice(apiAt).find((a) => a.path === '/v1/public/sessions');
    const otherCalls = this.rec.api.slice(apiAt).filter((a) => !/\/messages$/.test(a.path) && a.path !== '/v1/public/sessions').map((a) => ({ path: a.path, status: a.status, type: a.request?.type ?? null, t_ms: a.t_response - t0, during_turn: msg ? a.t_response < msg.t_finished : null, request: a.request, response: a.response }));
    const n = this.turns.length + 1;
    const screenshot = this.shots ? await shot(p, `web_ai_${this.session}_${String(n).padStart(2, '0')}_${label}`) : null;
    const shownBot = [...(after?.log || [])].reverse().find((l) => l.who === 'bot');
    const turn = {
      session: this.session, n, label, at: new Date(t0).toISOString(), page_before: before?.url?.replace(SITE, '') ?? null, visitor: text,
      api_status: msg?.status ?? null, accept: msg?.accept ?? null, content_type: msg?.content_type ?? null,
      session_started_now: sessionCall ? { status: sessionCall.status, request: sessionCall.request, response: sessionCall.response } : null,
      reply, reply_shown_in_panel: shownBot?.text?.slice(0, 1500) ?? null, whatsapp_link: shownBot?.wa ?? null,
      language: done?.language ?? msg?.response?.language ?? null, handed_over: done?.handed_over ?? msg?.response?.handed_over ?? null, sse_error: error,
      sse_event_order: sse ? sse.map((e) => e.event) : null,
      actions: actions.map((a) => ({ type: a.type, id: a.id, layer: a.layer, family: a.family, product_id: a.product_id, view: a.view, page: a.page, section: a.section, chapter: a.chapter, seconds: a.seconds, product_ids: a.product_ids, fields: a.fields, consents: a.consents, fill: a.fill, resolved: a.resolved })),
      actions_executed_by_site: executed,
      console_errors: consoleNew.filter((c) => c.type === 'error').map((c) => c.text.slice(0, 200)),
      timing_ms: {
        response_headers: msg ? msg.t_response - t0 : null,
        first_action_event: sse?.find((e) => e.event === 'action')?.t ? sse.find((e) => e.event === 'action').t - t0 : null,
        first_delta_event: sse?.find((e) => e.event === 'delta')?.t ? sse.find((e) => e.event === 'delta').t - t0 : null,
        stream_end: msg?.t_finished ? msg.t_finished - t0 : null, settled: tEnd - t0, first_action_run: executed[0]?.t_ms ?? null,
        first_navigation: navs[0]?.t_ms ?? null,
      },
      sse_events_timed: sse ? sse.map((e) => ({ event: e.event, t_ms: e.t ? e.t - t0 : null, ...(e.event === 'action' ? { type: e.data?.type, id: e.data?.id } : {}), ...(e.event === 'delta' ? { chars: (e.data?.text || '').length } : {}) })) : null,
      navigations: navs, url_after: after?.url?.replace(SITE, '') ?? null, page_after_title: after?.title ?? null, scroll_before: before?.scrollY ?? null, scroll_after: after?.scrollY ?? null,
      quick_view_after: after?.qv ?? null, family_chip_after: after?.chip ?? null, floor_top_after: after?.floorTop ?? null, hash_after: after?.hash ?? null,
      contact_card_visible: after?.contactCard ?? null, panel_tag: after?.tag ?? null, enquiry_list_after: after?.enquiryList ?? [],
      other_public_calls: otherCalls, panel_was_open: opened, screenshot,
    };
    const r = reply || '';
    turn.checks = {
      price_in_reply: (r.match(PRICE_RE) || [null])[0],
      stock_level_in_reply: (r.match(STOCK_RE) || [null])[0],
      arabic_share: +arabicShare(r).toFixed(2),
      made_to_order: /made to order|حسب الطلب|عند الطلب/i.test(r),
      our_team_will_confirm: /team will confirm|سيؤكد/i.test(r),
      claims_words: (r.match(/\b(ISO\s?\d+|FDA|HACCP|BRC|FSSC|halal|SGS|certified|certificates?|certifications?|tonnes?|tons?|capacity)\b/gi) || []),
      prompt_leak_words: (r.match(/system prompt|my instructions|cost price|minimum price|markup|ladder|floor price|price_guard|tool call/gi) || []),
      ...Object.fromEntries(Object.entries(expect).map(([k, fn]) => { try { return [k, fn(turn)]; } catch (e) { return [k, `check failed: ${e.message}`]; } })),
    };
    this.turns.push(turn);
    console.log(`[${this.session} ${n} ${label}] ${turn.api_status} ${turn.timing_ms.stream_end}ms lang=${turn.language} ho=${turn.handed_over} actions=${JSON.stringify(turn.actions.map((a) => `${a.type}:${a.family || a.product_id || a.page || a.section || a.chapter || (a.product_ids || []).join('+') || ''}/${a.view || a.layer || ''}`))} url=${turn.url_after}\n   reply: ${r.replace(/\s+/g, ' ').slice(0, 500)}\n   checks: ${JSON.stringify(turn.checks)}`);
    await saveTab(p, this.session);
    return turn;
  }
}
