// Test 7a: the core sales flow, part 1. The CRM has no "new deal" screen, so two deals are made the way crm_04a
// does (POST /v1/deals with the CRM's own sales token, #103):
//  * MAIN: 60,000 pcs of 8325-01 (ac-8325 variant) for e2ebuyer2@kairoxaitech.com (local Stalwart mailbox);
//  * PROBE: 20,000 pcs of the same item, to see which price tier the backend uses after tiers were added one by
//    one in the product panel (crm_05: only the newest valid_from counts as the current price list).
// Then the backend-built draft (§11.1: totals, VAT, units in pcs + cartons, #114) and the screens: pipeline, deal
// page, inbox.
import fs from "node:fs";
import path from "node:path";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn, apiCall, SP } from "./crm_lib.mjs";

const FLOW = path.join(SP, "crm07_flow.json");
const flow = fs.existsSync(FLOW) ? JSON.parse(fs.readFileSync(FLOW, "utf8")) : {};
const saveFlow = () => fs.writeFileSync(FLOW, JSON.stringify(flow, null, 1));
const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 500)); };
const SKU = "8325-01-ARF-1X1000-PCS";
const lineText = (l) => `${l.quantity} ${l.unit} x ${l.unit_price} = ${l.line_total}: ${l.description}`;

async function waitQuotes(ctx, dealId, secs = 60) {
  for (let i = 0; i < secs / 2; i++) {
    const q = await apiCall(ctx, "GET", `/v1/deals/${dealId}/quotes`);
    if (Array.isArray(q.json) && q.json.length) return q.json;
    await sleep(2000);
  }
  return [];
}

