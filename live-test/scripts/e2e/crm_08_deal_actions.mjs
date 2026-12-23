// Test 8: the other actions on a deal and a contact (SRS §7A, §16; 1 Dec decisions #98, #113, #100, #101, #124, #2),
// on the PROBE deal of 7a (20,000 pcs, no quote). Through the screens where they exist:
//  * the deal page as the salesperson: which buttons exist (follow-ups, per-channel takeover, notes, new deal);
//  * Mark lost (reason + note) as the salesperson, Reopen as the manager (authenticator), reassign and back;
//  * the contact on the Contacts screen;
// and, where the CRM has no screen, the backend operation through the CRM's own token, to tell "no screen" from
// "backend broken": follow-ups pause / resume, channel takeover / release, notifications, quote refresh, outdated
// quotes, offer decline (no open special price: 422 expected), for-sale switch read, ERP items.
import fs from "node:fs";
import path from "node:path";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn, apiCall, SP } from "./crm_lib.mjs";

const flow = JSON.parse(fs.readFileSync(path.join(SP, "crm07_flow.json"), "utf8"));
const results = { steps: [], noScreen: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 500)); };
const DEAL = flow.probe.id;
const toast = async (page) => (await page.locator('[aria-live="polite"]').innerText().catch(() => "")).trim();
const openDeal = async (page, id = DEAL) => { await page.goto(`${CRM}/deals/${id}`, { waitUntil: "domcontentloaded" }); await settle(page, { maxMs: 30000 }); await sleep(1500); };
const has = async (page, rx) => (await page.getByRole("button", { name: rx }).count()) > 0;

