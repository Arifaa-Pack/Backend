// Test 6: what a salesperson sees of the prices the manager set (decisions #80 / #92 / #112: the ERP cost never
// reaches sales; SRS §3 "See cost and margin data": manager and MD only). Through the Products screen, then every
// catalogue read the CRM makes is scanned for cost / markup / margin keys. The minimum price is an open question:
// it is only noted. Also: the manager's ERP-cost read (keys only, no figures) and whether any CRM screen calls it.
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn, apiCall, allKeys } from "./crm_lib.mjs";

const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 400)); };
const COSTY = /cost|markup|margin|stock_value|below_cost|erp_cost/i;
const SKU = "8325-01-ARF-1X1000-PCS";

await launch();
// ---------------------------------------------------------------- salesperson
const ctx = await newContext("sales-view", { session: "e2esales" });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  rec.screen = "signin";
  await ensureSignedIn(page, ctx, "e2esales");
  results.salesMfa = ctx._mfa;
  rec.screen = "products";
  await page.goto(`${CRM}/products`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await page.getByPlaceholder("Search name, SKU or category").fill(SKU);
  await sleep(600);
  await page.getByRole("row").filter({ hasText: SKU }).first().click();
  const dlg = page.getByRole("dialog", { name: "Product" });
  await dlg.waitFor({ timeout: 20000 });
  await settle(page);
  const quoting = await dlg.innerText();
  step("sales: product panel opens, no Edit button on the quoting fields", !(await dlg.getByRole("button", { name: "Edit", exact: true }).isVisible().catch(() => false)), { text: quoting.replace(/\s+/g, " ").slice(0, 400) });
  rec.screen = "panel-prices";
  await dlg.getByRole("group", { name: "Product section" }).getByRole("button", { name: "Prices", exact: true }).click();
  await settle(page);
  await sleep(600);
  const prices = await dlg.innerText();
  results.salesPricesTab = prices.replace(/\s+/g, " ").slice(0, 600);
  const addTierVisible = await dlg.getByRole("button", { name: "Add tier" }).isVisible().catch(() => false);
  step("sales: price tiers visible read-only (no Add tier / edit buttons)", !addTierVisible && /List price/.test(prices), { addTierVisible });
  step("sales: the Minimum column (the floor) is shown to the salesperson [open question, noted only]", /Minimum/.test(prices), { note: "GET /v1/products/{id}/price-tiers returns min_price to sales (CRM_API.md 'Who: sales, manager, admin, md'); SRS §11.3 lets the salesperson edit 'between the minimum and the list price', so seeing it may be intended" });
  results.shotSalesPrices = await shot(page, "06_sales_price_tiers", { fullPage: false });
  await dlg.getByRole("group", { name: "Product section" }).getByRole("button", { name: "Changes", exact: true }).click();
  await settle(page);
  await sleep(500);
  results.salesChangesTab = (await dlg.innerText()).replace(/\s+/g, " ").slice(0, 500);
  await page.keyboard.press("Escape");
  await sleep(400);

  // the price changes list (open to sales in the menu)
  rec.screen = "price-history";
  await page.getByRole("button", { name: /Import \/ export/ }).click();
  const menu = (await page.getByRole("menu").innerText().catch(() => "")).replace(/\s+/g, " ");
  results.salesToolsMenu = menu;
  await page.getByRole("menuitem", { name: /Price changes/ }).click();
  await settle(page);
  await sleep(800);
  results.salesHistoryText = (await page.locator("main").innerText()).replace(/\s+/g, " ").slice(0, 600);

  // every catalogue read the CRM made as sales: cost keys?
  const leaks = [];
  for (const c of rec.calls) for (const k of c.keys ?? []) if (COSTY.test(k)) leaks.push(`${c.method} ${c.path}: ${k}`);
  step("sales: no cost / markup / margin key in any response the Products screen received", leaks.length === 0, { leaks: [...new Set(leaks)].slice(0, 12), callsScanned: rec.calls.length });

  // API reads a salesperson could make (no screen): each must refuse or carry no cost
  const prod = (await apiCall(ctx, "GET", "/v1/products")).json?.find?.((p) => p.sku === SKU);
  const probes = [
    ["GET", "/v1/catalogue/erp-costs"],
    ["GET", "/v1/catalogue/erp-items"],
    ["GET", "/v1/price-list/history?limit=50"],
    ["GET", `/v1/products/${prod?.id}/history`],
    ["GET", `/v1/products/${prod?.id}/price-tiers`],
    ["GET", "/v1/catalogue/website-products/ac-8325/variants"],
    ["GET", "/v1/stock"],
    ["GET", "/v1/exports/products?format=csv"],
  ];
  results.salesApi = [];
  for (const [m, p] of probes) {
    const r = await apiCall(ctx, m, p);
    const keys = r.json ? [...allKeys(r.json)] : [];
    const costKeys = keys.filter((k) => COSTY.test(k));
    const textCost = r.text && COSTY.test(r.text.slice(0, 300)) ? "header mentions cost" : null;
    results.salesApi.push({ call: `${m} ${p.replace(/[0-9a-f-]{36}/, "{id}")}`, status: r.status, costKeys, textCost, minPricePresent: keys.includes("min_price"), detail: r.status >= 400 ? r.json?.detail ?? r.text : undefined });
  }
  const erpCosts = results.salesApi[0];
  step("sales: GET /v1/catalogue/erp-costs is refused (manager / MD only, #112)", erpCosts.status === 403, { status: erpCosts.status });
  const anyLeak = results.salesApi.filter((x) => x.status === 200 && (x.costKeys.length || x.textCost));
  step("sales: no 200 catalogue answer carries a cost / markup key", anyLeak.length === 0, { leaks: anyLeak });
  const tierPost = await apiCall(ctx, "POST", `/v1/products/${prod?.id}/price-tiers`, { min_qty: 100, list_price: "9.99" });
  step("sales: adding a price tier is refused (403)", tierPost.status === 403, { status: tierPost.status, detail: tierPost.json?.detail });
} catch (e) {
  step("script error (sales)", false, { error: String(e).slice(0, 500) });
  await shot(page, "06_error_sales").catch(() => {});
}
log(dumpRec(ctx, "06_sales_view_rec"));
await saveSession(ctx);
await ctx.close();

// ---------------------------------------------------------------- manager: the ERP cost read (keys only)
const mctx = await newContext("cost-manager", { session: "e2emanager" });
const mpage = await mctx.newPage();
record(mpage, mctx);
try {
  await ensureSignedIn(mpage, mctx, "e2emanager");
  const r = await apiCall(mctx, "GET", "/v1/catalogue/erp-costs");
  const items = r.json?.items ?? r.json ?? [];
  const one = Array.isArray(items) ? items.find((x) => x.sku === SKU) : null;
  results.managerErpCosts = { status: r.status, topKeys: r.json ? Object.keys(r.json) : null, itemKeys: one ? Object.keys(one) : null, belowCostFlagFor8325: one ? Object.entries(one).filter(([k]) => /below/i.test(k)).map(([k, v]) => `${k}=${v}`) : null, count: Array.isArray(items) ? items.length : null };
  step("manager (MFA): GET /v1/catalogue/erp-costs answers (figures not recorded)", r.status === 200, { status: r.status, itemKeys: results.managerErpCosts.itemKeys });
} catch (e) {
  step("script error (manager)", false, { error: String(e).slice(0, 300) });
}
await saveSession(mctx);
writeJson("06_sales_view_results.json", results);
await closeBrowser();
