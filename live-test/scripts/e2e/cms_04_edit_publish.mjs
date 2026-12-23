// CMS e2e 4: edit a page in English and Arabic (marked E2E-TEST), save the draft, versions, reload (Arabic round
// trip), preview link (draft mode on the website), publish, time until the live website shows it (and when the
// revalidate call arrives), the AI site map (manifest), a stale tab publishing again (cms_no_draft), then restore
// the original version and publish it again, so the website is left as it was.
import fs from 'node:fs';
import * as L from './cms_lib.mjs';

const rec = L.recorder('04_edit_publish');
const WEBLOG = `${L.E2E}/logs/website-dev.log`;
const EN_OLD = 'Core values';
const EN_NEW = 'Core values E2E-TEST';
const AR_NEW = 'قيمنا الأساسية E2E-TEST';
const out = { timings: {} };
const browser = await L.launch();
const { ctx, page } = await L.openAs(browser, 'e2eeditor', rec, 'editor');

const settle = async (p = page) => {
  await p.waitForLoadState('networkidle').catch(() => {});
  await p.locator('[aria-label="Loading"]').first().waitFor({ state: 'detached', timeout: 20000 }).catch(() => {});
  await L.sleep(1000);
};
/** index of the form field with this label whose value (or placeholder) matches */
const fieldIndex = (p, label, { value, placeholder, rtl } = {}) =>
  p.evaluate(([label, value, placeholder, rtl]) => {
    const els = [...document.querySelectorAll('section.panel input, section.panel textarea')];
    return els.findIndex((el) => {
      const span = el.closest('label')?.querySelector('span');
      const name = span?.childNodes[0]?.textContent?.trim();
      if (name !== label) return false;
      if (rtl && el.getAttribute('dir') !== 'rtl') return false;
      if (value !== null && el.value !== value) return false;
      if (placeholder !== null && el.getAttribute('placeholder') !== placeholder) return false;
      return true;
    });
  }, [label, value ?? null, placeholder ?? null, rtl ?? false]);
const field = (p, i) => p.locator('section.panel input, section.panel textarea').nth(i);
const lang = (p, name) => p.getByRole('group', { name: 'Language' }).getByRole('button', { name }).click();
const logSize = () => fs.statSync(WEBLOG).size;
const logSince = (pos) => { const b = fs.readFileSync(WEBLOG); return b.subarray(pos).toString('utf8'); };
const sitePage = async (path) => { const r = await fetch(`${L.SITE}${path}`, { headers: { 'Cache-Control': 'no-cache' } }); return r.text(); };
const strip = (d) => JSON.stringify(d);

async function publishAndTime(p, note, path, contains, label, tag) {
  const pos = logSize();
  const n0 = await L.toastCount(p);
  await p.getByRole('textbox', { name: 'Publish note' }).fill(note);
  const resp = p.waitForResponse((r) => /\/publish$/.test(r.url()) && r.request().method() === 'POST', { timeout: 30000 });
  await p.getByRole('button', { name: 'Publish', exact: true }).click();
  const r = await resp;
  const tPub = Date.now();
  const toast = await L.waitToast(p, n0);
  let tRevalidate = null;
  let tLive = null;
  let revalLines = '';
  for (let i = 0; i < 240 && (tLive === null || tRevalidate === null); i++) {
    if (tRevalidate === null) {
      const s = logSince(pos);
      if (s.split(/\r?\n/).some((l) => l.includes('[revalidate] publish received') && l.includes(tag))) { tRevalidate = Date.now(); }
    }
    if (tLive === null) {
      const html = await sitePage(path).catch(() => '');
      if (contains(html)) tLive = Date.now();
    }
    await L.sleep(1000);
  }
  revalLines = logSince(pos).split('\n').filter((l) => /revalidate/.test(l)).join('\n');
  const t = { publishStatus: r.status(), toast, revalidateAfterS: tRevalidate ? (tRevalidate - tPub) / 1000 : null, liveAfterS: tLive ? (tLive - tPub) / 1000 : null, revalidateLog: revalLines };
  out.timings[label] = t;
  return t;
}

