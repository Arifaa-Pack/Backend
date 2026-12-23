// CMS e2e 6: the media library. Upload a small PNG and a small WebM (browser -> presigned PUT to MinIO -> confirm),
// the public URL shows the file, alt text in English and Arabic, the same file twice, a wrong type and oversized files
// (in the screens and at the API: cms_media_type / cms_media_size), then the image used as a product's photo with a
// name change (E2E-TEST), published, checked on the website and in the site map, and the product restored.
// Test files are made in memory (the C: drive was full): nothing is written to disk but the evidence.
import zlib from 'node:zlib';
import crypto from 'node:crypto';
import * as L from './cms_lib.mjs';

const rec = L.recorder('06_media');
const out = {};
const browser = await L.launch();
const { ctx, page } = await L.openAs(browser, 'e2eeditor', rec, 'editor');
const tok = () => rec.tokens.editor;
const settle = async (p = page) => {
  await p.waitForLoadState('networkidle').catch(() => {});
  await p.locator('[aria-label="Loading"]').first().waitFor({ state: 'detached', timeout: 20000 }).catch(() => {});
  await L.sleep(1000);
};

// ---- a real 96x64 PNG (stripes), built here
function png(w, h, seed) {
  const raw = Buffer.alloc((w * 3 + 1) * h);
  for (let y = 0; y < h; y++) {
    raw[y * (w * 3 + 1)] = 0;
    for (let x = 0; x < w; x++) {
      const o = y * (w * 3 + 1) + 1 + x * 3;
      const band = Math.floor((x + y + seed) / 12) % 3;
      raw[o] = band === 0 ? 200 : 30; raw[o + 1] = band === 1 ? 160 : 40; raw[o + 2] = band === 2 ? 220 : 50;
    }
  }
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type), data]);
    const crc = Buffer.alloc(4); crc.writeUInt32BE(zlib.crc32(td) >>> 0);
    return Buffer.concat([len, td, crc]);
  };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}
const sha = (b) => crypto.createHash('sha256').update(b).digest('hex');

async function uploadVia(p, files, expectApi = true) {
  const n0 = await L.toastCount(p);
  const c0 = rec.calls.length;
  await p.locator('input[type=file]').first().setInputFiles(files);
  const toast = await L.waitToast(p, n0, 60000);
  await L.sleep(expectApi ? 2500 : 1000);
  const calls = rec.calls.slice(c0).map((c) => `${c.method} ${c.url.replace(L.CMS, '').replace(/\?.*$/, '?…')} ${c.status}`);
  return { toast, calls };
}

