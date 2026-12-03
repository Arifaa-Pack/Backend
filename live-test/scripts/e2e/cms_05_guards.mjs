// CMS e2e 5: the guards. Prices typed into content (cms_price) through the screens and, for more wordings, through
// the API on a throwaway draft; the family rule (cms_family) and a schema error (cms_invalid) on a new throwaway
// product; two editors saving the same document (409), from a draft and from the published version; the content
// editor's access to CRM routes. Every throwaway document is discarded (never published).
import * as L from './cms_lib.mjs';

const rec = L.recorder('05_guards');
const out = {};
const browser = await L.launch();
const A = await L.openAs(browser, 'e2eeditor', rec, 'editor');
let B = null;

const settle = async (p) => {
  await p.waitForLoadState('networkidle').catch(() => {});
  await p.locator('[aria-label="Loading"]').first().waitFor({ state: 'detached', timeout: 20000 }).catch(() => {});
  await L.sleep(1000);
};
const fieldIndex = (p, label, value = null) =>
  p.evaluate(([label, value]) => {
    const els = [...document.querySelectorAll('section.panel input, section.panel textarea')];
    return els.findIndex((el) => {
      const span = el.closest('label')?.querySelector('span');
      return span?.childNodes[0]?.textContent?.trim() === label && (value === null || el.value === value);
    });
  }, [label, value]);
const field = (p, i) => p.locator('section.panel input, section.panel textarea').nth(i);
async function save(p, path) {
  const n0 = await L.toastCount(p);
  const resp = p.waitForResponse((r) => r.url().endsWith(path) && r.request().method() === 'PUT', { timeout: 30000 });
  await p.getByRole('button', { name: /^Save/ }).click();
  const r = await resp;
  const body = await r.text().catch(() => '');
  const toast = await L.waitToast(p, n0);
  await settle(p);
  return { status: r.status(), body: L.redact(body).slice(0, 300), toast };
}

