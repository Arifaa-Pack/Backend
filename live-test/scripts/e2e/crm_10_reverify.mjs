// Test 10 (re-check after the backend fixes of 2 Dec, WP-E4 / WP-E5), on the rebuilt image:
// 1. the manager adds the 1,000-49,999 tier of 8325-01 in the product panel's way (POST, no date): it joins the
//    price list in force, so the price list lists two CURRENT tiers (CRM-01);
// 2. the salesperson requests the quote of the probe deal (20,000 pcs of 8325-01): priced from that tier, not 422;
// 3. the salesperson's "waiting for me" equals the items of their inbox they must act on (CRM-04).
import { launch, closeBrowser, newContext, record, dumpRec, log, writeJson, ensureSignedIn, apiCall, SP } from "./crm_lib.mjs";
import fs from "node:fs";
import path from "node:path";

const PRODUCT = "01a236d4-7c10-73f3-8c61-c387de0c8fe8"; // 8325-01-ARF-1X1000-PCS
const flow = JSON.parse(fs.readFileSync(path.join(SP, "crm07_flow.json"), "utf8"));
const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 400)); };

await launch();
try {
  // 1. manager (authenticator session): add the tier without a date
  const mctx = await newContext("reverify-manager", { session: "e2emanager" });
  const mpage = await mctx.newPage();
  const mrec = record(mpage, mctx);
  await ensureSignedIn(mpage, mctx, "e2emanager");
  const before = await apiCall(mctx, "GET", `/v1/products/${PRODUCT}/price-tiers`);
  results.tiersBefore = before.json;
  let tiers = Array.isArray(before.json) ? before.json : [];
  if (!tiers.some((t) => t.status === "current" && Number(t.min_qty) === 1000)) {
    const add = await apiCall(mctx, "POST", `/v1/products/${PRODUCT}/price-tiers`, { min_qty: "1000", max_qty: "49999", list_price: "0.42", min_price: "0.38" });
    step("manager adds the 1,000-49,999 tier with no date: 201", add.status === 201, { status: add.status, body: JSON.stringify(add.json).slice(0, 200) });
    tiers = (await apiCall(mctx, "GET", `/v1/products/${PRODUCT}/price-tiers`)).json;
  }
  const current = tiers.filter((t) => t.status === "current").map((t) => `${Number(t.min_qty)}-${t.max_qty ? Number(t.max_qty) : "open"} @ ${t.list_price}`);
  step("price list: two CURRENT tiers in one version (1,000-49,999 and 50,000+), superseded ones hidden (CRM-01)",
    current.length === 2 && new Set(tiers.filter((t) => t.status === "current").map((t) => t.valid_from)).size === 1 && !tiers.some((t) => t.status === "superseded"),
    { current, statuses: tiers.map((t) => t.status) });
  dumpRec(mctx, "10_reverify_manager_rec");

  // 2. salesperson: the probe deal's quote (20,000 pcs)
  const sctx = await newContext("reverify-sales", { session: "e2esales" });
  const spage = await sctx.newPage();
  record(spage, sctx);
  await ensureSignedIn(spage, sctx, "e2esales");
  const existing = await apiCall(sctx, "GET", `/v1/deals/${flow.probe.id}/quotes`);
  let quote = Array.isArray(existing.json) && existing.json.length ? existing.json[0] : null;
  if (!quote) {
    const req = await apiCall(sctx, "POST", `/v1/deals/${flow.probe.id}/quotes`, {});
    results.requestQuote = { status: req.status, body: JSON.stringify(req.json).slice(0, 300) };
    quote = (await apiCall(sctx, "GET", `/v1/deals/${flow.probe.id}/quotes`)).json?.[0] ?? null;
  }
  const full = quote ? (await apiCall(sctx, "GET", `/v1/quote-versions/${quote.id}`)).json : null;
  const line = full?.lines?.[0];
  step("probe deal: 20,000 pcs of 8325-01 priced from the 1,000-49,999 tier (0.42), not 422 outside the tiers",
    Boolean(line) && Number(line.quantity) === 20000 && Number(line.unit_price) === 0.42,
    { request: results.requestQuote, line: line ? { quantity: line.quantity, unit_price: line.unit_price, line_total: line.line_total } : null });

  // 3. waiting for me vs the inbox
  const board = await apiCall(sctx, "GET", "/v1/dashboards/salesperson");
  const inbox = await apiCall(sctx, "GET", "/v1/inbox");
  const toAct = (inbox.json ?? []).filter((i) => !["buyer_message", "unverified_email"].includes(i.kind));
  step("dashboard 'waiting for me' = the inbox items to act on (CRM-04)", board.json?.waiting_for_me === toAct.length,
    { waiting_for_me: board.json?.waiting_for_me, inbox: (inbox.json ?? []).map((i) => i.kind) });
  dumpRec(sctx, "10_reverify_sales_rec");
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 400) });
} finally {
  writeJson("10_reverify_results.json", results);
  await closeBrowser();
}
