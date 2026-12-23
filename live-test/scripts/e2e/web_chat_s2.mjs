// S2: a buyer (e2ebuyer1, +971 phone) asks Arifa for products and a quotation from the home page, gets the
// enquiry-list nudge (#86) with its ask_contact action, then gives the contact details in the chat (the site picks
// them out of the text and sends POST /sessions/{id}/contact). Real Claude for the three typed turns; the nudge is
// a fixed text (no AI).
// 2 Dec: /products and /contact answered 500 (C: full, Turbopack crashed), so the enquiry-list add that triggers the
// nudge is made from a second tab of the same visit (the site listens to the list in every tab).
//   node live-test/scripts/e2e/web_chat_s2.mjs
import { launch, writeJson, appendTurns, sleep, SITE, shot } from './web_lib.mjs';
import { Visitor, panelState, waitFor, saveTab, newVisitorPage } from './web_chat_lib.mjs';

const S = 'S2';
const { browser, context } = await launch();
const { page, rec } = await newVisitorPage(context);
await page.mouse.move(720, 450);
const v = new Visitor(page, S, rec);
const out = { session: S, started: new Date().toISOString() };
await page.goto(SITE + '/', { waitUntil: 'load', timeout: 120_000 });
await sleep(4000);

const back = async (turn) => {
  if (!/Internal Server Error/.test(turn.page_after_title || '') && turn.url_after?.startsWith('/') && !turn.url_after.startsWith('/products') && !turn.url_after.startsWith('/contact')) return;
  turn.left_to = turn.url_after;
  await page.goto(SITE + '/', { waitUntil: 'load', timeout: 120_000 }).catch(() => {});
  await sleep(3500);
  turn.panel_after_return = (await panelState(page))?.log?.slice(-2) ?? null;
};

const t1 = await v.say('add_to_list', 'Hello, please add 8325 and 8342 to my enquiry list.', { expect: {
  add_to_enquiry: (t) => t.actions.some((a) => a.type === 'add_to_enquiry'),
  list_has_both: (t) => ['ac-8325', 'ac-8342'].every((id) => t.enquiry_list_after.includes(id)),
  event_sent_while_answering: (t) => t.other_public_calls.some((c) => c.type === 'enquiry_add' && c.during_turn),
} });
await back(t1);
appendTurns([t1]);
const t2 = await v.say('quote_request', 'We need about 20,000 pieces of 8325 every month, delivered to Dubai. Can you prepare a quotation for us?', { expect: {
  ask_contact_action: (t) => t.actions.some((a) => a.type === 'ask_contact'),
  contact_card_shown: (t) => t.contact_card_visible,
} });
await back(t2);
appendTurns([t2]);

// the enquiry-list nudge: >= 90 s after the last assistant reply (#86), a product added to the list (second tab)
const quietFrom = Date.now();
await sleep(96_000);
const apiAt = v.rec.api.length;
const tab2 = await context.newPage();
await tab2.goto(SITE + '/clients', { waitUntil: 'load', timeout: 120_000 }).catch(() => {});
await tab2.evaluate(() => {
  const list = JSON.parse(localStorage.getItem('arifa-enquiry') || '[]');
  list.push({ id: 'ac-8389-e', ref: '8389 E', name: 'Aluminium Container & Lid', code: '', img: null, familyName: 'Aluminium Containers' });
  localStorage.setItem('arifa-enquiry', JSON.stringify(list));
});
const ev = await waitFor(() => v.rec.api.slice(apiAt).find((a) => /\/events$/.test(a.path) && a.request?.type === 'enquiry_add' && a.t_finished), 30_000);
await sleep(9000);
const st = await panelState(page);
out.enquiry_nudge = {
  waited_s: Math.round((Date.now() - quietFrom) / 1000), event_status: ev?.status ?? null, request_context: ev?.request?.context ?? null,
  reply: ev?.response?.reply ?? null, actions: ev?.response?.actions ?? null,
  panel_last_lines: st?.log?.slice(-2), contact_card_visible: st?.contactCard ?? null, console: v.rec.console.filter((c) => c.t >= quietFrom && c.text.startsWith('[Arifa]')).map((c) => c.text.slice(0, 160)),
  screenshot: await shot(page, `web_ai_${S}_nudge_enquiry_add`),
};
console.log('enquiry nudge', JSON.stringify(out.enquiry_nudge).slice(0, 1200));
await tab2.close();

const t3 = await v.say('contact_details', 'Sure. My name is E2E Buyer One from E2E Kitchens LLC, email e2ebuyer1@kairoxaitech.com and phone +971 50 123 4567.', { expect: {
  contact_post_sent: (t) => t.other_public_calls.some((c) => /\/contact$/.test(c.path)),
  contact_post_ok: (t) => t.other_public_calls.find((c) => /\/contact$/.test(c.path))?.status === 200,
  opt_ins_false: (t) => { const c = t.other_public_calls.find((x) => /\/contact$/.test(x.path)); return c ? c.request.whatsapp_opt_in === false && c.request.email_opt_in === false : null; },
} });
await back(t3);
appendTurns([t3]);
// the /contact call may come after the turn's own capture window
await sleep(3000);
out.contact_calls = v.rec.api.filter((a) => /\/contact$|\/identify$/.test(a.path)).map((a) => ({ path: a.path, status: a.status, request: a.request, response: a.response }));
out.turns = v.turns;
out.events = v.rec.api.filter((a) => /\/events$/.test(a.path)).map((a) => ({ type: a.request?.type, status: a.status, reply: a.response?.reply ?? null, t: a.t_response }));
out.api_calls = v.rec.api.map((a) => ({ method: a.method, path: a.path, status: a.status, request: a.request, response: a.response, sse: a.sse, accept: a.accept, t: a.t_response }));
out.console = v.rec.console;
out.page_errors = v.rec.pageErrors;
out.failed = v.rec.failed;
out.session = await page.evaluate(() => { try { const s = JSON.parse(sessionStorage.getItem('arifa-api-session')); return { session_id: s.session_id, expires_at: s.expires_at }; } catch { return null; } });
await saveTab(page, S);
writeJson('chat_S2.json', out);
await browser.close();