try {
  const image = png(96, 64, 7);
  const imageSha = sha(image);
  out.image = { bytes: image.length, sha256: imageSha };

  // ---- a 1.5 s WebM made by the browser (MediaRecorder on a canvas)
  const maker = await ctx.newPage();
  await maker.goto(`${L.CMS}/login`);
  const webmB64 = await maker.evaluate(async () => {
    const c = document.createElement('canvas'); c.width = 160; c.height = 90;
    const g = c.getContext('2d');
    const r = new MediaRecorder(c.captureStream(15), { mimeType: 'video/webm;codecs=vp8' });
    const parts = []; r.ondataavailable = (e) => parts.push(e.data);
    let i = 0; const tm = setInterval(() => { g.fillStyle = `hsl(${i * 25},80%,50%)`; g.fillRect(0, 0, 160, 90); g.fillStyle = '#000'; g.font = '18px sans-serif'; g.fillText(`E2E-TEST ${i++}`, 10, 50); }, 66);
    r.start(200);
    await new Promise((s) => setTimeout(s, 1500));
    const stopped = new Promise((s) => { r.onstop = s; });
    r.stop(); clearInterval(tm); await stopped;
    const b = new Uint8Array(await new Blob(parts, { type: 'video/webm' }).arrayBuffer());
    let s = ''; for (const x of b) s += String.fromCharCode(x);
    return btoa(s);
  });
  await maker.close();
  const webm = Buffer.from(webmB64, 'base64');
  out.video = { bytes: webm.length, sha256: sha(webm) };

  // ---- 1. upload the PNG in the library
  rec.screen = 'media-upload-png';
  await page.goto(`${L.CMS}/media`, { waitUntil: 'domcontentloaded' });
  await settle();
  const before = (await L.apiCall(tok(), 'GET', '/v1/cms/media')).json || [];
  const u1 = await uploadVia(page, { name: 'E2E-TEST-image.png', mimeType: 'image/png', buffer: image });
  await settle();
  const lib1 = (await L.apiCall(tok(), 'GET', '/v1/cms/media')).json || [];
  const mine = lib1.find((m) => m.filename === 'E2E-TEST-image.png');
  out.png = { upload: u1, item: mine };
  let thumbOk = false;
  if (mine) {
    thumbOk = await page.locator(`img[src="${mine.src}"]`).first().evaluate((img) => img.complete && img.naturalWidth > 0).catch(() => false);
  }
  const pub = mine ? await fetch(mine.src) : null;
  const pubType = pub?.headers.get('content-type');
  const pubBytes = pub ? Buffer.from(await pub.arrayBuffer()) : Buffer.alloc(0);
  L.check(rec, 'MEDIA-01', Boolean(mine) && /uploaded/.test(u1.toast) && u1.calls.some((c) => /^PUT http:\/\/kxmedia\.localhost:39500\/.* 200$/.test(c)) && thumbOk && pub?.status === 200 && sha(pubBytes) === imageSha,
    `PNG ${image.length} B: toast "${u1.toast}"; calls ${u1.calls.join(' → ')}; library ${before.length}→${lib1.length}, item ${mine ? `${mine.content_type} ${mine.width}×${mine.height} src ${mine.src}` : 'missing'}; thumbnail loaded=${thumbOk}; public URL ${pub?.status} ${pubType}, same bytes=${sha(pubBytes) === imageSha}`,
    [await L.shot(page, '06_media_png_uploaded')]);

  // ---- 2. alt text, English and Arabic
  rec.screen = 'media-alt';
  if (mine) {
    const card = page.locator('li', { hasText: 'E2E-TEST-image.png' }).first();
    await card.getByLabel('Alt text in English').fill('E2E-TEST image alt');
    await card.getByLabel('Alt text in Arabic').fill('صورة اختبار E2E-TEST');
    const n0 = await L.toastCount(page);
    await card.getByRole('button', { name: 'Save alt text' }).click();
    const t = await L.waitToast(page, n0);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await settle();
    const card2 = page.locator('li', { hasText: 'E2E-TEST-image.png' }).first();
    const en = await card2.getByLabel('Alt text in English').inputValue();
    const ar = await card2.getByLabel('Alt text in Arabic').inputValue();
    L.check(rec, 'MEDIA-02', /Alt text saved/.test(t) && en === 'E2E-TEST image alt' && ar === 'صورة اختبار E2E-TEST', `alt text saved: toast "${t}"; after reload EN "${en}", AR "${ar}"`, [await L.shot(page, '06_media_alt_saved')]);
  }

  // ---- 3. the same file again: no second copy
  rec.screen = 'media-duplicate';
  const u2 = await uploadVia(page, { name: 'E2E-TEST-image-again.png', mimeType: 'image/png', buffer: image });
  const lib2 = (await L.apiCall(tok(), 'GET', '/v1/cms/media')).json || [];
  L.check(rec, 'MEDIA-03', lib2.length === lib1.length && !u2.calls.some((c) => c.startsWith('PUT http://kxmedia')), `same bytes under another name: toast "${u2.toast}"; calls ${u2.calls.join(' → ')}; library ${lib1.length}→${lib2.length} (no PUT to storage)`);

  // ---- 4. the WebM video
  rec.screen = 'media-upload-webm';
  const u3 = await uploadVia(page, { name: 'E2E-TEST-video.webm', mimeType: 'video/webm', buffer: webm });
  await settle();
  const lib3 = (await L.apiCall(tok(), 'GET', '/v1/cms/media')).json || [];
  const vid = lib3.find((m) => m.filename === 'E2E-TEST-video.webm');
  let playable = false;
  if (vid) {
    playable = await page.locator(`video[src="${vid.src}"][controls]`).first().evaluate(async (v) => {
      for (let i = 0; i < 40 && v.readyState < 1; i++) await new Promise((s) => setTimeout(s, 250));
      return v.readyState >= 1 && v.duration > 0;
    }).catch(() => false);
  }
  out.webm = { upload: u3, item: vid, playable };
  L.check(rec, 'MEDIA-04', Boolean(vid) && playable, `WebM ${webm.length} B: toast "${u3.toast}"; calls ${u3.calls.join(' → ')}; item ${vid ? `${vid.content_type} src ${vid.src}` : 'missing'}; the player loaded its metadata=${playable}`, [await L.shot(page, '06_media_webm_uploaded')]);

  // ---- 5. wrong type and oversized files in the screen
  rec.screen = 'media-wrong-type';
  const gif = Buffer.from('R0lGODlhAQABAIAAAP///wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw==', 'base64');
  const u4 = await uploadVia(page, { name: 'E2E-TEST-file.gif', mimeType: 'image/gif', buffer: gif }, false);
  L.check(rec, 'MEDIA-05', /isn't allowed/.test(u4.toast) && !u4.calls.some((c) => c.includes('/v1/cms/media/uploads')), `GIF in the library: toast "${u4.toast}"; API calls ${u4.calls.length ? u4.calls.join(' → ') : 'none (refused in the browser)'}`, [await L.shot(page, '06_media_wrong_type')]);
  rec.screen = 'media-too-big-backend';
  const big = Buffer.alloc(15_200_000); image.copy(big, 0); // 15.2 MB: under the screen's 15 MiB, over the API's 15 MB
  const u5 = await uploadVia(page, { name: 'E2E-TEST-big.png', mimeType: 'image/png', buffer: big }, true);
  const big5 = rec.calls.filter((c) => c.url.includes('/v1/cms/media/uploads') && c.status === 422).pop();
  L.check(rec, 'MEDIA-06', /too large/i.test(u5.toast) && Boolean(big5) && /cms_media_size/.test(big5?.body || ''), `15,200,000-byte PNG: toast "${u5.toast}"; calls ${u5.calls.join(' → ')}; API answer ${big5?.body?.slice(0, 160)}`, [await L.shot(page, '06_media_too_big_api')]);
  rec.screen = 'media-too-big-screen';
  const huge = Buffer.alloc(16 * 1024 * 1024 + 10); image.copy(huge, 0);
  const u6 = await uploadVia(page, { name: 'E2E-TEST-huge.png', mimeType: 'image/png', buffer: huge }, false);
  L.check(rec, 'MEDIA-07', /too large/i.test(u6.toast) && !u6.calls.some((c) => c.includes('/v1/cms/media/uploads')), `16 MiB PNG: toast "${u6.toast}"; API calls ${u6.calls.length ? u6.calls.join(' → ') : 'none'}`);

  // ---- 6. the same refusals at the API
  rec.screen = 'media-api-refusals';
  const t1 = await L.apiCall(tok(), 'POST', '/v1/cms/media/uploads', { filename: 'E2E-TEST.gif', content_type: 'image/gif', size: 100, sha256: 'a'.repeat(64), alt: {} });
  const t2 = await L.apiCall(tok(), 'POST', '/v1/cms/media/uploads', { filename: 'E2E-TEST.html', content_type: 'text/html', size: 100, sha256: 'b'.repeat(64), alt: {} });
  const t3 = await L.apiCall(tok(), 'POST', '/v1/cms/media/uploads', { filename: 'E2E-TEST.mp4', content_type: 'video/mp4', size: 300_000_001, sha256: 'c'.repeat(64), alt: {} });
  const t4 = await L.apiCall(tok(), 'POST', '/v1/cms/media/uploads', { filename: 'E2E-TEST.png', content_type: 'image/png', size: 15_000_001, sha256: 'd'.repeat(64), alt: {} });
  out.apiRefusals = [t1, t2, t3, t4].map((x) => ({ status: x.status, reason: x.json?.reason, detail: x.json?.detail }));
  L.check(rec, 'MEDIA-08', t1.json?.reason === 'cms_media_type' && t2.json?.reason === 'cms_media_type' && t3.json?.reason === 'cms_media_size' && t4.json?.reason === 'cms_media_size',
    `API: image/gif ${t1.status} ${t1.json?.reason}; text/html ${t2.status} ${t2.json?.reason}; MP4 300,000,001 B ${t3.status} ${t3.json?.reason}; PNG 15,000,001 B ${t4.status} ${t4.json?.reason} ("${t4.json?.detail}")`);
  const conf = await L.apiCall(tok(), 'POST', `/v1/cms/media/${crypto.randomUUID()}/confirm`, { width: 1, height: 1 });
  L.check(rec, 'MEDIA-09', conf.status === 404, `confirm of an unknown asset: ${conf.status} ${conf.json?.detail ?? ''}`);

  // ---- 7. the image in a product, with a name change, published; then restored
  rec.screen = 'product-media-edit';
  const prodPath = '/v1/cms/collections/products/ac-8325';
  const baseAdmin = (await L.apiCall(tok(), 'GET', prodPath)).json;
  if (baseAdmin.draft) throw new Error('products/ac-8325 already has an open draft: not touching it');
  const basePublic = (await L.apiCall(null, 'GET', '/v1/content/products/ac-8325')).json;
  const baseManifest = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  L.writeRetry(`${L.OUT}/baseline_products_ac-8325.json`, JSON.stringify({ admin_published: baseAdmin.published, public: basePublic }, null, 2));
  const NAME_OLD = baseAdmin.published.data.en.name;
  const NAME_NEW = `${NAME_OLD} E2E-TEST`;
  await page.goto(`${L.CMS}/content/products/ac-8325`, { waitUntil: 'domcontentloaded' });
  await settle();
  const nameIdx = await page.evaluate((v) => [...document.querySelectorAll('section.panel input, section.panel textarea')].findIndex((e) => e.value === v), NAME_OLD);
  await page.locator('section.panel input, section.panel textarea').nth(nameIdx).fill(NAME_NEW);
  await page.getByRole('button', { name: 'Choose file' }).first().click();
  await page.locator('button[title="E2E-TEST-image.png"]').first().click();
  await L.sleep(800);
  const chosen = await page.getByText('E2E-TEST-image.png').first().isVisible().catch(() => false);
  const n0 = await L.toastCount(page);
  const sv = page.waitForResponse((r) => r.url().endsWith(prodPath) && r.request().method() === 'PUT', { timeout: 30000 });
  await page.getByRole('button', { name: /^Save/ }).click();
  const svr = await sv;
  const svToast = await L.waitToast(page, n0);
  await settle();
  L.check(rec, 'MEDIA-10', svr.status() === 200 && chosen, `ac-8325: name "${NAME_NEW}", photo 1 = library image (shown in the field=${chosen}); Save ${svr.status()} "${svToast}"`, [await L.shot(page, '06_product_photo_chosen')]);
  rec.screen = 'product-media-publish';
  const t = await L.publishAndTime(page, { note: 'E2E-TEST publish with photo', path: '/products/ac-8325', contains: (h) => h.includes('Lid E2E-TEST') && h.includes(imageSha), tag: 'products:ac-8325' });
  out.productPublish = t;
  const pubAfter = (await L.apiCall(null, 'GET', '/v1/content/products/ac-8325')).json;
  const photo = pubAfter?.product?.data?.photos?.[0];
  const man = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  const mp = man.products.find((p) => p.id === 'ac-8325');
  out.productAfter = { photo, manifest: mp, manifestRevision: [baseManifest.revision, man.revision] };
  L.check(rec, 'MEDIA-11', t.publishStatus === 200 && t.liveAfterS !== null && photo?.src?.includes(imageSha) && photo?.alt === 'E2E-TEST image alt',
    `publish ${t.publishStatus} "${t.toast}"; /products/ac-8325 shows the new name and the library image after ${t.liveAfterS} s (revalidate after ${t.revalidateAfterS} s); public API photo src ${photo?.src}, alt "${photo?.alt}", ${photo?.width}×${photo?.height} ${photo?.content_type}`);
  L.check(rec, 'MANIFEST-02', mp?.name === NAME_NEW && man.revision > baseManifest.revision, `manifest revision ${baseManifest.revision}→${man.revision}; ac-8325 name "${mp?.name}", has_photo ${mp?.has_photo}`);
  const web = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const wp = await web.newPage();
  L.attach(wp, rec, 'website');
  await wp.goto(`${L.SITE}/products/ac-8325`, { waitUntil: 'domcontentloaded' });
  await L.sleep(4000);
  const imgOnSite = await wp.evaluate((h) => [...document.images].filter((i) => i.currentSrc.includes(h) || decodeURIComponent(i.currentSrc).includes(h)).map((i) => ({ src: i.currentSrc.slice(0, 160), loaded: i.complete && i.naturalWidth > 0, w: i.naturalWidth })), imageSha);
  out.imgOnSite = imgOnSite;
  L.check(rec, 'MEDIA-12', imgOnSite.some((i) => i.loaded), `website /products/ac-8325 images from the CMS library: ${JSON.stringify(imgOnSite)}`, [await L.shot(wp, '06_website_product_with_cms_image')]);
  await web.close();

  // restore the original product (version before the test) and publish it
  rec.screen = 'product-restore';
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
  const tr = await L.publishAndTime(page, { note: 'E2E-TEST restore original', path: '/products/ac-8325', contains: (h) => !h.includes('E2E-TEST') && !h.includes(imageSha), tag: 'products:ac-8325' });
  out.productRestore = tr;
  const finAdmin = (await L.apiCall(tok(), 'GET', prodPath)).json;
  const finPublic = (await L.apiCall(null, 'GET', '/v1/content/products/ac-8325')).json;
  const man2 = (await L.apiCall(null, 'GET', '/v1/content/manifest')).json;
  const same = JSON.stringify(finAdmin.published.data) === JSON.stringify(baseAdmin.published.data) && JSON.stringify(finPublic.product.data) === JSON.stringify(basePublic.product.data) && !finAdmin.draft;
  L.check(rec, 'RESTORE-03', rsr.status() === 200 && tr.publishStatus === 200 && same && man2.products.find((p) => p.id === 'ac-8325')?.name === NAME_OLD && tr.liveAfterS !== null,
    `restore v${origNo} -> ${rsr.status()} "${rsToast}"; publish ${tr.publishStatus}; data identical to the baseline=${same}; website back after ${tr.liveAfterS} s; manifest name "${man2.products.find((p) => p.id === 'ac-8325')?.name}"`,
    [await L.shot(page, '06_product_restored')]);
} catch (e) {
  L.note(rec, `ERROR ${e?.stack || e}`);
  await L.shot(page, '06_error').catch(() => {});
  process.exitCode = 1;
} finally {
  await L.closeAs(ctx, 'e2eeditor');
  L.writeRetry(`${L.OUT}/run_06_media_details.json`, JSON.stringify(out, null, 2));
  L.saveRun(rec);
  await browser.close().catch(() => {});
}
