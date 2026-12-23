// Test 7b: the FULL manual deals of 7a showed "No quote yet" (no automatic draft after 60 s). The salesperson
// presses "Request quote" on the deal page (POST /v1/deals/{id}/quotes): the backend builds the quote (§11.1).
// Checks the totals, VAT and the pcs + cartons display (#114), and what the probe deal (20,000 pcs) gets.
import fs from "node:fs";
import path from "node:path";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn, apiCall, SP } from "./crm_lib.mjs";

const FLOW = path.join(SP, "crm07_flow.json");
const flow = JSON.parse(fs.readFileSync(FLOW, "utf8"));
const saveFlow = () => fs.writeFileSync(FLOW, JSON.stringify(flow, null, 1));
const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 500)); };
const lineText = (l) => `${l.quantity} ${l.unit} x ${l.unit_price} = ${l.line_total}: ${l.description}`;

await launch();
const ctx = await newContext("flow-sales", { session: "e2esales" });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  rec.screen = "signin";
  await ensureSignedIn(page, ctx, "e2esales");
  for (const key of ["main", "probe"]) {
    rec.screen = `deal-${key}`;
    await page.goto(`${CRM}/deals/${flow[key].id}`, { waitUntil: "domcontentloaded" });
    await settle(page, { maxMs: 30000 });
    await sleep(1500);
    const before = await apiCall(ctx, "GET", `/v1/deals/${flow[key].id}/quotes`);
    if (Array.isArray(before.json) && before.json.length) {
      results[`${key}AlreadyHadQuote`] = before.json.length;
    } else {
      await page.getByRole("button", { name: "Request quote" }).click();
      await settle(page, { maxMs: 40000 });
      await sleep(2500);
    }
    const post = rec.calls.filter((c) => c.method === "POST" && /\/quotes$/.test(c.path)).at(-1);
    const q = await apiCall(ctx, "GET", `/v1/deals/${flow[key].id}/quotes`);
    const listed = Array.isArray(q.json) ? q.json[0] : null;
    const full = listed ? (await apiCall(ctx, 'GET', `/v1/quote-versions/${listed.id}`)).json : null;
    const v = listed ? { ...listed, lines: full?.lines ?? [] } : null;
    if (listed) results[`${key}ListLines`] = { listLines: listed.lines.length, versionLines: full?.lines?.length ?? null };
    const text = await page.locator("main").innerText();
    const quoteBox = (text.split("Quote\n")[1] ?? text).split("Requirement")[0];
    results[key] = { post: post ? { status: post.status, excerpt: post.excerpt } : null, quote: v ? { id: v.id, number: v.number, version: v.version_no, status: v.status, kind: v.kind, currency: v.currency, subtotal: v.subtotal, vat_rate: v.vat_rate, vat: v.vat_amount, total: v.total, delivery: v.delivery_time_text, incoterm: v.incoterm, valid_until: v.valid_until, payment_terms: v.payment_terms_text, lines: v.lines.map(lineText), line0: v.lines[0] } : null, quoteBoxText: quoteBox.replace(/\n+/g, " | ").slice(0, 1500) };
    if (key === "main") {
      step("main: Request quote -> the backend builds the draft", post?.status === 200 || post?.status === 201 || Boolean(v), { status: post?.status, excerpt: post?.excerpt });
      if (v) {
        flow.main.v1 = v.id;
        saveFlow();
        const l = v.lines[0];
        step("main: 60,000 x 0.38 = 22,800.00; VAT 5% 1,140.00; total 23,940.00 AED (§11.1, 50,000+ tier)", Number(l.quantity) === 60000 && Number(l.unit_price) === 0.38 && Number(l.line_total) === 22800 && Number(v.vat_amount) === 1140 && Number(v.total) === 23940 && v.currency === "AED", { line: lineText(l), subtotal: v.subtotal, vat: v.vat_amount, total: v.total });
        step("main: quote line has pcs + cartons data (#114)", /carton/i.test(JSON.stringify(l)), { lineKeys: Object.keys(l) });
        step("main: quote box on the deal page shows the cartons (#114 '60,000 pcs = 60 cartons of 1,000')", /carton/i.test(quoteBox), { quoteBox: quoteBox.replace(/\n+/g, " | ").slice(0, 400) });
        step("main: delivery time from the product (7-10 days), no payment terms (#7)", /7.10 working days/.test(v.delivery_time_text ?? "") && !v.payment_terms_text, { delivery: v.delivery_time_text, payment_terms: v.payment_terms_text });
        step("main: the deal page lists the quote lines (item, qty, unit price, total)", /Unit price/.test(quoteBox), { listLines: listed.lines.length, versionLines: v.lines.length, note: "GET /v1/deals/{id}/quotes answers lines: [] (as CRM_API.md shows); the lines are only in GET /v1/quote-versions/{id}, which the deal page does not call" });
        step("main: Approve / Ask for correction / Reject shown to the salesperson", await page.getByRole("button", { name: "Approve", exact: true }).isVisible().catch(() => false), {});
        results.shotMainQuote = await shot(page, "07b_main_quote_draft");
      }
    } else {
      const errBox = await page.getByRole("alert").innerText().catch(() => "");
      results.probeError = errBox.replace(/\n+/g, " | ");
      step("probe: 20,000 pcs priced from the 1,000-49,999 tier (0.42) the manager entered in the panel", Boolean(v) && Number(v.lines?.[0]?.unit_price) === 0.42, { status: post?.status, excerpt: post?.excerpt, unitPrice: v?.lines?.[0]?.unit_price, screen: errBox.replace(/\n+/g, " | ").slice(0, 300) });
      results.shotProbe = await shot(page, "07b_probe_quote_refused", { fullPage: false });
    }
  }
  const ib = await apiCall(ctx, "GET", "/v1/inbox");
  results.inboxApi = (ib.json ?? []).map((i) => `${i.kind} ${i.deal_number} ${i.title}`);
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 500) });
  await shot(page, "07b_error").catch(() => {});
}
results.failedCalls = rec.calls.filter((c) => c.status >= 400).map((c) => `${c.screen} ${c.method} ${c.path} ${c.status} ${c.excerpt ?? ""}`.slice(0, 400));
writeJson("07b_request_quote_results.json", results);
log(dumpRec(ctx, "07b_request_quote_rec"));
await saveSession(ctx);
await closeBrowser();
