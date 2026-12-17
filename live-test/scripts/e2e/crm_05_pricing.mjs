// Test 5: pricing as the manager (TOTP session), through the CRM's Products screen (SRS §10, §3; CRM_API.md §5.1).
//  A. product panel: price tiers + "Quotable" for the two ERP variants of the website product ac-8325;
//  B. product workbook: download -> add tiers for two more items -> preview -> apply;
//  C. price-list history and the product's Changes tab;
//  D. ERP import screen (dry run only: nothing saved) to see whether it reads the fields the backend returns.
// Prices are illustrative test values. ERP cost figures are never written (crm_lib redacts them).
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, R, log, sleep, writeJson, saveSession,
  ensureSignedIn, signInUI, apiCall, SP } from "./crm_lib.mjs";

const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 400)); };
const PY = path.join(R, ".venv/Scripts/python.exe");
const WORK = path.join(SP, "crm05");
fs.mkdirSync(WORK, { recursive: true });

const PANEL_ITEMS = [
  { sku: "8325-01-ARF-1X1000-PCS", tiers: [["1000", "49999", "0.42", "0.37"], ["50000", "", "0.38", "0.34"]] },
  { sku: "8325-02-ARF-1X1000-PCS", tiers: [["1000", "49999", "0.20", "0.17"], ["50000", "", "0.18", "0.15"]] },
];
const WORKBOOK_ITEMS = [
  { sku: "14082-01-ARF-1X1500-PCS", tiers: [[1500, 59999, "0.35", "0.30"], [60000, null, "0.31", "0.27"]] },
  { sku: "22POT-01-ARF-4X50-PCS", tiers: [[200, 9999, "1.20", "1.05"], [10000, null, "1.10", "0.95"]] },
];

const toastText = async (page) => (await page.locator('[aria-live="polite"]').innerText().catch(() => "")).trim();

async function openProduct(page, sku) {
  const search = page.getByPlaceholder("Search name, SKU or category");
  await search.fill(sku);
  await sleep(600);
  await page.getByRole("row").filter({ hasText: sku }).first().click();
  await page.getByRole("dialog", { name: "Product" }).waitFor({ timeout: 20000 });
  await settle(page);
}
async function tab(page, label) {
  await page.getByRole("group", { name: "Product section" }).getByRole("button", { name: label, exact: true }).click();
  await settle(page);
  await sleep(500);
}
async function closePanel(page) {
  await page.getByRole("dialog", { name: "Product" }).getByRole("button", { name: "Close" }).first().click().catch(() => page.keyboard.press("Escape"));
  await sleep(500);
}

