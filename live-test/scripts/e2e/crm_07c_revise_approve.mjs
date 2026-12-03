// Test 7c: editing the quote, a below-minimum price and the approvals (SRS §11.3, §12, D3, #14, require_human_mfa).
//  1. sales opens Revise on the deal page: does the form offer the line (quantity / unit price)? (7b: the deal
//     page gets no lines from GET /v1/deals/{id}/quotes)
//  2. the quantity edit and the below-minimum price go through POST /v1/deals/{id}/quotes/revise with the CRM's
//     own sales token when the form cannot (said in the results)
//  3. the manager signed in with an e-mailed code tries to approve the special price: must be refused (403)
//  4. the manager signed in with the authenticator app approves it on the deal page
//  5. the salesperson approves the quote on the deal page: the backend sends it to the buyer
import fs from "node:fs";
import path from "node:path";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn, signInUI, apiCall, SP } from "./crm_lib.mjs";

const FLOW = path.join(SP, "crm07_flow.json");
const flow = JSON.parse(fs.readFileSync(FLOW, "utf8"));
const saveFlow = () => fs.writeFileSync(FLOW, JSON.stringify(flow, null, 1));
const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 500)); };
const DEAL = flow.main.id;
const toast = async (page) => (await page.locator('[aria-live="polite"]').innerText().catch(() => "")).trim();
async function newest(ctx) {
  const q = await apiCall(ctx, "GET", `/v1/deals/${DEAL}/quotes`);
  const v = q.json?.[0];
  if (!v) return null;
  const full = (await apiCall(ctx, "GET", `/v1/quote-versions/${v.id}`)).json;
  return { id: v.id, version: v.version_no, kind: v.kind, status: v.status, subtotal: v.subtotal, vat: v.vat_amount, total: v.total, summary: v.change_summary ?? v.approver_summary, lines: (full?.lines ?? []).map((l) => `${l.quantity} ${l.unit} x ${l.unit_price} = ${l.line_total}`) };
}
async function openDeal(page) {
  await page.goto(`${CRM}/deals/${DEAL}`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(1800);
}

await launch();
// ---------------------------------------------------------------- 1-2 salesperson
const sctx = await newContext("flow-sales", { session: "e2esales" });
const spage = await sctx.newPage();
const srec = record(spage, sctx);
try {
  srec.screen = "signin";
  await ensureSignedIn(spage, sctx, "e2esales");
  srec.screen = "revise-form";
  await openDeal(spage);
  if (!flow.main.v3) {
    await spage.getByRole("button", { name: "Revise", exact: true }).click();
    await sleep(800);
    const form = await spage.locator("main").innerText();
    const qtyInputs = await spage.getByLabel(/^Quantity$/).count();
    const priceInputs = await spage.getByLabel(/^Unit price/).count();
    results.reviseFormText = form.split("Revise version")[1]?.replace(/\n+/g, " | ").slice(0, 700);
    step("Revise form offers the quote line (quantity and unit price boxes)", qtyInputs > 0 && priceInputs > 0, { quantityBoxes: qtyInputs, unitPriceBoxes: priceInputs });
    results.shotRevise = await shot(spage, "07c_revise_form_no_lines", { fullPage: false });
    await spage.getByRole("button", { name: "Cancel" }).last().click().catch(() => {});

    // the quantity edit: 60,000 -> 75,000 (API: the form has no line to edit)
    const r2 = await apiCall(sctx, "POST", `/v1/deals/${DEAL}/quotes/revise`, { lines: [{ line_no: 1, quantity: 75000 }], note: "Buyer asked for 75,000 pcs (e2e)" });
    const v2 = await newest(sctx);
    flow.main.v2 = v2?.id;
    results.v2 = { status: r2.status, detail: r2.json?.detail, ...v2 };
    step("revise quantity to 75,000 (API, no line in the form): new version priced by the backend", r2.status < 300 && v2?.version === 2, results.v2);
    step("v2 totals: 75,000 x 0.38 = 28,500.00; VAT 1,425.00; total 29,925.00", Number(v2?.subtotal) === 28500 && Number(v2?.total) === 29925, { subtotal: v2?.subtotal, total: v2?.total, lines: v2?.lines });

    // the below-minimum price: 0.30 < 0.34 (the 50,000+ minimum)
    const r3 = await apiCall(sctx, "POST", `/v1/deals/${DEAL}/quotes/revise`, { lines: [{ line_no: 1, unit_price: "0.30" }], note: "Buyer insists on 0.30 for 75,000 (e2e)" });
    const v3 = await newest(sctx);
    flow.main.v3 = v3?.id;
    saveFlow();
    results.v3 = { status: r3.status, detail: r3.json?.detail, ...v3 };
    step("revise price to 0.30 (below the 0.34 minimum): a new version waiting for the manager (D3)", r3.status < 300 && v3?.version === 3, results.v3);
    const ap = await apiCall(sctx, "GET", "/v1/inbox");
    results.salesInboxAfterBelowMin = (ap.json ?? []).map((i) => `${i.kind} ${i.deal_number} ${i.title}`);
  }
  await openDeal(spage);
  const txt = await spage.locator("main").innerText();
  results.salesDealAfterBelowMin = (txt.split("Quote\n")[1] ?? "").split("Requirement")[0].replace(/\n+/g, " | ").slice(0, 900);
  step("sales: deal page shows the version waiting for the manager, no Approve for the salesperson yet", !(await spage.getByRole("button", { name: "Approve", exact: true }).isVisible().catch(() => false)), { excerpt: results.salesDealAfterBelowMin.slice(0, 300) });
  results.shotSalesWaiting = await shot(spage, "07c_sales_waiting_manager", { fullPage: false });
} catch (e) {
  step("script error (sales part)", false, { error: String(e).slice(0, 500) });
  await shot(spage, "07c_error_sales").catch(() => {});
}
log(dumpRec(sctx, "07c_sales_rec"));
await saveSession(sctx);

// ---------------------------------------------------------------- 3 manager with an e-mailed code (mfa=false)
const ectx = await newContext("manager-emailcode", {});
const epage = await ectx.newPage();
const erec = record(epage, ectx);
try {
  erec.screen = "signin-email";
  const r = await signInUI(epage, "e2emanager", { method: "email" });
  step("manager signs in with an e-mailed code", r.ok, { message: r.message });
  await settle(epage);
  results.emailMfa = ectx._mfa;
  erec.screen = "deal-emailcode";
  await openDeal(epage);
  const btn = epage.getByRole("button", { name: "Approve", exact: true });
  const shown = await btn.isVisible().catch(() => false);
  results.emailCodeApproveShown = shown;
  if (shown) {
    await btn.click();
    await settle(epage);
    await sleep(800);
  }
  const call = erec.calls.filter((c) => /\/decision$/.test(c.path)).at(-1);
  const t = await toast(epage);
  results.emailCodeAttempt = { buttonShown: shown, status: call?.status, excerpt: call?.excerpt, toast: t };
  results.shotEmailCode = await shot(epage, "07c_manager_emailcode_refused", { fullPage: false });
  // the same decision straight on the API with this session's token
  const appr = await apiCall(ectx, "GET", "/v1/approvals?status=open&limit=100");
  const sp = (appr.json?.items ?? []).find((a) => a.quote_version_id === flow.main.v3);
  if (sp) {
    flow.main.specialApproval = sp.id;
    saveFlow();
    const d = await apiCall(ectx, "POST", `/v1/approvals/${sp.id}/decision`, { decision: "approve", note: null });
    results.emailCodeApi = { status: d.status, detail: d.json?.detail };
  }
  step("e-mail-code session: approving the special price is refused (403, require_human_mfa)", (call ? call.status === 403 : true) && results.emailCodeApi?.status === 403, { ui: results.emailCodeAttempt, api: results.emailCodeApi, approvalKind: sp?.kind });
  step("e-mail-code session: the screen tells the manager to sign in with the authenticator app (CRM_API.md §2)", /authenticator/i.test(t), { toast: t });
} catch (e) {
  step("script error (e-mail-code manager)", false, { error: String(e).slice(0, 500) });
  await shot(epage, "07c_error_emailcode").catch(() => {});
}
log(dumpRec(ectx, "07c_manager_emailcode_rec"));
await ectx.close();

// ---------------------------------------------------------------- 4 manager with the authenticator app
const mctx = await newContext("manager-totp", { session: "e2emanager" });
const mpage = await mctx.newPage();
const mrec = record(mpage, mctx);
try {
  mrec.screen = "signin";
  await ensureSignedIn(mpage, mctx, "e2emanager");
  step("manager session is an authenticator session", mctx._mfa === true, { mfa: mctx._mfa });
  mrec.screen = "deal-manager";
  await openDeal(mpage);
  const box = await mpage.locator("main").innerText();
  results.managerDealQuoteBox = (box.split("Quote\n")[1] ?? "").split("Requirement")[0].replace(/\n+/g, " | ").slice(0, 900);
  results.shotManagerBefore = await shot(mpage, "07c_manager_special_price", { fullPage: false });
  const btn = mpage.getByRole("button", { name: "Approve", exact: true });
  const shown = await btn.isVisible().catch(() => false);
  if (shown) {
    await mpage.getByPlaceholder("Note (optional)").fill("Special price approved for 75,000 pcs (e2e)");
    await btn.click();
    await settle(mpage);
    await sleep(1200);
  }
  const call = mrec.calls.filter((c) => /\/decision$/.test(c.path)).at(-1);
  step("manager (authenticator) approves the special price on the deal page", call?.status === 200, { buttonShown: shown, status: call?.status, excerpt: call?.excerpt, toast: await toast(mpage) });
} catch (e) {
  step("script error (manager)", false, { error: String(e).slice(0, 500) });
  await shot(mpage, "07c_error_manager").catch(() => {});
}
log(dumpRec(mctx, "07c_manager_rec"));
await saveSession(mctx);
await mctx.close();

// ---------------------------------------------------------------- 5 the salesperson approves: the quote goes out
try {
  srec.screen = "deal-sales-approve";
  await sleep(1500);
  await openDeal(spage);
  const btn = spage.getByRole("button", { name: "Approve", exact: true });
  let shown = await btn.isVisible().catch(() => false);
  if (!shown) { await sleep(5000); await openDeal(spage); shown = await btn.isVisible().catch(() => false); }
  if (shown) {
    flow.main.approvedAt = new Date().toISOString();
    saveFlow();
    await btn.click();
    await settle(spage, { maxMs: 30000 });
    await sleep(1500);
  }
  const call = srec.calls.filter((c) => c.screen === "deal-sales-approve" && /\/decision$/.test(c.path)).at(-1);
  step("salesperson approves the special-price version on the deal page (Approval 1)", call?.status === 200, { buttonShown: shown, status: call?.status, excerpt: call?.excerpt, toast: await toast(spage) });
  await sleep(8000);
  const v = await newest(sctx);
  results.afterApproval = v;
  const txt = await spage.locator("main").innerText();
  results.salesDealAfterApproval = (txt.split("Quote\n")[1] ?? "").split("Requirement")[0].replace(/\n+/g, " | ").slice(0, 900);
  step("the approved version is issued (status sent / approved, PDF made)", ["sent", "approved"].includes(v?.status), { status: v?.status, version: v?.version, total: v?.total });
  results.shotSalesAfter = await shot(spage, "07c_sales_after_approval", { fullPage: false });
} catch (e) {
  step("script error (sales approve)", false, { error: String(e).slice(0, 500) });
}
log(dumpRec(sctx, "07c_sales_rec"));
await saveSession(sctx);
results.flow = flow.main;
writeJson("07c_revise_approve_results.json", results);
await closeBrowser();
