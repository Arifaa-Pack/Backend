// Probe: what the catalogue holds for quoting (products, quotable flags, price tiers), read with the CRM's own
// session of e2esales. Read-only.
import { launch, closeBrowser, newContext, record, saveSession, ensureSignedIn, apiCall, writeJson, log } from "./crm_lib.mjs";

await launch();
const ctx = await newContext("probe", { session: "e2esales" });
const page = await ctx.newPage();
record(page, ctx);
await ensureSignedIn(page, ctx, "e2esales");
const all = await apiCall(ctx, "GET", "/v1/products");
const list = Array.isArray(all.json) ? all.json : [];
const out = { status: all.status, ms: all.ms, total: list.length };
out.active = list.filter((p) => p.is_active).length;
out.quotable = list.filter((p) => p.is_quotable).length;
out.linked = list.filter((p) => p.cms_product_id).length;
out.byCategory = list.reduce((a, p) => ((a[p.category_code] = (a[p.category_code] ?? 0) + 1), a), {});
const q = await apiCall(ctx, "GET", "/v1/products?quotable=true");
out.quotableFilter = Array.isArray(q.json) ? q.json.length : q.status;
// price tiers of linked / active products (first 60)
const withTiers = [];
let checked = 0;
for (const p of [...list.filter((p) => p.cms_product_id), ...list.filter((p) => !p.cms_product_id)].slice(0, 60)) {
  const t = await apiCall(ctx, "GET", `/v1/products/${p.id}/price-tiers`);
  checked++;
  if (Array.isArray(t.json) && t.json.length) withTiers.push({ sku: p.sku, name: p.name, quotable: p.is_quotable, active: p.is_active, tiers: t.json.length, firstTier: { min_qty: t.json[0].min_qty, max_qty: t.json[0].max_qty, list_price: t.json[0].list_price, currency: t.json[0].currency, min_price_present: t.json[0].min_price != null } });
}
out.tiersChecked = checked;
out.withTiers = withTiers.length;
out.withTiersSample = withTiers.slice(0, 8);
out.sample = list.slice(0, 5).map((p) => ({ sku: p.sku, name: p.name, unit: p.unit, moq: p.moq, carton: p.carton_qty, active: p.is_active, quotable: p.is_quotable, cms: Boolean(p.cms_product_id) }));
const hist = await apiCall(ctx, "GET", "/v1/price-list/history?limit=5");
out.priceListHistory = { status: hist.status, items: (hist.json?.items ?? hist.json ?? []).length };
log(JSON.stringify(out, null, 1).slice(0, 3000));
writeJson("04x_catalogue_probe.json", out);
await saveSession(ctx);
await closeBrowser();