await launch();
const ctx = await newContext("flow-sales", { session: "e2esales" });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  rec.screen = "signin";
  await ensureSignedIn(page, ctx, "e2esales");
  step("salesperson signed in (authenticator session)", ctx._mfa === true, { mfa: ctx._mfa });

  for (const [key, qty, email, name, company] of [["main", 60000, "e2ebuyer2@kairoxaitech.com", "E2E Buyer Two", "E2E Packaging Trading LLC"], ["probe", 20000, "e2ebuyer3@kairoxaitech.com", "E2E Probe Buyer", "E2E Probe Foods LLC"]]) {
    if (!flow[key]) {
      const body = { product_text: `8325 aluminium container (CRM e2e ${key}, 2 Dec)`, product_sku: SKU, quantity: qty, email, name, company, delivery_country: "AE", delivery_city: "Dubai" };
      const created = await apiCall(ctx, "POST", "/v1/deals", body);
      const d = created.json ?? {};
      step(`POST /v1/deals creates the ${key} deal (${qty} pcs)`, created.status === 201, { status: created.status, number: d.number, stage: d.stage, qualification: d.qualification, ai_enabled: d.ai_enabled, open_request: d.open_request, missing: d.missing_fields, detail: d.detail });
      if (created.status !== 201) continue;
      flow[key] = { id: d.id, number: d.number, qty, email };
      saveFlow();
    }
  }
  if (!flow.main) throw new Error("main deal not created");

  // the backend-built drafts
  for (const key of ["main", "probe"]) {
    if (!flow[key]) continue;
    const quotes = await waitQuotes(ctx, flow[key].id, key === "main" ? 60 : 30);
    const v = quotes[0];
    const det = await apiCall(ctx, "GET", `/v1/deals/${flow[key].id}`);
    results[`${key}Deal`] = { stage: det.json?.stage, qualification: det.json?.qualification, open_request: det.json?.open_request, ai_enabled: det.json?.ai_enabled, missing: det.json?.missing_fields, requirement: det.json?.requirements?.[0], currency: det.json?.currency };
    results[`${key}Quote`] = v ? { versions: quotes.length, id: v.id, number: v.number, status: v.status, kind: v.kind, currency: v.currency, subtotal: v.subtotal, vat_rate: v.vat_rate, vat_amount: v.vat_amount, total: v.total, total_aed: v.total_aed, delivery: v.delivery_time_text, incoterm: v.incoterm, valid_until: v.valid_until, validity_days: v.validity_days, payment_terms: v.payment_terms_text, lines: v.lines?.map(lineText), lineKeys: v.lines?.[0] ? Object.keys(v.lines[0]) : [], keys: Object.keys(v) } : null;
    if (key === "main") {
      step("main: the backend drafted the quote", Boolean(v), results.mainQuote ?? {});
      if (v) {
        flow.main.v1 = v.id;
        saveFlow();
        const l = v.lines[0];
        const okTotals = l && Number(l.quantity) === 60000 && Number(l.unit_price) === 0.38 && Number(l.line_total) === 22800 && Number(v.subtotal) === 22800 && Number(v.vat_rate) === 5 && Number(v.vat_amount) === 1140 && Number(v.total) === 23940 && v.currency === "AED";
        step("main: tier 50,000+ list price, line = 60,000 x 0.38 = 22,800.00, VAT 5% = 1,140.00, total 23,940.00 AED (§11.1)", okTotals, { line: l && lineText(l), subtotal: v.subtotal, vat: v.vat_amount, total: v.total });
        const cartonInfo = JSON.stringify(l ?? {}).match(/carton/i);
        step("main: the quote line carries pcs + cartons (#114: '60,000 pcs = 60 cartons of 1,000', carton price)", Boolean(cartonInfo), { lineKeys: Object.keys(l ?? {}), description: l?.description, unit: l?.unit });
        step("main: no payment wording in the quote (#7)", !v.payment_terms_text, { payment_terms_text: v.payment_terms_text, delivery: v.delivery_time_text });
      }
    } else {
      step("probe: 20,000 pcs should be priced from the 1,000-49,999 tier (0.42) the manager entered", Boolean(v) && Number(v.lines?.[0]?.unit_price) === 0.42, { quote: v ? results.probeQuote.lines : "no quote drafted", stage: results.probeDeal.stage, open_request: results.probeDeal.open_request, qualification: results.probeDeal.qualification });
    }
  }
  // the deal's tasks for the probe (Pricing needed?)
  if (flow.probe) {
    const tl = await apiCall(ctx, "GET", `/v1/deals/${flow.probe.id}/timeline`);
    results.probeTimeline = (tl.json?.items ?? []).map((t) => `${t.at?.slice(11, 19)} ${t.actor_type ?? ""} ${t.kind}: ${t.summary}`).slice(0, 12);
  }

  // ---------------------------------------------------------------- screens
  rec.screen = "pipeline";
  await page.goto(`${CRM}/pipeline`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(1500);
  const board = await page.locator("main").innerText();
  step("pipeline board shows the new deals (with no 'New deal' button)", board.includes("E2E Buyer Two") || board.includes(flow.main.number), { hasMain: board.includes(flow.main.number) || board.includes("E2E Buyer Two"), hasProbe: board.includes("E2E Probe Buyer"), newDealButton: await page.getByRole("button", { name: /new deal|add deal|create deal/i }).count() });
  results.shotPipeline = await shot(page, "07a_pipeline", { fullPage: false });

  rec.screen = "deal";
  await page.goto(`${CRM}/deals/${flow.main.id}`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(2000);
  const main = await page.locator("main").innerText();
  results.dealPageText = main.replace(/\n+/g, " | ").slice(0, 3500);
  step("deal page: buyer, company, requirement and the quote", /E2E Buyer Two/.test(main) && /Requirement/.test(main) && /Quote/.test(main), { company: /E2E Packaging Trading/.test(main), email: /e2ebuyer2@/.test(main), qty: /60,000/.test(main) });
  step("deal page: quote shows pcs and cartons", /carton/i.test(main), { qtyLine: (main.match(/60,000[^\n]*/) ?? [""])[0] });
  const approve = await page.getByRole("button", { name: "Approve", exact: true }).isVisible().catch(() => false);
  step("deal page: the salesperson can approve the draft (Approve visible)", approve, {});
  results.shotDeal = await shot(page, "07a_deal_main_sales");
  const newFields = { followUps: /follow-?ups?/i.test(main), takeoverChannels: /whatsapp|email/i.test(main) && /take over/i.test(main), openRequest: /open request|pricing needed/i.test(main), qualification: /qualification|\bbasic\b|\bfull\b/i.test(main), notes: /note/i.test(main) };
  results.dealNewFieldsShown = newFields;

  if (flow.probe) {
    rec.screen = "deal-probe";
    await page.goto(`${CRM}/deals/${flow.probe.id}`, { waitUntil: "domcontentloaded" });
    await settle(page, { maxMs: 30000 });
    await sleep(1500);
    results.probePageText = (await page.locator("main").innerText()).replace(/\n+/g, " | ").slice(0, 2000);
    results.shotProbe = await shot(page, "07a_deal_probe_sales", { fullPage: false });
  }

  rec.screen = "inbox";
  await page.goto(`${CRM}/inbox`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(1500);
  const inbox = await page.locator("main").innerText();
  results.inboxText = inbox.replace(/\n+/g, " | ").slice(0, 1200);
  step("inbox lists the quote to approve for the salesperson", inbox.includes(flow.main.number), {});
  const ib = await apiCall(ctx, "GET", "/v1/inbox");
  results.inboxApi = (ib.json ?? []).map((i) => `${i.kind} ${i.deal_number} ${i.title}`);
  const dash = await apiCall(ctx, "GET", "/v1/dashboards/salesperson");
  results.dashboardWaiting = dash.json?.waiting_for_me ?? dash.json?.board?.waiting_for_me ?? JSON.stringify(dash.json).slice(0, 300);
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 500) });
  await shot(page, "07a_error").catch(() => {});
}
results.flow = flow;
results.failedCalls = rec.calls.filter((c) => c.status >= 400).map((c) => `${c.screen} ${c.method} ${c.path} ${c.status} ${c.excerpt ?? ""}`.slice(0, 400));
results.consoleErrors = rec.console.filter((c) => c.type === "error").map((c) => `${c.screen}: ${c.text.slice(0, 200)}`).slice(0, 10);
writeJson("07a_deal_create_results.json", results);
log(dumpRec(ctx, "07a_deal_create_rec"));
await saveSession(ctx);
await closeBrowser();
