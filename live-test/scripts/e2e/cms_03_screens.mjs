// CMS e2e 3: every screen as the content editor: overview, every collection list, one document per kind
// (page, product, family, story, client, tour chapter, station, industry, site settings) in English and Arabic,
// the versions panel, and the media library. Records console errors and failed calls per screen.
import fs from 'node:fs';
import * as L from './cms_lib.mjs';

const rec = L.recorder('03_screens');
const browser = await L.launch();
const { ctx, page } = await L.openAs(browser, 'e2eeditor', rec, 'editor');
const results = { lists: [], docs: [], media: null };

const settle = async () => {
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.locator('[aria-label="Loading"]').first().waitFor({ state: 'detached', timeout: 20000 }).catch(() => {});
  await L.sleep(1200);
};
const callsSince = (i) => rec.calls.slice(i);

try {
  const token = rec.tokens.editor;
  // ---- the collections the CMS lists
  const cols = (await L.apiCall(token, 'GET', '/v1/cms/collections')).json;
  L.check(rec, 'SCREENS-00', Array.isArray(cols) && cols.length === 12, `GET /v1/cms/collections: ${cols?.length} types: ${cols?.map((c) => c.name).join(', ')}`);

  // ---- every collection list
  for (const c of cols) {
    rec.screen = `list:${c.name}`;
    const i0 = rec.calls.length;
    const c0 = rec.console.length;
    const t0 = Date.now();
    await page.goto(`${L.CMS}/content/${c.name}`, { waitUntil: 'domcontentloaded' });
    await settle();
    const ms = Date.now() - t0;
    const url = page.url();
    const h1 = await page.getByRole('heading', { level: 1 }).first().innerText().catch(() => '');
    const items = await page.locator('main ul.panel > li a').count().catch(() => 0);
    const apiDocs = (await L.apiCall(token, 'GET', `/v1/cms/collections/${c.name}`)).json || [];
    const bad = callsSince(i0).filter((x) => x.status >= 400);
    const errs = rec.console.slice(c0).filter((x) => x.type === 'error');
    const ev = await L.shot(page, `03_list_${c.name}`);
    const ok = c.single ? url.endsWith(`/content/${c.name}/${c.name}`) : items === apiDocs.length;
    results.lists.push({ name: c.name, title: c.title, single: c.single, url, h1, shown: items, api: apiDocs.length, ms, bad: bad.length, consoleErrors: errs.length });
    L.check(rec, `LIST-${c.name}`, ok && !bad.length && !errs.length, `${c.title}: ${c.single ? `single type opens ${url.replace(L.CMS, '')}` : `${items} rows shown / ${apiDocs.length} from API`}, h1 "${h1}", ${ms} ms, failed calls ${bad.length}, console errors ${errs.length}`, [ev]);
  }

  // ---- one document of each kind, EN then AR
  const pick = async (col, prefer) => {
    const docs = (await L.apiCall(token, 'GET', `/v1/cms/collections/${col}`)).json || [];
    return (docs.find((d) => d.key === prefer) || docs[0])?.key;
  };
  const targets = [
    ['pages', 'about'], ['products', 'ac-8325'], ['families', 'containers'], ['stories', null], ['clients', null],
    ['tour_chapters', null], ['stations', null], ['industries', null], ['site', 'site'],
  ];
  for (const [col, prefer] of targets) {
    const key = await pick(col, prefer);
    if (!key) { L.note(rec, `no document in ${col}`); continue; }
    const api = (await L.apiCall(token, 'GET', `/v1/cms/collections/${col}/${key}`)).json;
    rec.screen = `doc:${col}/${key}:en`;
    const i0 = rec.calls.length;
    const c0 = rec.console.length;
    const t0 = Date.now();
    await page.goto(`${L.CMS}/content/${col}/${key}`, { waitUntil: 'domcontentloaded' });
    await settle();
    const ms = Date.now() - t0;
    const h1 = await page.getByRole('heading', { level: 1 }).first().innerText().catch(() => '');
    const statusLine = await page.locator('main header p').first().innerText().catch(() => '');
    const h2 = await page.locator('section.panel h2').first().innerText().catch(() => '');
    const inputsEn = await page.locator('section.panel input:not([type=number]), section.panel textarea').count();
    const enShot = await L.shotFull(page, `03_doc_${col}_${key}_en`);
    // values shown vs the stored English: every non-empty top-level string must be in a field
    const en = (api?.published ?? api?.draft)?.data?.en ?? {};
    const shownValues = await page.locator('section.panel input, section.panel textarea, section.panel select').evaluateAll((els) => els.map((e) => e.value));
    const topStrings = Object.entries(en).filter(([, v]) => typeof v === 'string' && v.trim());
    const missingTop = topStrings.filter(([, v]) => !shownValues.includes(v)).map(([k]) => k);
    // Arabic tab
    rec.screen = `doc:${col}/${key}:ar`;
    await page.getByRole('group', { name: 'Language' }).getByRole('button', { name: 'العربية' }).click();
    await L.sleep(800);
    const rtlInputs = await page.locator('section.panel [dir=rtl]').count();
    const shared = await page.getByText('Same as English (shared)').count();
    const arHint = await page.getByText('Translate the text here.', { exact: false }).isVisible().catch(() => false);
    const arShot = await L.shotFull(page, `03_doc_${col}_${key}_ar`);
    const ar = (api?.published ?? api?.draft)?.data?.ar ?? {};
    const arValues = await page.locator('section.panel [dir=rtl]').evaluateAll((els) => els.map((e) => e.value));
    const arTop = Object.entries(ar).filter(([, v]) => typeof v === 'string' && v.trim());
    const arMissing = arTop.filter(([, v]) => !arValues.includes(v)).map(([k]) => k);
    // versions panel
    rec.screen = `doc:${col}/${key}:versions`;
    await page.getByRole('group', { name: 'Language' }).getByRole('button', { name: 'English' }).click();
    await page.getByRole('button', { name: 'Versions' }).click();
    await L.sleep(1500);
    const versionsText = await page.locator('section.panel').last().innerText().catch(() => '');
    const verShot = await L.shot(page, `03_doc_${col}_${key}_versions`);
    const bad = callsSince(i0).filter((x) => x.status >= 400);
    const errs = rec.console.slice(c0).filter((x) => x.type === 'error');
    const pageErrs = rec.pageErrors.filter((x) => x.screen.startsWith(`doc:${col}/${key}`));
    const doc = { col, key, h1, h2, statusLine, ms, inputsEn, rtlInputs, shared, arHint, missingTop, arTopKeys: arTop.map(([k]) => k), arMissing, versionsText: versionsText.slice(0, 600), bad, consoleErrors: errs, pageErrors: pageErrs, enKeys: Object.keys(en), arKeys: Object.keys(ar) };
    results.docs.push(doc);
    L.check(rec, `DOC-${col}`, !bad.length && !errs.length && !pageErrs.length && !missingTop.length && h2.length > 0,
      `${col}/${key}: h1 "${h1}", form title "${h2}", status "${statusLine.replace(/\s+/g, ' ')}", ${inputsEn} EN text fields, AR: ${rtlInputs} rtl fields / ${shared} shared, AR keys stored [${Object.keys(ar).join(',')}], missing EN top-level values [${missingTop.join(',')}], missing AR values [${arMissing.join(',')}], ${ms} ms, failed ${bad.length}, console errors ${errs.length}`,
      [enShot, arShot, verShot]);
  }

  // ---- maps (dict) fields: family synonyms, site theme colours / fonts
  rec.screen = 'doc:families/containers:synonyms';
  const fam = (await L.apiCall(token, 'GET', '/v1/cms/collections/families/containers')).json;
  const syn = fam?.published?.data?.en?.synonyms ?? fam?.draft?.data?.en?.synonyms;
  await page.goto(`${L.CMS}/content/families/containers`, { waitUntil: 'domcontentloaded' });
  await settle();
  const synSet = page.locator('fieldset', { has: page.getByRole('button', { name: /^Synonyms/ }) }).first();
  const synInputs = await synSet.locator('input, textarea').count().catch(() => -1);
  const synShot = await L.shotFull(page, '03_family_synonyms');
  results.synonyms = { stored: syn, inputs: synInputs };
  L.check(rec, 'DOC-family-synonyms', synInputs > 0, `families/containers: stored synonyms ${JSON.stringify(syn)?.slice(0, 200)}; inputs in the "Synonyms" group: ${synInputs}`, [synShot]);

  rec.screen = 'doc:site/site:theme';
  const site = (await L.apiCall(token, 'GET', '/v1/cms/collections/site/site')).json;
  const theme = site?.published?.data?.en?.theme ?? site?.draft?.data?.en?.theme;
  await page.goto(`${L.CMS}/content/site/site`, { waitUntil: 'domcontentloaded' });
  await settle();
  const themeSet = page.locator('fieldset', { has: page.getByRole('button', { name: /^Theme/ }) }).first();
  const themeInputs = await themeSet.locator('input, textarea').count().catch(() => -1);
  const themeText = await themeSet.innerText().catch(() => '');
  await themeSet.scrollIntoViewIfNeeded().catch(() => {});
  const themeShot = await L.shot(page, '03_site_theme');
  results.theme = { stored: theme, inputs: themeInputs, text: themeText.slice(0, 300) };
  L.check(rec, 'DOC-site-theme', themeInputs > 0, `site/site: stored theme ${JSON.stringify(theme)?.slice(0, 200)}; inputs in the "Theme" group: ${themeInputs}; group text "${themeText.replace(/\s+/g, ' ').slice(0, 120)}"`, [themeShot]);

  // ---- media library
  rec.screen = 'media';
  const i0 = rec.calls.length;
  const c0 = rec.console.length;
  await page.goto(`${L.CMS}/media`, { waitUntil: 'domcontentloaded' });
  await settle();
  const mediaCount = await page.locator('main ul > li').count();
  const mediaText = await page.locator('main').innerText();
  const mShot = await L.shot(page, '03_media_library');
  const kinds = await page.getByRole('group', { name: 'File type' }).innerText().catch(() => '');
  const bad = callsSince(i0).filter((x) => x.status >= 400);
  const errs = rec.console.slice(c0).filter((x) => x.type === 'error');
  results.media = { mediaCount, kinds: kinds.replace(/\s+/g, ' '), empty: /No files yet/.test(mediaText), bad, errs };
  L.check(rec, 'MEDIA-screen', !bad.length && !errs.length, `/media: ${mediaCount} files, filters "${kinds.replace(/\s+/g, ' ')}", empty-state=${/No files yet/.test(mediaText)}, failed ${bad.length}, console errors ${errs.length}`, [mShot]);

  // ---- an unknown collection and an unknown key
  rec.screen = 'unknown-collection';
  await page.goto(`${L.CMS}/content/e2e-test-nothing`, { waitUntil: 'domcontentloaded' });
  await settle();
  const unk = await page.locator('main').innerText();
  results.unknownCollection = unk.slice(0, 200);
  L.check(rec, 'SCREENS-unknown-collection', /doesn't exist|not found|unknown/i.test(unk), `/content/e2e-test-nothing shows "${unk.replace(/\s+/g, ' ').slice(0, 160)}"`, [await L.shot(page, '03_unknown_collection')]);
} catch (e) {
  L.note(rec, `ERROR ${e?.stack || e}`);
  await L.shot(page, '03_error').catch(() => {});
  process.exitCode = 1;
} finally {
  fs.writeFileSync(`${L.OUT}/run_03_screens_details.json`, JSON.stringify(results, null, 2));
  L.saveRun(rec);
  await L.closeAs(ctx, 'e2eeditor');
  await browser.close();
}
