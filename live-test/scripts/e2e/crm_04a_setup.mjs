// Test 3 (part A): test data for the core sales flow. The CRM has no "new deal" screen (POST /v1/deals is not
// called by the CRM), so the deal is created through the documented API (CRM_API.md "POST /v1/deals", #103) with
// the access token the CRM itself received for e2esales. Then the deal is opened in the CRM: pipeline, deal page,
// inbox, timeline, and the automatic quote draft.
import fs from "node:fs";
import path from "node:path";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn, apiCall, SP } from "./crm_lib.mjs";

const FLOW = path.join(SP, "crm_flow_state.json");
const flow = fs.existsSync(FLOW) ? JSON.parse(fs.readFileSync(FLOW, "utf8")) : {};
const saveFlow = () => fs.writeFileSync(FLOW, JSON.stringify(flow, null, 1));
const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 500)); };

await launch();
const ctx = await newContext("flow-sales", { session: "e2esales" });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  rec.screen = "signin";
  await ensureSignedIn(page, ctx, "e2esales");
  if (!ctx._token) throw new Error("no access token captured");

  if (!flow.dealId) {
    // 1. a quotable product with price tiers (prefer one linked to a website product)
    const prods = await apiCall(ctx, "GET", "/v1/products?quotable=true");
    const list = Array.isArray(prods.json) ? prods.json : [];
    results.quotableProducts = list.length;
    const ordered = [...list.filter((p) => p.cms_product_id && p.is_active), ...list.filter((p) => !p.cms_product_id && p.is_active)];
    let chosen = null;
    let checked = 0;
    for (const p of ordered.slice(0, 40)) {
      const t = await apiCall(ctx, "GET", `/v1/products/${p.id}/price-tiers`);
      checked++;
      const tiers = Array.isArray(t.json) ? t.json : [];
      if (tiers.length) { chosen = { product: p, tiers }; break; }
    }
    step("a quotable product with price tiers exists", Boolean(chosen), { quotable: list.length, checked, sku: chosen?.product.sku, name: chosen?.product.name, tiers: chosen?.tiers.length, carton: chosen?.product.carton_qty, moq: chosen?.product.moq, unit: chosen?.product.unit });
    if (!chosen) throw new Error("no priced product");
    const tier = chosen.tiers[0];
    let qty = Math.max(Number(tier.min_qty) || 0, Number(chosen.product.moq) || 0, 1);
    const carton = Number(chosen.product.carton_qty) || 0;
    if (carton > 0) qty = Math.ceil(qty / carton) * carton + carton; // whole cartons, a little above the tier start
    if (tier.max_qty && qty > Number(tier.max_qty)) qty = Number(tier.min_qty);
    flow.product = { id: chosen.product.id, sku: chosen.product.sku, name: chosen.product.name, unit: chosen.product.unit, carton, listPrice: tier.list_price, tierMin: tier.min_qty, tierMax: tier.max_qty, currency: tier.currency };
    flow.quantity = qty;

    // 2. the deal, by hand (#103), as the salesperson
    const body = { product_text: `${chosen.product.name} (CRM e2e test 2 Dec)`, product_sku: chosen.product.sku, quantity: qty,
      email: "e2ebuyer3@kairoxaitech.com", name: "E2E CRM Buyer", company: "E2E CRM Trading LLC", delivery_country: "AE", delivery_city: "Dubai" };
    const created = await apiCall(ctx, "POST", "/v1/deals", body);
    const d = created.json ?? {};
    step("POST /v1/deals creates the deal (manual deal, #103)", created.status === 201, { status: created.status, number: d.number, stage: d.stage, qualification: d.qualification, owner: d.owner_user_id, open_request: d.open_request, missing: d.missing_fields, detail: d.detail });
    if (created.status !== 201) throw new Error("deal not created");
    flow.dealId = d.id;
    flow.dealNumber = d.number;
    flow.createdAt = new Date().toISOString();
    flow.createResponseKeys = Object.keys(d);
    saveFlow();
  }

  // 3. wait for the automatic quote draft (the backend builds it, §11.1)
  let quotes = null;
  for (let i = 0; i < 30; i++) {
    const q = await apiCall(ctx, "GET", `/v1/deals/${flow.dealId}/quotes`);
    quotes = q.json;
    if (Array.isArray(quotes) && quotes.length) break;
    await sleep(2000);
  }
  const v = Array.isArray(quotes) ? quotes[0] : null;
  step("the backend drafted the quote", Boolean(v), { versions: Array.isArray(quotes) ? quotes.length : quotes, status: v?.status, kind: v?.kind, currency: v?.currency, subtotal: v?.subtotal, total: v?.total, delivery: v?.delivery_time_text, lines: v?.lines?.map((l) => `${l.quantity} ${l.unit} x ${l.unit_price} = ${l.line_total}: ${l.description}`) });
  if (v) { flow.versionId = v.id; saveFlow(); }

  // 4. the CRM screens
  rec.screen = "pipeline";
  await page.goto(`${CRM}/pipeline`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(1200);
  const card = page.getByText(flow.dealNumber ?? "E2E CRM Buyer").first();
  const onBoard = await page.getByText("E2E CRM Buyer").first().isVisible().catch(() => false);
  step("the new deal is on the pipeline board", onBoard, { number: flow.dealNumber });
  results.pipelineShot = await shot(page, "04a_pipeline", { fullPage: false });

  rec.screen = "deal";
  await page.goto(`${CRM}/deals/${flow.dealId}`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(2000);
  const main = await page.locator("main").innerText();
  results.dealText = main.slice(0, 4000);
  results.dealShot = await shot(page, "04a_deal_sales");
  step("deal page shows buyer, company, requirement and the quote", /E2E CRM Buyer/.test(main) && /Quote/.test(main) && /Requirement/.test(main), { hasCompany: /E2E CRM Trading/.test(main), hasEmail: /e2ebuyer3@/.test(main) });
  const approveBtn = await page.getByRole("button", { name: "Approve", exact: true }).isVisible().catch(() => false);
  const needDelivery = await page.getByText("Select a delivery date to approve this quotation.").isVisible().catch(() => false);
  step("approval actions on the deal page for the owner", approveBtn, { approveVisible: approveBtn, needsDeliveryFirst: needDelivery });
  const newFields = { followUps: /follow-?ups? (paused|resume|pause)/i.test(main), takeoverChannels: /taken over|take over (whatsapp|email)/i.test(main), openRequest: /open request|pricing needed/i.test(main), qualification: /\bbasic\b|\bfull\b|qualification/i.test(main) };
  results.dealNewFieldsShown = newFields;

  rec.screen = "inbox";
  await page.goto(`${CRM}/inbox`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(1200);
  const inbox = await page.locator("main").innerText();
  step("inbox lists the quote to approve", inbox.includes(flow.dealNumber ?? "~~") || /E2E CRM Buyer/.test(inbox), { excerpt: inbox.slice(0, 600) });
  results.inboxShot = await shot(page, "04a_inbox_sales", { fullPage: false });

  // timeline and deal detail as the API returns them (for the contract check and the screen comparison)
  const det = await apiCall(ctx, "GET", `/v1/deals/${flow.dealId}`);
  results.dealDetail = { status: det.status, stage: det.json?.stage, qualification: det.json?.qualification, open_request: det.json?.open_request, taken_over_channels: det.json?.taken_over_channels, followups_paused_at: det.json?.followups_paused_at, missing_fields: det.json?.missing_fields, ai_enabled: det.json?.ai_enabled, contact_keys: Object.keys(det.json?.contact ?? {}) };
  const tl = await apiCall(ctx, "GET", `/v1/deals/${flow.dealId}/timeline`);
  results.timeline = (tl.json?.items ?? []).map((t) => `${t.at?.slice(11, 19)} ${t.actor_type ?? ""} ${t.channel ?? ""} ${t.kind}: ${t.summary}`);
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 500) });
  await shot(page, "04a_error").catch(() => {});
}
writeJson("04a_setup_results.json", results);
log(dumpRec(ctx, "04a_setup_rec"));
await saveSession(ctx);
await closeBrowser();