await launch();
const sctx = await newContext("actions-sales", { session: "e2esales" });
const spage = await sctx.newPage();
const srec = record(spage, sctx);
try {
  srec.screen = "signin";
  await ensureSignedIn(spage, sctx, "e2esales");
  // the buyer's acceptance e-mail of 7e arrived as "Sender not verified" (M8): where does the salesperson see it?
  srec.screen = "inbox";
  await spage.goto(`${CRM}/inbox`, { waitUntil: "domcontentloaded" });
  await settle(spage, { maxMs: 30000 });
  await sleep(1200);
  const inboxText = await spage.locator("main").innerText();
  const ib = await apiCall(sctx, "GET", "/v1/inbox");
  results.salesInboxApi = (ib.json ?? []).map((i) => `${i.kind} ${i.deal_number} ${i.title.slice(0, 80)}`);
  results.salesInboxScreen = inboxText.replace(/\n+/g, " | ").slice(0, 900);
  step("sales inbox lists the buyer's unverified e-mail on D-2026-00009 (M8)", (ib.json ?? []).some((i) => i.kind === "unverified_email" && i.deal_number === flow.main.number), { api: results.salesInboxApi.slice(0, 6), screenMentions: /not verified|unverified/i.test(inboxText) });
  results.shotSalesInbox = await shot(spage, "08_sales_inbox_unverified", { fullPage: false });

  srec.screen = "deal-buttons";
  await openDeal(spage);
  const buttons = (await spage.locator("main button").allInnerTexts()).map((t) => t.trim()).filter(Boolean);
  results.salesDealButtons = [...new Set(buttons)];
  const want = {
    "Pause / Resume follow-ups (#98)": /follow-?ups?/i,
    "Take over / release a channel (#113)": /take over|pause ai|hand back|release/i,
    "Add a note": /note/i,
    "Decline special price (#101)": /decline/i,
    "Delete this buyer's data (#124)": /delete.*buyer|erase/i,
    "Keep refreshing this quote (#100)": /refresh/i,
  };
  for (const [label, rx] of Object.entries(want)) {
    const present = await has(spage, rx);
    results.noScreen.push({ action: label, role: "sales", buttonOnDealPage: present });
  }
  step("sales deal page: no follow-ups pause/resume and no per-channel takeover button (#98, #113)", !(await has(spage, /follow-?ups?/i)) && !(await has(spage, /take over|pause ai/i)), { buttons: results.salesDealButtons });
  results.shotSalesButtons = await shot(spage, "08_sales_deal_buttons", { fullPage: false });

  // backend operations with no screen (sales token)
  const api = async (label, m, p, body) => {
    const r = await apiCall(sctx, m, p, body);
    const row = { label, call: `${m} ${p.replace(/[0-9a-f-]{36}/g, "{id}")}`, status: r.status, detail: r.json?.detail ?? (r.status < 300 ? undefined : r.text), keys: r.json && !Array.isArray(r.json) ? Object.keys(r.json).slice(0, 12) : undefined };
    results.api = [...(results.api ?? []), row];
    return r;
  };
  const p1 = await api("follow-ups pause", "POST", `/v1/deals/${DEAL}/followups/pause`);
  const d1 = (await apiCall(sctx, "GET", `/v1/deals/${DEAL}`)).json;
  step("backend: follow-ups pause works for the salesperson (no screen)", p1.status === 200 && Boolean(d1?.followups_paused_at), { status: p1.status, followups_paused_at: d1?.followups_paused_at });
  const p2 = await api("follow-ups resume", "POST", `/v1/deals/${DEAL}/followups/resume`);
  step("backend: follow-ups resume answers (422 'no sent quote' is the documented answer for this deal)", [200, 422].includes(p2.status), { status: p2.status, detail: p2.json?.detail });
  const t1 = await api("channel takeover email", "POST", `/v1/deals/${DEAL}/channels/takeover`, { channels: ["email"] });
  const d2 = (await apiCall(sctx, "GET", `/v1/deals/${DEAL}`)).json;
  step("backend: the salesperson takes the e-mail channel over (no screen)", t1.status === 200 && (d2?.taken_over_channels ?? []).includes("email"), { status: t1.status, detail: t1.json?.detail, taken_over_channels: d2?.taken_over_channels, ai_enabled: d2?.ai_enabled });
  await openDeal(spage);
  const afterTakeover = await spage.locator("main").innerText();
  step("deal page shows that the e-mail channel is taken over", /taken over|email.*paused|paused.*email/i.test(afterTakeover), { aiCard: (afterTakeover.match(/AI\n[^\n]*\n?[^\n]*/) ?? [""])[0].replace(/\n/g, " | ") });
  const t2 = await api("channel release", "POST", `/v1/deals/${DEAL}/channels/release`, { channels: null });
  const d3 = (await apiCall(sctx, "GET", `/v1/deals/${DEAL}`)).json;
  step("backend: release gives the channel back to the AI (no screen)", t2.status === 200 && (d3?.taken_over_channels ?? []).length === 0, { status: t2.status, taken_over_channels: d3?.taken_over_channels });
  const n = await api("notifications", "GET", "/v1/notifications");
  const items = n.json?.items ?? [];
  results.salesNotifications = items.slice(0, 8).map((x) => `${x.created_at?.slice(11, 19)} ${x.kind ?? ""} ${x.title ?? x.text ?? ""}`.slice(0, 160));
  step("backend: the salesperson has in-app notifications (no bell in the CRM)", n.status === 200, { status: n.status, count: items.length, unread: n.json?.unread });
  await api("offer decline as sales (manager / MD only)", "POST", `/v1/deals/${flow.main.id}/offer/decline`, { reason: "e2e" });
  await api("push public key", "GET", "/v1/push/public-key");

  // Mark lost through the screen
  srec.screen = "mark-lost";
  await openDeal(spage);
  await spage.getByRole("button", { name: "Mark lost" }).click();
  await spage.getByLabel("Reason").selectOption({ index: 1 }).catch(() => {});
  const reasons = await spage.getByLabel("Reason").locator("option").allInnerTexts();
  results.lostReasonsOffered = reasons;
  const dupIdx = reasons.findIndex((r) => /duplicate/i.test(r));
  if (dupIdx > 0) await spage.getByLabel("Reason").selectOption({ index: dupIdx });
  await spage.getByPlaceholder("Note (optional)").fill("Probe deal for the tier test (e2e)");
  await spage.getByRole("button", { name: "Mark lost" }).last().click();
  await settle(spage);
  await sleep(1200);
  const lost = srec.calls.filter((c) => c.screen === "mark-lost" && /\/stage$/.test(c.path)).at(-1);
  const dl = (await apiCall(sctx, "GET", `/v1/deals/${DEAL}`)).json;
  step("sales marks the probe deal LOST (reason duplicate + note) on the deal page", lost?.status === 200 && dl?.stage === "LOST", { status: lost?.status, stage: dl?.stage, lost_reason: dl?.lost_reason, excerpt: lost?.excerpt, toast: await toast(spage), reasons });
  step("a salesperson sees no Reopen on a LOST deal (manager / MD only)", !(await has(spage, /^Reopen$/)), {});
} catch (e) {
  step("script error (sales)", false, { error: String(e).slice(0, 500) });
  await shot(spage, "08_error_sales").catch(() => {});
}
log(dumpRec(sctx, "08_sales_rec"));
await saveSession(sctx);
await sctx.close();