try {
  const tok = () => A.page && rec.tokens.editor;

  // ---------------------------------------------------------------- 1. content editor and the CRM (SRS §3, §7A.7)
  rec.screen = 'role-probes';
  const probes = {};
  for (const path of ['/v1/deals', '/v1/products', '/v1/price-list/export', '/v1/stock', '/v1/catalogue/erp-costs', '/v1/users', '/v1/dashboard/summary']) {
    const r = await L.apiCall(tok(), 'GET', path);
    probes[path] = r.status;
  }
  const anon = await L.apiCall(null, 'GET', '/v1/cms/collections');
  out.roleProbes = { editor: probes, anonymousCms: anon.status };
  L.check(rec, 'ROLE-01', Object.values(probes).every((s) => s === 403) && anon.status === 401, `content editor token on CRM routes: ${JSON.stringify(probes)}; no token on /v1/cms/collections: ${anon.status}`);

  // ---------------------------------------------------------------- 2. price wordings through the API (throwaway draft)
  rec.screen = 'price-variants-api';
  const variants = [
    ['AED 1.20 per carton', true], ['1.20 AED per piece', true], ['From 3.5 dirhams a piece', true], ['Only $2 each', true],
    ['Dhs 5 per pack', true], ['٥ درهم للقطعة', true], ['السعر 1.20 درهم', true], ['SAR 4.50 delivered', true],
    ['Price: 1.20 per piece', true], ['costs 1.20 each', true], ['₹ 90 per roll', true], ['1,250.00 AED for 1000 pcs', true],
    ['80 % recycled aluminium', false], ['8325 container, 1 × 1000 pcs, 22 microns, since 1997', false], ['45 cm × 150 m roll', false],
  ];
  const vr = [];
  for (const [text, shouldRefuse] of variants) {
    const r = await L.apiCall(tok(), 'PUT', '/v1/cms/collections/stations/e2e-test-price', { data: { en: { title: 'E2E-TEST price probe', text } }, revision: null });
    const refused = r.status === 422 && r.json?.reason === 'cms_price';
    if (r.status === 200) await L.apiCall(tok(), 'DELETE', '/v1/cms/collections/stations/e2e-test-price/draft');
    vr.push({ text, status: r.status, reason: r.json?.reason ?? null, refused, expected: shouldRefuse ? 'refused' : 'accepted', ok: refused === shouldRefuse });
  }
  const gone = await L.apiCall(tok(), 'GET', '/v1/cms/collections/stations/e2e-test-price');
  out.priceVariants = vr;
  for (const v of vr) L.check(rec, `PRICE-API ${v.text}`, v.ok, `"${v.text}" -> ${v.status} ${v.reason ?? ''} (expected ${v.expected})`);
  L.check(rec, 'PRICE-API cleanup', gone.status === 404, `throwaway stations/e2e-test-price after the probes: ${gone.status}`);

  // ---------------------------------------------------------------- 3. new product: price, schema error, family rule (screens)
  const P = A.page;
  rec.screen = 'new-product';
  await P.goto(`${L.CMS}/content/products`, { waitUntil: 'domcontentloaded' });
  await settle(P);
  await P.getByRole('button', { name: 'New' }).click();
  await P.getByLabel('Key (in the address, e.g. ac-8325)').fill('e2e-test-product');
  await P.getByRole('button', { name: 'Create' }).click();
  await P.waitForURL(/\/content\/products\/e2e-test-product$/, { timeout: 20000 });
  await settle(P);
  const newState = await P.locator('main header p').first().innerText();
  await field(P, await fieldIndex(P, 'Family')).fill('e2e-test-nofamily');
  await field(P, await fieldIndex(P, 'Ref')).fill('E2E-TEST');
  await field(P, await fieldIndex(P, 'Name')).fill('E2E-TEST product AED 1.20 per carton');
  rec.screen = 'new-product-price';
  const sPrice = await save(P, '/v1/cms/collections/products/e2e-test-product');
  const afterPrice = await L.apiCall(tok(), 'GET', '/v1/cms/collections/products/e2e-test-product');
  L.check(rec, 'GUARD-price-ui', sPrice.status === 422 && /cms_price/.test(sPrice.body) && /No prices in content/.test(sPrice.toast) && afterPrice.status === 404,
    `new product "${'E2E-TEST product AED 1.20 per carton'}": Save -> ${sPrice.status} ${sPrice.body.slice(0, 160)}; toast "${sPrice.toast}"; nothing stored (GET ${afterPrice.status}); page said "${newState}"`,
    [await L.shot(P, '05_price_refused')]);
  rec.screen = 'new-product-save';
  await field(P, await fieldIndex(P, 'Name', 'E2E-TEST product AED 1.20 per carton')).fill('E2E-TEST product (family not published)');
  const sOk = await save(P, '/v1/cms/collections/products/e2e-test-product');
  L.check(rec, 'NEW-01', sOk.status === 200, `new product saved as a draft: ${sOk.status}, toast "${sOk.toast}"`);
  // schema error: an FAQ without its answer
  rec.screen = 'new-product-invalid';
  await P.getByRole('button', { name: /Add faq/i }).click();
  await field(P, await fieldIndex(P, 'Question')).fill('E2E-TEST question without an answer?');
  const sInv = await save(P, '/v1/cms/collections/products/e2e-test-product');
  L.check(rec, 'GUARD-invalid-ui', sInv.status === 422 && /cms_invalid/.test(sInv.body), `FAQ without an answer: Save -> ${sInv.status} ${sInv.body.slice(0, 200)}; toast shown to the editor "${sInv.toast}"`, [await L.shot(P, '05_invalid_faq')]);
  // remove the half FAQ again (the form still holds it): reload the page
  await P.reload({ waitUntil: 'domcontentloaded' });
  await settle(P);
  // family rule
  rec.screen = 'new-product-family';
  const n0 = await L.toastCount(P);
  const pub = P.waitForResponse((r) => /\/publish$/.test(r.url()), { timeout: 30000 });
  await P.getByRole('button', { name: 'Publish', exact: true }).click();
  const pr = await pub;
  const prBody = L.redact(await pr.text().catch(() => '')).slice(0, 240);
  const prToast = await L.waitToast(P, n0);
  await settle(P);
  const stillDraft = (await L.apiCall(tok(), 'GET', '/v1/cms/collections/products/e2e-test-product')).json;
  L.check(rec, 'GUARD-family', pr.status() === 422 && /cms_family/.test(prBody) && /family first/i.test(prToast) && !stillDraft?.published,
    `publish a product whose family "e2e-test-nofamily" is not published -> ${pr.status()} ${prBody}; toast "${prToast}"; still unpublished=${!stillDraft?.published}`,
    [await L.shot(P, '05_family_refused')]);
  // discard: a never-published document disappears
  rec.screen = 'new-product-discard';
  const n1 = await L.toastCount(P);
  const del = P.waitForResponse((r) => /\/draft$/.test(r.url()) && r.request().method() === 'DELETE', { timeout: 30000 });
  await P.getByRole('button', { name: 'Discard draft' }).click();
  const dr = await del;
  const dToast = await L.waitToast(P, n1);
  await P.waitForURL(/\/content\/products$/, { timeout: 20000 }).catch(() => {});
  const gone2 = await L.apiCall(tok(), 'GET', '/v1/cms/collections/products/e2e-test-product');
  L.check(rec, 'CLEAN-new-product', dr.status() === 204 && gone2.status === 404, `Discard draft -> ${dr.status()}, toast "${dToast}", now on ${P.url().replace(L.CMS, '')}, product GET ${gone2.status}`);

  // ---------------------------------------------------------------- 4. two editors on one document (409)
  const DOC = 'stations/material-in';
  const PATH = `/v1/cms/collections/${DOC}`;
  const base = (await L.apiCall(tok(), 'GET', PATH)).json;
  if (base.draft) throw new Error(`${DOC} has an open draft already: not touching it`);
  out.station_base = base.published.data;
  B = await L.openAs(browser, 'e2emanager', rec, 'manager');
  const Q = B.page;
  const textOf = async (p) => field(p, await fieldIndex(p, 'Text')).inputValue();

  // S1: both start from the published version (no draft)
  rec.screen = '409-from-published';
  await P.goto(`${L.CMS}/content/${DOC}`, { waitUntil: 'domcontentloaded' });
  await Q.goto(`${L.CMS}/content/${DOC}`, { waitUntil: 'domcontentloaded' });
  await settle(P);
  await settle(Q);
  const original = await textOf(P);
  await field(P, await fieldIndex(P, 'Text')).fill(`${original} E2E-TEST editor A`);
  await field(Q, await fieldIndex(Q, 'Text')).fill(`${original} E2E-TEST manager B`);
  const a1 = await save(P, PATH);
  const b1 = await save(Q, PATH);
  const after1 = (await L.apiCall(tok(), 'GET', PATH)).json;
  const kept = after1.draft?.data?.en?.text ?? '';
  out.s1 = { a: a1, b: b1, draftText: kept, draftAuthor: after1.draft?.author, revision: after1.draft?.revision };
  L.check(rec, 'CONFLICT-01', b1.status === 409, `both opened the published version; A saved (${a1.status}, "${a1.toast}"), then B saved (${b1.status}, "${b1.toast}"); the draft now holds "${kept.slice(-30)}" (A's edit ${kept.includes('editor A') ? 'kept' : 'LOST'})`,
    [await L.shot(Q, '05_conflict_from_published_B')]);

  // S2: both start from the same draft revision
  rec.screen = '409-from-draft';
  await P.reload({ waitUntil: 'domcontentloaded' });
  await Q.reload({ waitUntil: 'domcontentloaded' });
  await settle(P);
  await settle(Q);
  const cur = await textOf(P);
  await field(P, await fieldIndex(P, 'Text')).fill(`${original} E2E-TEST editor A2`);
  await field(Q, await fieldIndex(Q, 'Text')).fill(`${original} E2E-TEST manager B2`);
  const a2 = await save(P, PATH);
  const b2 = await save(Q, PATH);
  await L.sleep(1500);
  const bForm = await textOf(Q);
  const after2 = (await L.apiCall(tok(), 'GET', PATH)).json;
  out.s2 = { startedFrom: cur, a: a2, b: b2, bFormAfter: bForm, draftText: after2.draft?.data?.en?.text, revision: after2.draft?.revision };
  L.check(rec, 'CONFLICT-02', b2.status === 409 && /colleague saved/i.test(b2.toast) && after2.draft?.data?.en?.text?.includes('editor A2'),
    `both opened draft revision ${after1.draft?.revision}; A saved ${a2.status}; B saved ${b2.status} ${b2.body.slice(0, 120)}; B toast "${b2.toast}"; B's form after the reload shows "${bForm.slice(-30)}"; stored draft "${after2.draft?.data?.en?.text?.slice(-30)}"`,
    [await L.shot(Q, '05_conflict_from_draft_B')]);

  // clean up: discard the draft (the published version was never touched)
  rec.screen = '409-cleanup';
  await P.reload({ waitUntil: 'domcontentloaded' });
  await settle(P);
  const del2 = P.waitForResponse((r) => /\/draft$/.test(r.url()) && r.request().method() === 'DELETE', { timeout: 30000 });
  await P.getByRole('button', { name: 'Discard draft' }).click();
  const d2 = await del2;
  await settle(P);
  const fin = (await L.apiCall(tok(), 'GET', PATH)).json;
  L.check(rec, 'CLEAN-station', d2.status() === 204 && !fin.draft && JSON.stringify(fin.published.data) === JSON.stringify(out.station_base), `discarded the test draft of ${DOC}: ${d2.status()}; no draft=${!fin.draft}; published content unchanged=${JSON.stringify(fin.published.data) === JSON.stringify(out.station_base)}`);
} catch (e) {
  L.note(rec, `ERROR ${e?.stack || e}`);
  await L.shot(A.page, '05_error').catch(() => {});
  process.exitCode = 1;
} finally {
  if (B) await L.closeAs(B.ctx, 'e2emanager');
  await L.closeAs(A.ctx, 'e2eeditor');
  L.writeRetry(`${L.OUT}/run_05_guards_details.json`, JSON.stringify(out, null, 2));
  L.saveRun(rec);
  await browser.close().catch(() => {});
}