try {
  const token = () => rec.tokens.editor;
  // ---- A. baseline (public API, manifest, website)
  rec.screen = 'baseline';
  const baseEn = await L.apiCall(null, 'GET', '/v1/content/pages/about?locale=en');
  const baseAr = await L.apiCall(null, 'GET', '/v1/content/pages/about?locale=ar');
  const baseAdmin = (await L.apiCall(token(), 'GET', '/v1/cms/collections/pages/about')).json;
  const baseManifest = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  L.writeRetry(`${L.OUT}/baseline_pages_about.json`, JSON.stringify({ en: baseEn.json, ar: baseAr.json, admin_published: baseAdmin.published, admin_draft: baseAdmin.draft }, null, 2));
  if (baseAdmin.draft) throw new Error('pages/about already has an open draft (someone else?): not touching it');
  const valuesIdx = baseEn.json.data.blocks.findIndex((b) => b.section_id === 'values');
  const arOld = baseAdmin.published.data.ar?.blocks?.[valuesIdx]?.heading ?? null;
  const siteBefore = await sitePage('/about');
  L.check(rec, 'EDIT-00', baseEn.json.data.blocks[valuesIdx].heading === EN_OLD && !siteBefore.includes('E2E-TEST') && !baseAdmin.draft,
    `baseline: pages/about v${baseEn.json.version}, values heading "${baseEn.json.data.blocks[valuesIdx].heading}", stored Arabic heading "${arOld}", no open draft=${!baseAdmin.draft}, website /about without E2E-TEST=${!siteBefore.includes('E2E-TEST')}`);
  out.baseline = { version: baseEn.json.version, arOld, manifestRevision: baseManifest.revision };

  // ---- B. edit English and Arabic, save the draft
  rec.screen = 'edit-about-ar';
  await page.goto(`${L.CMS}/content/pages/about`, { waitUntil: 'domcontentloaded' });
  await settle();
  // Arabic first: its placeholder is the CURRENT English text of the same field
  await lang(page, 'العربية');
  await L.sleep(600);
  const iAr = await fieldIndex(page, 'Heading', { placeholder: EN_OLD, rtl: true });
  if (iAr < 0) throw new Error('Arabic values heading field not found');
  const arShown = await field(page, iAr).inputValue();
  await field(page, iAr).fill(AR_NEW);
  const arShot = await L.shot(page, '04_about_ar_edit');
  await lang(page, 'English');
  await L.sleep(600);
  rec.screen = 'edit-about-en';
  const iEn = await fieldIndex(page, 'Heading', { value: EN_OLD });
  if (iEn < 0) throw new Error('values heading field not found');
  await field(page, iEn).fill(EN_NEW);
  const unsaved = await page.getByText('Unsaved changes').isVisible().catch(() => false);
  rec.screen = 'save-draft-1';
  let n0 = await L.toastCount(page);
  const save1 = page.waitForResponse((r) => r.url().endsWith('/v1/cms/collections/pages/about') && r.request().method() === 'PUT', { timeout: 30000 });
  await page.getByRole('button', { name: /^Save/ }).click();
  const s1 = await save1;
  const toast1 = await L.waitToast(page, n0);
  await settle();
  const header1 = await page.locator('main header p').first().innerText();
  L.check(rec, 'EDIT-01', s1.status() === 200 && /Draft saved/.test(toast1), `EN heading -> "${EN_NEW}", AR heading "${arShown}" -> "${AR_NEW}" (Unsaved changes shown=${unsaved}); Save draft -> PUT ${s1.status()}, toast "${toast1}", header "${header1.replace(/\s+/g, ' ')}"`, [arShot, await L.shot(page, '04_about_saved_draft')]);

  // ---- second save of the same draft (are earlier saved drafts kept? SRS §7 #93)
  rec.screen = 'save-draft-2';
  let i2 = await fieldIndex(page, 'Heading', { value: EN_NEW });
  await field(page, i2).fill(`${EN_NEW} 2`);
  n0 = await L.toastCount(page);
  const save2 = page.waitForResponse((r) => r.url().endsWith('/v1/cms/collections/pages/about') && r.request().method() === 'PUT', { timeout: 30000 });
  await page.getByRole('button', { name: /^Save/ }).click();
  const s2 = await save2;
  await L.waitToast(page, n0);
  await settle();
  i2 = await fieldIndex(page, 'Heading', { value: `${EN_NEW} 2` });
  await field(page, i2).fill(EN_NEW);
  n0 = await L.toastCount(page);
  const save3 = page.waitForResponse((r) => r.url().endsWith('/v1/cms/collections/pages/about') && r.request().method() === 'PUT', { timeout: 30000 });
  await page.getByRole('button', { name: /^Save/ }).click();
  const s3 = await save3;
  await L.waitToast(page, n0);
  await settle();
  rec.screen = 'versions-after-saves';
  await page.getByRole('button', { name: 'Versions' }).click();
  await L.sleep(1500);
  const versionsAfterSaves = await page.locator('section.panel').last().innerText();
  const verApi = (await L.apiCall(token(), 'GET', '/v1/cms/collections/pages/about/versions')).json;
  const docApi = (await L.apiCall(token(), 'GET', '/v1/cms/collections/pages/about')).json;
  out.versionsAfterSaves = { text: versionsAfterSaves, api: verApi, draftRevision: docApi.draft?.revision, author: docApi.draft?.author };
  L.check(rec, 'EDIT-02', s2.status() === 200 && s3.status() === 200, `three saves of the draft (revisions now ${docApi.draft?.revision}); versions list: ${verApi.map((v) => `v${v.number} ${v.status} by ${v.author}`).join('; ')}; panel text "${versionsAfterSaves.replace(/\s+/g, ' ').slice(0, 240)}"`, [await L.shot(page, '04_versions_after_three_saves')]);
  out.draftAuthorShown = header1;

  // ---- reload: the draft and the Arabic text come back exactly
  rec.screen = 'reload-roundtrip';
  await page.reload({ waitUntil: 'domcontentloaded' });
  await settle();
  const enBack = (await fieldIndex(page, 'Heading', { value: EN_NEW })) >= 0;
  await lang(page, 'العربية');
  await L.sleep(600);
  const iAr2 = await fieldIndex(page, 'Heading', { placeholder: EN_NEW, rtl: true });
  const arBack = iAr2 >= 0 ? await field(page, iAr2).inputValue() : null;
  const arStored = docApi.draft?.data?.ar?.blocks?.[valuesIdx]?.heading;
  const arDir = iAr2 >= 0 ? await field(page, iAr2).getAttribute('dir') : null;
  L.check(rec, 'EDIT-03', enBack && arBack === AR_NEW && arStored === AR_NEW && arDir === 'rtl', `after reload: EN draft value back=${enBack}; AR field "${arBack}" (dir=${arDir}); stored AR "${arStored}"; exact round trip=${arBack === AR_NEW && arStored === AR_NEW}`, [await L.shot(page, '04_reload_arabic_roundtrip')]);
  await lang(page, 'English');

  // ---- a second tab on the same document (stale later, for cms_no_draft)
  const page2 = await ctx.newPage();
  L.attach(page2, rec, 'editor-tab2');
  await page2.goto(`${L.CMS}/content/pages/about`, { waitUntil: 'domcontentloaded' });
  await settle(page2);

  // ---- C. preview
  rec.screen = 'preview';
  const popupP = ctx.waitForEvent('page', { timeout: 30000 });
  const tokResp = page.waitForResponse((r) => r.url().includes('/v1/cms/preview-token'), { timeout: 30000 });
  await page.getByRole('button', { name: 'Preview' }).click();
  const tr = await tokResp;
  const tj = await tr.json().catch(() => ({}));
  const previewUrl = tj.url ? new URL(tj.url) : null;
  out.preview = { status: tr.status(), host: previewUrl?.host, path: previewUrl?.pathname, params: previewUrl ? [...previewUrl.searchParams.keys()] : [], expires_at: tj.expires_at };
  let popup = null;
  try { popup = await popupP; } catch { /* none */ }
  let previewLanding = null;
  let previewAbout = null;
  if (popup) {
    L.attach(popup, rec, 'preview');
    await popup.waitForLoadState('domcontentloaded').catch(() => {});
    await L.sleep(3000);
    previewLanding = popup.url();
    const ck = (await ctx.cookies('http://kxsite.localhost:3000')).map((c) => ({ name: c.name, secure: c.secure, sameSite: c.sameSite, httpOnly: c.httpOnly }));
    out.preview.cookies = ck;
    await L.shot(popup, '04_preview_landing');
    rec.screen = 'preview-about';
    await popup.goto('http://kxsite.localhost:3000/about', { waitUntil: 'domcontentloaded' });
    await L.sleep(4000);
    previewAbout = await popup.content();
    await popup.getByText(EN_NEW).first().scrollIntoViewIfNeeded().catch(() => {});
    out.preview.aboutShowsDraft = previewAbout.includes(EN_NEW);
    L.check(rec, 'PREVIEW-01', tr.status() === 200 && out.preview.host === 'kxsite.localhost:3000' && out.preview.path === '/api/draft' && previewAbout.includes(EN_NEW),
      `preview-token ${tr.status()}: ${out.preview.host}${out.preview.path}?${out.preview.params.join('&')} (no page path in the link); popup landed on ${L.redactUrl(previewLanding)}; cookies ${JSON.stringify(ck)}; /about in draft mode shows "${EN_NEW}": ${out.preview.aboutShowsDraft}`,
      [await L.shot(popup, '04_preview_about_draft')]);
    L.check(rec, 'PREVIEW-02', /\/about/.test(previewLanding || ''), `preview opens the edited page itself: landed on ${L.redactUrl(previewLanding)} (edited: /about)`);
  } else {
    L.check(rec, 'PREVIEW-01', false, `no preview tab opened (preview-token ${tr.status()}, url ${tj.url ? 'set' : 'null'})`, [await L.shot(page, '04_preview_none')]);
  }
  // the public website must not show the draft
  const pubBefore = await sitePage('/about');
  L.check(rec, 'PREVIEW-03', !pubBefore.includes('E2E-TEST'), `public /about before publishing contains E2E-TEST: ${pubBefore.includes('E2E-TEST')}`);

  // ---- D. publish, time it
  rec.screen = 'publish';
  await page.bringToFront();
  const t = await publishAndTime(page, 'E2E-TEST publish', '/about', (h) => h.includes(EN_NEW), 'about_publish', 'pages:about');
  await settle();
  const header2 = await page.locator('main header p').first().innerText();
  L.check(rec, 'PUBLISH-01', t.publishStatus === 200 && /Published/.test(t.toast) && t.liveAfterS !== null && t.liveAfterS <= 60,
    `publish ${t.publishStatus}, toast "${t.toast}"; revalidate call reached the website after ${t.revalidateAfterS} s; http://localhost:3000/about shows "${EN_NEW}" after ${t.liveAfterS} s; header "${header2.replace(/\s+/g, ' ')}"`,
    [await L.shot(page, '04_after_publish')]);
  const arSite = await sitePage('/ar/about');
  const pubAr = await L.apiCall(null, 'GET', '/v1/content/pages/about?locale=ar');
  const arLive = pubAr.json?.data?.blocks?.[valuesIdx]?.heading;
  L.check(rec, 'PUBLISH-02', arLive === AR_NEW && arSite.includes(AR_NEW), `public API ?locale=ar values heading "${arLive}"; /ar/about shows it: ${arSite.includes(AR_NEW)}`);
  const site1 = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const sp = await site1.newPage();
  L.attach(sp, rec, 'website');
  await sp.goto(`${L.SITE}/about`, { waitUntil: 'domcontentloaded' });
  await L.sleep(3000);
  await sp.getByText(EN_NEW).first().scrollIntoViewIfNeeded().catch(() => {});
  await L.sleep(1500);
  const webShot = await L.shot(sp, '04_website_about_published');
  await sp.goto(`${L.SITE}/ar/about`, { waitUntil: 'domcontentloaded' });
  await L.sleep(3000);
  await sp.getByText(AR_NEW).first().scrollIntoViewIfNeeded().catch(() => {});
  await L.sleep(1500);
  const webArShot = await L.shot(sp, '04_website_ar_about_published');
  out.evidence = { webShot, webArShot };

  // manifest after publish (D55)
  rec.screen = 'manifest';
  const man = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  const sec = man.pages.find((p) => p.key === 'about')?.sections.find((s) => s.id === 'values');
  out.manifestAfter = { revision: man.revision, built_at: man.built_at, values: sec };
  L.check(rec, 'MANIFEST-01', sec?.title === EN_NEW && man.revision > baseManifest.revision, `manifest revision ${baseManifest.revision} -> ${man.revision}; about/values title "${sec?.title}"`);

  // ---- E. the stale tab publishes again: cms_no_draft
  rec.screen = 'stale-tab-publish';
  await page2.bringToFront();
  const n2 = await L.toastCount(page2);
  const nd = page2.waitForResponse((r) => /\/publish$/.test(r.url()), { timeout: 30000 });
  await page2.getByRole('button', { name: 'Publish', exact: true }).click();
  const ndr = await nd;
  const ndBody = await ndr.text().catch(() => '');
  const ndToast = await L.waitToast(page2, n2);
  L.check(rec, 'GUARD-no-draft', ndr.status() === 422 && /cms_no_draft/.test(ndBody) && /no draft to publish/i.test(ndToast), `stale tab Publish -> ${ndr.status()} ${L.redact(ndBody).slice(0, 200)}; toast "${ndToast}"`, [await L.shot(page2, '04_stale_tab_no_draft')]);
  await page2.close();

  // versions after publish
  rec.screen = 'versions-after-publish';
  await page.bringToFront();
  await page.getByRole('button', { name: 'Versions' }).click().catch(() => {});
  await L.sleep(1200);
  if (!(await page.getByText('Restore into draft').first().isVisible().catch(() => false))) {
    await page.getByRole('button', { name: 'Versions' }).click().catch(() => {});
    await L.sleep(1200);
  }
  const versionsAfterPublish = await page.locator('section.panel').last().innerText();
  out.versionsAfterPublish = versionsAfterPublish;
  L.check(rec, 'VERSIONS-01', /Version 1/.test(versionsAfterPublish) && /Restore into draft/.test(versionsAfterPublish), `versions panel after publish: "${versionsAfterPublish.replace(/\s+/g, ' ').slice(0, 300)}"`, [await L.shot(page, '04_versions_after_publish')]);

  // ---- F. restore the original (version 1) and publish it
  rec.screen = 'restore-v1';
  const v1 = page.locator('li', { hasText: /Version 1(?!\d)/ }).first();
  const n3 = await L.toastCount(page);
  const rs = page.waitForResponse((r) => /\/versions\/1\/restore$/.test(r.url()), { timeout: 30000 });
  await v1.getByRole('button', { name: 'Restore into draft' }).click();
  const rsr = await rs;
  const rsToast = await L.waitToast(page, n3);
  await settle();
  L.check(rec, 'RESTORE-01', rsr.status() === 200, `Restore version 1 -> ${rsr.status()}, toast "${rsToast}"`, [await L.shot(page, '04_restored_into_draft')]);
  const t2 = await publishAndTime(page, 'E2E-TEST restore original', '/about', (h) => !h.includes('E2E-TEST'), 'about_restore', 'pages:about');
  await settle();
  const afterEn = await L.apiCall(null, 'GET', '/v1/content/pages/about?locale=en');
  const afterAr = await L.apiCall(null, 'GET', '/v1/content/pages/about?locale=ar');
  const afterAdmin = (await L.apiCall(token(), 'GET', '/v1/cms/collections/pages/about')).json;
  const same = strip(afterEn.json.data) === strip(baseEn.json.data) && strip(afterAr.json.data) === strip(baseAr.json.data) && strip(afterAdmin.published.data) === strip(baseAdmin.published.data) && !afterAdmin.draft;
  const man2 = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  const sec2 = man2.pages.find((p) => p.key === 'about')?.sections.find((s) => s.id === 'values');
  L.check(rec, 'RESTORE-02', t2.publishStatus === 200 && same && t2.liveAfterS !== null && sec2?.title === EN_OLD,
    `restored original published as v${afterEn.json.version}: data identical to the baseline (en, ar, stored)=${same}, no open draft=${!afterAdmin.draft}; website /about without E2E-TEST after ${t2.liveAfterS} s (revalidate after ${t2.revalidateAfterS} s); manifest values title "${sec2?.title}"`,
    [await L.shot(page, '04_after_restore_publish')]);
  await site1.close();
} catch (e) {
  L.note(rec, `ERROR ${e?.stack || e}`);
  await L.shot(page, '04_error').catch(() => {});
  process.exitCode = 1;
} finally {
  await L.closeAs(ctx, 'e2eeditor');
  L.writeRetry(`${L.OUT}/run_04_edit_publish_details.json`, JSON.stringify(out, null, 2));
  L.saveRun(rec);
  await browser.close().catch(() => {});
}