// ---------------------------------------------------------------- manager: reopen, reassign, contact, no-screen reads
const mctx = await newContext("actions-manager", { session: "e2emanager" });
const mpage = await mctx.newPage();
const mrec = record(mpage, mctx);
try {
  mrec.screen = "signin";
  await ensureSignedIn(mpage, mctx, "e2emanager");
  mrec.screen = "reopen";
  await openDeal(mpage);
  const mButtons = [...new Set((await mpage.locator("main button").allInnerTexts()).map((t) => t.trim()).filter(Boolean))];
  results.managerLostDealButtons = mButtons;
  if (await has(mpage, /^Reopen$/)) {
    await mpage.getByRole("button", { name: "Reopen", exact: true }).click();
    await mpage.getByPlaceholder("Reason").fill("Reopened to test the actions (e2e)");
    await mpage.getByRole("button", { name: "Reopen", exact: true }).last().click();
    await settle(mpage);
    await sleep(1200);
  }
  const ro = mrec.calls.filter((c) => /\/reopen$/.test(c.path)).at(-1);
  const dr = (await apiCall(mctx, "GET", `/v1/deals/${DEAL}`)).json;
  step("manager (authenticator) reopens the LOST deal from the deal page", ro?.status === 200 && dr?.stage !== "LOST", { status: ro?.status, stage: dr?.stage, ai_enabled: dr?.ai_enabled, excerpt: ro?.excerpt, toast: await toast(mpage) });

  // reassign to the second salesperson and back (Owner select on the deal page)
  mrec.screen = "reassign";
  await openDeal(mpage);
  const sel = mpage.getByLabel("Reassign owner");
  const opts = await sel.locator("option").allInnerTexts().catch(() => []);
  results.reassignOptions = opts;
  if (opts.some((o) => /Salesperson Two/.test(o))) {
    await sel.selectOption({ label: opts.find((o) => /Salesperson Two/.test(o)) });
    await settle(mpage);
    await sleep(1200);
    const r1 = mrec.calls.filter((c) => /\/reassign$/.test(c.path)).at(-1);
    await openDeal(mpage);
    await mpage.getByLabel("Reassign owner").selectOption({ label: opts.find((o) => /^E2E Salesperson$/.test(o.trim())) ?? opts[0] });
    await settle(mpage);
    await sleep(1200);
    const r2 = mrec.calls.filter((c) => /\/reassign$/.test(c.path)).at(-1);
    step("manager reassigns the deal to E2E Salesperson Two and back (Owner select)", r1?.status === 200 && r2?.status === 200, { first: r1?.status, back: r2?.status, excerpt: r1?.excerpt ?? r2?.excerpt, toast: await toast(mpage) });
  } else step("Owner select lists the salespeople", false, { opts });
  results.shotManagerDeal = await shot(mpage, "08_manager_deal_after_reopen", { fullPage: false });

  // no-screen operations for the manager
  const api = async (label, m, p, body) => {
    const r = await apiCall(mctx, m, p, body);
    results.api = [...(results.api ?? []), { label, call: `${m} ${p.replace(/[0-9a-f-]{36}/g, "{id}")}`, status: r.status, detail: r.json?.detail ?? (r.status < 300 ? undefined : r.text), size: Array.isArray(r.json) ? r.json.length : Array.isArray(r.json?.items) ? r.json.items.length : undefined }];
    return r;
  };
  const od = await api("outdated quotes", "GET", "/v1/quotes/outdated");
  step("backend: the manager's 'quotes with outdated prices' list answers (no screen)", od.status === 200, { status: od.status });
  const qr = await api("quote refresh on", "PUT", `/v1/deals/${flow.main.id}/quote-refresh`, { enabled: true });
  const qr2 = await api("quote refresh off", "PUT", `/v1/deals/${flow.main.id}/quote-refresh`, { enabled: false });
  step("backend: 'keep refreshing this quote' switch on / off (no screen)", qr.status === 200 && qr2.status === 200, { on: qr.status, off: qr2.status, detail: qr.json?.detail });
  const ei = await api("ERP items", "GET", "/v1/catalogue/erp-items");
  step("backend: ERP items list for the manager (no screen; the Products screen shows ProductRow only)", ei.status === 200, { status: ei.status });
  await api("offer decline with no open special price", "POST", `/v1/deals/${DEAL}/offer/decline`, { reason: "e2e: nothing to decline" });
  const mn = await api("manager notifications", "GET", "/v1/notifications");
  results.managerNotifications = (mn.json?.items ?? []).slice(0, 8).map((x) => `${x.created_at?.slice(11, 19)} ${x.kind ?? ""} ${x.title ?? x.text ?? ""}`.slice(0, 160));

  // the contact
  mrec.screen = "contacts";
  await mpage.goto(`${CRM}/contacts`, { waitUntil: "domcontentloaded" });
  await settle(mpage, { maxMs: 30000 });
  await sleep(1200);
  const search = mpage.getByPlaceholder(/Search/i).first();
  await search.fill("E2E Buyer Two").catch(() => {});
  await sleep(800);
  await mpage.getByText("E2E Buyer Two").first().click().catch(() => {});
  await settle(mpage);
  await sleep(1200);
  const ctext = await mpage.locator("main").innerText();
  results.contactScreen = ctext.replace(/\n+/g, " | ").slice(0, 1500);
  step("Contacts: the buyer opens with company and deal(s)", /E2E Buyer Two/.test(ctext) && /D-2026-00009|E2E Packaging/.test(ctext), { company: /E2E Packaging/.test(ctext), deal: /D-2026-00009/.test(ctext) });
  results.shotContact = await shot(mpage, "08_contact_buyer_two", { fullPage: false });
} catch (e) {
  step("script error (manager)", false, { error: String(e).slice(0, 500) });
  await shot(mpage, "08_error_manager").catch(() => {});
}
log(dumpRec(mctx, "08_manager_rec"));
await saveSession(mctx);
writeJson("08_deal_actions_results.json", results);
await closeBrowser();
