// CMS e2e 4b: the website half of the edit flow on the home page (the website's /about and product routes answer
// 500 since its dev server crashed on the full C: drive; "/" and "/ar" still render). Edit pages/home block
// "contact" (EN + AR, E2E-TEST), preview (the link lands on "/"), publish and time "/" and "/ar", the site map, then
// restore the original version and publish it again.
import * as L from './cms_lib.mjs';

const rec = L.recorder('04b_home_publish');
const out = {};
const PAGE = 'home';
const SECTION = 'contact';
const browser = await L.launch();
const { ctx, page } = await L.openAs(browser, 'e2eeditor', rec, 'editor');
const tok = () => rec.tokens.editor;
const settle = async (p = page) => {
  await p.waitForLoadState('networkidle').catch(() => {});
  await p.locator('[aria-label="Loading"]').first().waitFor({ state: 'detached', timeout: 20000 }).catch(() => {});
  await L.sleep(1000);
};
const fieldIndex = (p, label, { value = null, placeholder = null, rtl = false } = {}) =>
  p.evaluate(([label, value, placeholder, rtl]) => {
    const els = [...document.querySelectorAll('section.panel input, section.panel textarea')];
    return els.findIndex((el) => {
      const span = el.closest('label')?.querySelector('span');
      if (span?.childNodes[0]?.textContent?.trim() !== label) return false;
      if (rtl && el.getAttribute('dir') !== 'rtl') return false;
      if (value !== null && el.value !== value) return false;
      if (placeholder !== null && el.getAttribute('placeholder') !== placeholder) return false;
      return true;
    });
  }, [label, value, placeholder, rtl]);
const field = (p, i) => p.locator('section.panel input, section.panel textarea').nth(i);
const lang = (p, name) => p.getByRole('group', { name: 'Language' }).getByRole('button', { name }).click();
const strip = (d) => JSON.stringify(d);