await launch();
const ctx = await newContext("pricing-manager", { session: "e2emanager" });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  rec.screen = "signin";
  await ensureSignedIn(page, ctx, "e2emanager");
  if (!ctx._mfa) {
    log("saved session is not an authenticator session: signing in with TOTP");
    const r = await signInUI(page, "e2emanager", { method: "totp" });
    if (!r.ok) throw new Error(`TOTP sign-in failed: ${r.message}`);
    await settle(page);
    await saveSession(ctx);
  }
  step("manager signed in with the authenticator app (mfa=true)", ctx._mfa === true, { mfa: ctx._mfa });

  const before = await apiCall(ctx, "GET", "/v1/products?quotable=true");
  results.quotableBefore = Array.isArray(before.json) ? before.json.length : before.status;

  // ---------------------------------------------------------------- A. the product panel
  rec.screen = "products";
  await page.goto(`${CRM}/products`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  for (const item of PANEL_ITEMS) {
    rec.screen = `panel:${item.sku}`;
    await openProduct(page, item.sku);
    await tab(page, "Prices");
    const dlg = page.getByRole("dialog", { name: "Product" });
    for (const [lo, hi, lp, mp] of item.tiers) {
      await dlg.getByRole("button", { name: "Add tier" }).click();
      await dlg.getByLabel("From qty").fill(lo);
      if (hi) await dlg.getByLabel("To qty").fill(hi);
      await dlg.getByLabel("List price").fill(lp);
      await dlg.getByLabel("Minimum").fill(mp);
      await dlg.getByRole("button", { name: "Save", exact: true }).click();
      await settle(page);
      await sleep(600);
      const call = rec.calls.filter((c) => c.method === "POST" && /price-tiers$/.test(c.path)).at(-1);
      step(`panel: add tier ${lo}-${hi || "up"} to ${item.sku}`, call?.status === 201, { status: call?.status, toast: await toastText(page), excerpt: call?.excerpt });
    }
    const tierText = await dlg.locator("table").first().innerText().catch(() => "");
    results[`tiersShown_${item.sku}`] = tierText.replace(/\s+/g, " ").slice(0, 300);
    if (item === PANEL_ITEMS[0]) results.shotTiers = await shot(page, "05_panel_price_tiers", { fullPage: false });

    // Quoting tab: the product is not quotable until the manager ticks "Quotable" (tiers alone do not do it here)
    await tab(page, "Quoting");
    const quotingText = await dlg.innerText();
    results[`quotableAfterTiers_${item.sku}`] = /Quotable\s*\n?\s*No/.test(quotingText) ? "No" : /Quotable\s*\n?\s*Yes/.test(quotingText) ? "Yes" : "?";
    await dlg.getByRole("button", { name: "Edit" }).click();
    await dlg.getByLabel("Delivery days from").fill("7");
    await dlg.getByLabel("to", { exact: true }).fill("10");
    const box = dlg.getByLabel("Quotable");
    if (!(await box.isChecked())) await box.check();
    await dlg.getByRole("button", { name: "Save", exact: true }).click();
    await settle(page);
    await sleep(600);
    const patch = rec.calls.filter((c) => c.method === "PATCH" && /\/v1\/products\//.test(c.path)).at(-1);
    step(`panel: Quotable + delivery 7-10 days saved for ${item.sku}`, patch?.status === 200 && patch?.body?.is_quotable === true, { status: patch?.status, is_quotable: patch?.body?.is_quotable, lead: [patch?.body?.default_lead_days_min, patch?.body?.default_lead_days_max], toast: await toastText(page), excerpt: patch?.excerpt });

    if (item === PANEL_ITEMS[0]) {
      await tab(page, "Changes");
      const changes = await dlg.innerText();
      results.productChangesTab = changes.replace(/\s+/g, " ").slice(0, 900);
      step("product Changes tab lists the new tiers and the quotable change", /tier/i.test(changes) && /quot/i.test(changes), {});
      results.shotChanges = await shot(page, "05_panel_changes", { fullPage: false });
      await tab(page, "Website");
      results.websiteTab = (await dlg.innerText()).replace(/\s+/g, " ").slice(0, 900);
    }
    await closePanel(page);
  }

  // ---------------------------------------------------------------- B. the product workbook
  rec.screen = "workbook";
  await page.getByRole("button", { name: /Import \/ export/ }).click();
  await page.getByRole("menuitem", { name: /Product workbook/ }).click();
  await sleep(500);
  const [dl] = await Promise.all([page.waitForEvent("download", { timeout: 60000 }), page.getByRole("button", { name: /Download current catalogue/ }).click()]);
  const original = path.join(WORK, "product-workbook-downloaded.xlsx");
  await dl.saveAs(original);
  step("workbook: download current catalogue", fs.statSync(original).size > 1000, { file: dl.suggestedFilename(), bytes: fs.statSync(original).size });
  const edited = path.join(WORK, "product-workbook-e2e.xlsx");
  const pyCode = `
import sys, json, openpyxl
src, dst, items = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
wb = openpyxl.load_workbook(src)
out = {"sheets": wb.sheetnames}
ws = wb["Products"]; hdr = [c.value for c in ws[1]]; out["productHeaders"] = hdr
ci = {h: i for i, h in enumerate(hdr)}
found = []
for row in ws.iter_rows(min_row=2):
    code = str(row[0].value or "").upper()
    if code in [i["sku"] for i in items]:
        row[ci["Delivery days from"]].value = 7
        row[ci["Delivery days to"]].value = 12
        found.append(code)
out["productsEdited"] = found
out["productRows"] = ws.max_row - 1
wt = wb["Price tiers"]; out["tierHeaders"] = [c.value for c in wt[1]]; out["tierRowsBefore"] = wt.max_row - 1
for it in items:
    for lo, hi, lp, mp in it["tiers"]:
        wt.append([it["sku"], lo, hi, lp, mp])
out["tierRowsAfter"] = wt.max_row - 1
wb.save(dst)
print(json.dumps(out))
`;
  const pyOut = JSON.parse(execFileSync(PY, ["-I", "-c", pyCode, original, edited, JSON.stringify(WORKBOOK_ITEMS)], { encoding: "utf8" }));
  results.workbookFile = pyOut;
  step("workbook: two items get tiers + delivery days (edited with openpyxl)", pyOut.productsEdited.length === 2, pyOut);

  await page.locator('section:has-text("Product workbook") input[type="file"]').setInputFiles(edited);
  await settle(page, { maxMs: 60000 });
  await sleep(1000);
  const prev = rec.calls.filter((c) => /workbook\/preview/.test(c.path)).at(-1);
  const pv = prev?.body ?? {};
  results.preview = { status: prev?.status, ok: pv.ok, summary: pv.summary, errors: pv.errors, warnings: (pv.warnings ?? []).slice?.(0, 6), price_lists: pv.price_lists, products: pv.products };
  step("workbook: preview (nothing saved) lists the two price lists", prev?.status === 200 && pv.ok === true && pv.summary?.price_lists_changed === 2, { status: prev?.status, ok: pv.ok, summary: pv.summary, errors: (pv.errors ?? []).length, excerpt: prev?.excerpt });
  const panelText = await page.locator('section:has-text("Product workbook")').first().innerText();
  results.previewPanelText = panelText.replace(/\s+/g, " ").slice(0, 1500);
  results.shotPreview = await shot(page, "05_workbook_preview", { fullPage: false });
  const applyBtn = page.getByRole("button", { name: "3. Apply" });
  step("workbook: Apply enabled after a clean preview", await applyBtn.isEnabled(), {});
  if (await applyBtn.isEnabled()) {
    await applyBtn.click();
    await settle(page, { maxMs: 60000 });
    await sleep(1000);
    const ap = rec.calls.filter((c) => /workbook\/apply/.test(c.path)).at(-1);
    step("workbook: Apply saves the two price lists", ap?.status === 200 && ap?.body?.price_lists_changed === 2, { status: ap?.status, body: ap?.body, toast: await toastText(page), excerpt: ap?.excerpt });
    results.appliedPanelText = (await page.locator('section:has-text("Product workbook")').first().innerText()).replace(/\s+/g, " ").slice(-400);
  }
  await page.locator('section:has-text("Product workbook")').getByRole("button", { name: "Close" }).click().catch(() => {});

  // quotable now?
  const after = await apiCall(ctx, "GET", "/v1/products?quotable=true");
  const q = Array.isArray(after.json) ? after.json : [];
  const skus = [...PANEL_ITEMS, ...WORKBOOK_ITEMS].map((i) => i.sku);
  results.quotableAfter = q.length;
  results.quotableSkus = q.map((p) => p.sku);
  step("the four priced items are quotable (GET /v1/products?quotable=true)", skus.every((s) => q.some((p) => p.sku === s)), { quotable: q.length, missing: skus.filter((s) => !q.some((p) => p.sku === s)) });
  for (const s of WORKBOOK_ITEMS) {
    const p = q.find((x) => x.sku === s.sku);
    results[`workbookProduct_${s.sku}`] = p ? { lead: [p.default_lead_days_min, p.default_lead_days_max], quotable: p.is_quotable, carton: p.carton_qty } : null;
  }

  // ---------------------------------------------------------------- C. price-list history
  rec.screen = "price-history";
  await page.getByRole("button", { name: /Import \/ export/ }).click();
  await page.getByRole("menuitem", { name: /Price changes/ }).click();
  await settle(page);
  await sleep(1000);
  const histText = await page.locator("main").innerText();
  const hist = rec.calls.filter((c) => /price-list\/history/.test(c.path)).at(-1);
  results.historyKeys = hist?.keys;
  results.historyTop = (hist?.body ?? []).slice?.(0, 4);
  step("price changes list shows today's tier changes and the workbook upload", /8325|14082|22 ALU/i.test(histText) && /workbook/i.test(histText), { status: hist?.status, excerpt: histText.slice(0, 800).replace(/\s+/g, " ") });
  results.shotHistory = await shot(page, "05_price_changes", { fullPage: false });

  // ---------------------------------------------------------------- D. ERP import screen (dry run)
  rec.screen = "erp-import";
  await page.getByRole("button", { name: /Import \/ export/ }).click();
  await page.getByRole("menuitem", { name: /ERP import/ }).click();
  await sleep(600);
  await page.locator('section:has-text("ERP import") input[type="file"]').setInputFiles(path.join(R, "data/crm/erp-stock.xlsx")); // the ERP list without costs (17 Dec, #259)
  await settle(page, { maxMs: 60000 });
  await sleep(1200);
  const erp = rec.calls.filter((c) => /erp-import/.test(c.path)).at(-1);
  const erpText = (await page.locator('section:has-text("ERP import")').first().innerText()).replace(/\s+/g, " ");
  results.erpDryRun = { status: erp?.status, path: erp?.path, keys: erp?.body ? Object.keys(erp.body) : null, saved: erp?.body?.saved, rows: erp?.body?.rows, for_sale: erp?.body?.for_sale, not_for_sale: erp?.body?.not_for_sale, unlinked: Array.isArray(erp?.body?.unlinked) ? erp.body.unlinked.length : null, link_warnings: erp?.body?.link_warnings?.length, panel: erpText.slice(0, 700) };
  const showsUndefined = /undefined/.test(erpText);
  step("ERP import screen shows the dry-run counts (no 'undefined')", erp?.status === 200 && !showsUndefined, { status: erp?.status, saved: erp?.body?.saved, panelShowsUndefined: showsUndefined, unlinkedShown: /unlinked|no website link/i.test(erpText) });
  results.shotErp = await shot(page, "05_erp_import_dryrun", { fullPage: false });
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 500) });
  await shot(page, "05_error").catch(() => {});
}
results.consoleErrors = rec.console.filter((c) => c.type === "error").map((c) => `${c.screen}: ${c.text.slice(0, 200)}`).slice(0, 15);
results.failedCalls = rec.calls.filter((c) => c.status >= 400).map((c) => `${c.screen} ${c.method} ${c.path} ${c.status} ${c.excerpt ?? ""}`.slice(0, 400));
writeJson("05_pricing_results.json", results);
log(dumpRec(ctx, "05_pricing_rec"));
await saveSession(ctx);
await closeBrowser();