try {
  // ---- baseline
  rec.screen = 'baseline';
  const baseEn = (await L.apiCall(null, 'GET', `/v1/content/pages/${PAGE}?locale=en`)).json;
  const baseAr = (await L.apiCall(null, 'GET', `/v1/content/pages/${PAGE}?locale=ar`)).json;
  const baseAdmin = (await L.apiCall(tok(), 'GET', `/v1/cms/collections/pages/${PAGE}`)).json;
  if (baseAdmin.draft) throw new Error(`pages/${PAGE} has an open draft (someone else?): not touching it`);
  const baseMan = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  L.writeRetry(`${L.OUT}/baseline_pages_home.json`, JSON.stringify({ en: baseEn, ar: baseAr, admin_published: baseAdmin.published }, null, 2));
  const idx = baseEn.data.blocks.findIndex((b) => b.section_id === SECTION);
  const EN_OLD = baseEn.data.blocks[idx].heading;
  const EN_NEW = `${EN_OLD} E2E-TEST`;
  const arStored = baseAdmin.published.data.ar?.blocks?.[idx]?.heading;
  const AR_NEW = `${arStored || 'اطلب عرضاً'} E2E-TEST`;
  const homeBefore = await L.sitePage('/');
  const arBefore = await L.sitePage('/ar');
  L.check(rec, 'HOME-00', homeBefore.includes(EN_OLD) && !homeBefore.includes('E2E-TEST') && arBefore.length > 1000,
    `baseline pages/home v${baseEn.version}: block "${SECTION}" heading "${EN_OLD}", Arabic "${arStored}"; website "/" ${homeBefore.length} B shows "${EN_OLD}": ${homeBefore.includes(EN_OLD)}; "/ar" ${arBefore.length} B shows the Arabic: ${arStored ? arBefore.includes(arStored) : 'n/a'}`);

  // ---- edit (Arabic first: its placeholder is the current English text), save
  rec.screen = 'edit-home';
  await page.goto(`${L.CMS}/content/pages/${PAGE}`, { waitUntil: 'domcontentloaded' });
  await settle();
  await lang(page, 'العربية');
  await L.sleep(600);
  const iAr = await fieldIndex(page, 'Heading', { placeholder: EN_OLD, rtl: true });
  if (iAr < 0) throw new Error('Arabic heading field not found');
  await field(page, iAr).fill(AR_NEW);
  await lang(page, 'English');
  await L.sleep(600);
  const iEn = await fieldIndex(page, 'Heading', { value: EN_OLD });
  if (iEn < 0) throw new Error('English heading field not found');
  await field(page, iEn).fill(EN_NEW);
  const n0 = await L.toastCount(page);
  const sv = page.waitForResponse((r) => r.url().endsWith(`/v1/cms/collections/pages/${PAGE}`) && r.request().method() === 'PUT', { timeout: 30000 });
  await page.getByRole('button', { name: /^Save/ }).click();
  const s = await sv;
  const st = await L.waitToast(page, n0);
  await settle();
  L.check(rec, 'HOME-01', s.status() === 200, `home "${SECTION}" heading -> "${EN_NEW}", Arabic -> "${AR_NEW}"; Save ${s.status()} "${st}"`, [await L.shot(page, '04b_home_saved_draft')]);

  // ---- preview: the link lands on "/" in draft mode
  rec.screen = 'preview-home';
  const popupP = ctx.waitForEvent('page', { timeout: 30000 });
  const tokResp = page.waitForResponse((r) => r.url().includes('/v1/cms/preview-token'), { timeout: 30000 });
  await page.getByRole('button', { name: 'Preview' }).click();
  const tr = await tokResp;
  const popup = await popupP;
  L.attach(popup, rec, 'preview');
  await popup.waitForLoadState('domcontentloaded').catch(() => {});
  await L.sleep(5000);
  const landed = popup.url();
  const previewHtml = await popup.content();
  await popup.getByText(EN_NEW).first().scrollIntoViewIfNeeded().catch(() => {});
  await L.sleep(1500);
  const pubHtml = await L.sitePage('/');
  out.preview = { status: tr.status(), landed: L.redactUrl(landed), showsDraft: previewHtml.includes(EN_NEW), publicShowsDraft: pubHtml.includes('E2E-TEST') };
  L.check(rec, 'PREVIEW-04', tr.status() === 200 && previewHtml.includes(EN_NEW) && !pubHtml.includes('E2E-TEST'),
    `preview link opened ${L.redactUrl(landed)}; the page in draft mode shows "${EN_NEW}": ${previewHtml.includes(EN_NEW)}; the public "/" shows it: ${pubHtml.includes('E2E-TEST')}`,
    [await L.shot(popup, '04b_preview_home_draft')]);
  // leaving preview
  await popup.goto('http://kxsite.localhost:3000/api/draft?exit=1', { waitUntil: 'domcontentloaded' }).catch(() => {});
  await L.sleep(3000);
  const afterExit = await popup.content();
  L.check(rec, 'PREVIEW-05', !afterExit.includes(EN_NEW), `after /api/draft?exit=1 the page shows the draft: ${afterExit.includes(EN_NEW)}`);
  await popup.close();

  // ---- publish and time
  rec.screen = 'publish-home';
  await page.bringToFront();
  const t = await L.publishAndTime(page, { note: 'E2E-TEST publish home', path: '/', contains: (h) => h.includes(EN_NEW), tag: `pages:${PAGE}`, maxS: 180 });
  out.publish = t;
  const arLive = await L.sitePage('/ar');
  const man = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  const sec = man.pages.find((p) => p.key === PAGE)?.sections.find((x) => x.id === SECTION);
  L.check(rec, 'PUBLISH-03', t.publishStatus === 200 && t.liveAfterS !== null && t.liveAfterS <= 60,
    `publish ${t.publishStatus} "${t.toast}"; revalidate call received by the website after ${t.revalidateAfterS} s; "/" shows "${EN_NEW}" after ${t.liveAfterS} s; log: ${t.revalidateLog.replace(/\s+/g, ' ').slice(0, 220)}`);
  L.check(rec, 'PUBLISH-04', arLive.includes(AR_NEW), `"/ar" shows "${AR_NEW}": ${arLive.includes(AR_NEW)}`);
  L.check(rec, 'MANIFEST-03', sec?.title === EN_NEW && man.revision > baseMan.revision, `manifest revision ${baseMan.revision}→${man.revision}; home/${SECTION} title "${sec?.title}"`);
  const web = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const wp = await web.newPage();
  L.attach(wp, rec, 'website');
  await wp.goto(`${L.SITE}/`, { waitUntil: 'domcontentloaded' });
  await L.sleep(5000);
  await wp.getByText(EN_NEW).first().scrollIntoViewIfNeeded().catch(() => {});
  await L.sleep(2000);
  out.webShot = await L.shot(wp, '04b_website_home_published');
  await wp.goto(`${L.SITE}/ar`, { waitUntil: 'domcontentloaded' });
  await L.sleep(5000);
  await wp.getByText(AR_NEW).first().scrollIntoViewIfNeeded().catch(() => {});
  await L.sleep(2000);
  out.webArShot = await L.shot(wp, '04b_website_ar_home_published');
  await web.close();

  // ---- restore the original version and publish it
  rec.screen = 'restore-home';
  await page.getByRole('button', { name: 'Versions' }).click();
  await L.sleep(1200);
  const origNo = baseAdmin.published.number;
  const row = page.locator('li', { hasText: new RegExp(`Version ${origNo}(?!\\d)`) }).first();
  const nr = await L.toastCount(page);
  const rs = page.waitForResponse((r) => new RegExp(`/versions/${origNo}/restore$`).test(r.url()), { timeout: 30000 });
  await row.getByRole('button', { name: 'Restore into draft' }).click();
  const rsr = await rs;
  const rsToast = await L.waitToast(page, nr);
  await settle();
  const t2 = await L.publishAndTime(page, { note: 'E2E-TEST restore original', path: '/', contains: (h) => h.includes(EN_OLD) && !h.includes('E2E-TEST'), tag: `pages:${PAGE}`, maxS: 180 });
  out.restore = t2;
  const finEn = (await L.apiCall(null, 'GET', `/v1/content/pages/${PAGE}?locale=en`)).json;
  const finAr = (await L.apiCall(null, 'GET', `/v1/content/pages/${PAGE}?locale=ar`)).json;
  const finAdmin = (await L.apiCall(tok(), 'GET', `/v1/cms/collections/pages/${PAGE}`)).json;
  const same = strip(finEn.data) === strip(baseEn.data) && strip(finAr.data) === strip(baseAr.data) && strip(finAdmin.published.data) === strip(baseAdmin.published.data) && !finAdmin.draft;
  const arFin = await L.sitePage('/ar');
  L.check(rec, 'RESTORE-04', rsr.status() === 200 && t2.publishStatus === 200 && same && t2.liveAfterS !== null && !arFin.includes('E2E-TEST'),
    `restore v${origNo} ${rsr.status()} "${rsToast}"; published as v${finEn.version}; data identical to the baseline=${same}; "/" back to "${EN_OLD}" after ${t2.liveAfterS} s (revalidate after ${t2.revalidateAfterS} s); "/ar" without E2E-TEST=${!arFin.includes('E2E-TEST')}`,
    [await L.shot(page, '04b_home_restored')]);
} catch (e) {
  L.note(rec, `ERROR ${e?.stack || e}`);
  await L.shot(page, '04b_error').catch(() => {});
  process.exitCode = 1;
} finally {
  await L.closeAs(ctx, 'e2eeditor');
  L.writeRetry(`${L.OUT}/run_04b_home_publish_details.json`, JSON.stringify(out, null, 2));
  L.saveRun(rec);
  await browser.close().catch(() => {});
}
