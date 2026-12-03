// Website pages, EN and AR (no AI, no chat session): every page loads, the content is the CMS's, images load,
// no console errors, RTL on /ar, the 404 page, the old-site redirects, /sitemap.xml and /robots.txt.
//   node live-test/scripts/e2e/web_pages.mjs
// Output: live-test/results/e2e/website/pages.json + web_page_*.png
import fs from 'node:fs';
import { launch, record, shot, writeJson, sleep, SITE, API, PRICE_RE } from './web_lib.mjs';

const DEV_LOG = process.env.WEBSITE_DEV_LOG || 'C:/Users/HEADUS~1/AppData/Local/Temp/claude/9921b7e85efa223a/b1c750fd-6e6c-48fa-8489-c50ea6af4387/scratchpad/e2e/logs/website-dev.log';
const logStart = fs.existsSync(DEV_LOG) ? fs.statSync(DEV_LOG).size : 0;
const startedAt = new Date().toISOString();

const manifest = await (await fetch(`${API}/v1/content/manifest`)).json();
const famCount = Object.fromEntries(manifest.families.map((f) => [f.id, manifest.products.filter((p) => p.family === f.id).length]));
const cmsPage = async (slug, locale) => { const r = await fetch(`${API}/v1/content/pages/${slug}?locale=${locale}`); return r.ok ? r.json() : null; };
const cmsProduct = async (id, locale) => { const r = await fetch(`${API}/v1/content/products/${id}?locale=${locale}`); return r.ok ? r.json() : null; };

const PAGES = [];
for (const loc of ['en', 'ar']) {
  const p = (x) => (loc === 'ar' ? (x === '/' ? '/ar' : `/ar${x}`) : x);
  PAGES.push(
    { name: `${loc}_home`, path: p('/'), slug: 'home', loc },
    { name: `${loc}_products`, path: p('/products'), slug: 'products', loc },
    { name: `${loc}_products_foil`, path: `${p('/products')}?family=foil`, slug: 'products', loc, family: 'foil' },
    { name: `${loc}_products_containers`, path: `${p('/products')}?family=containers`, slug: 'products', loc, family: 'containers' },
    { name: `${loc}_products_microwave`, path: `${p('/products')}?family=microwave`, slug: 'products', loc, family: 'microwave' },
    { name: `${loc}_product_ac-8325`, path: p('/products/ac-8325'), product: 'ac-8325', loc },
    { name: `${loc}_product_mw-500-black`, path: p('/products/mw-500-black'), product: 'mw-500-black', loc },
    { name: `${loc}_about`, path: p('/about'), slug: 'about', loc },
    { name: `${loc}_quality`, path: p('/quality'), slug: 'quality', loc },
    { name: `${loc}_clients`, path: p('/clients'), slug: 'clients', loc },
    { name: `${loc}_contact`, path: p('/contact'), slug: 'contact', loc },
    { name: `${loc}_404`, path: p('/no-such-page-e2e'), notFound: true, loc },
  );
}
// more product pages (EN): one per family
for (const id of ['foil-30', 'sr-pla-6550', 'cup-14082', 'pot-22', 'cut-black-spoon', 'cling-30']) PAGES.push({ name: `en_product_${id}`, path: `/products/${id}`, product: id, loc: 'en' });
PAGES.push({ name: 'en_404_product', path: '/products/no-such-product', notFound: true, loc: 'en' });

const norm = (s) => String(s || '').normalize('NFKC').replace(/[\u00ad\u200b-\u200f]/g, '').replace(/[\s\p{P}\p{S}]+/gu, '').toLowerCase();

async function scrollThrough(page, steps = 28) {
  for (let i = 0; i < steps; i++) {
    await page.mouse.wheel(0, 900);
    await sleep(220);
    const atEnd = await page.evaluate(() => innerHeight + scrollY >= document.documentElement.scrollHeight - 4).catch(() => true);
    if (atEnd) break;
  }
  await sleep(1500);
}

const { browser, context } = await launch();
const results = [];
for (const pg of PAGES) {
  const page = await context.newPage();
  await page.mouse.move(700, 450);
  const rec = record(page);
  const t0 = Date.now();
  let status = null;
  let err = null;
  try {
    const resp = await page.goto(SITE + pg.path, { waitUntil: 'load', timeout: 120_000 });
    status = resp?.status() ?? null;
  } catch (e) { err = String(e.message).slice(0, 200); }
  const msLoad = Date.now() - t0;
  await sleep(3000);
  const top = await shot(page, `web_page_${pg.name}`);
  const info = await page.evaluate(() => {
    const html = document.documentElement;
    const main = document.querySelector('main') || document.body;
    const navLinks = [...document.querySelectorAll('.nav__links a')].map((a) => ({ href: a.getAttribute('href'), x: Math.round(a.getBoundingClientRect().left), text: a.textContent.trim() }));
    const ld = [...document.querySelectorAll('script[type="application/ld+json"]')].map((s) => { try { return JSON.parse(s.textContent); } catch { return 'unparsable'; } });
    return {
      url: location.href, title: document.title, lang: html.lang, dir: html.dir || html.getAttribute('dir'),
      bodyDirection: getComputedStyle(document.body).direction,
      h1: [...document.querySelectorAll('h1')].map((h) => h.textContent.replace(/\s+/g, ' ').trim()).slice(0, 3),
      robots: document.querySelector('meta[name="robots"]')?.content || null,
      canonical: document.querySelector('link[rel="canonical"]')?.href || null,
      hreflang: [...document.querySelectorAll('link[rel="alternate"][hreflang]')].map((l) => `${l.hreflang}:${l.getAttribute('href')}`),
      overflowX: html.scrollWidth - innerWidth,
      navLinks,
      cards: document.querySelectorAll('.pcard').length,
      cardsVisible: [...document.querySelectorAll('.pcard')].filter((c) => !c.classList.contains('is-hidden') && c.getClientRects().length).length,
      activeChip: document.querySelector('.cat-chip.is-active')?.dataset.family || null,
      text: main.textContent.replace(/\s+/g, ' ').trim(),
      ld,
      links: [...document.querySelectorAll('main a[href]')].map((a) => a.getAttribute('href')).slice(0, 60),
    };
  }).catch((e) => ({ error: String(e.message).slice(0, 200) }));
  await scrollThrough(page);
  const imgs = await page.evaluate(() => [...document.images].map((i) => ({ src: (i.currentSrc || i.src || '').slice(0, 200), complete: i.complete, w: i.naturalWidth, lazy: i.loading === 'lazy', inView: i.getBoundingClientRect().top < innerHeight * 4 }))).catch(() => []);
  const broken = imgs.filter((i) => i.complete && i.w === 0 && i.src && !i.src.startsWith('data:'));
  const notLoaded = imgs.filter((i) => !i.complete);
  const bottom = await shot(page, `web_page_${pg.name}_scrolled`);

  const out = { name: pg.name, path: pg.path, loc: pg.loc, status, err, ms_load: msLoad, final_url: info.url, title: info.title, lang: info.lang, dir: info.dir, bodyDirection: info.bodyDirection, h1: info.h1, robots: info.robots, canonical: info.canonical, hreflang: info.hreflang, overflowX: info.overflowX, images: { total: imgs.length, broken: broken.length, brokenList: broken.slice(0, 8), notComplete: notLoaded.length }, screenshots: [top, bottom] };
  const text = info.text || '';
  // RTL
  if (pg.loc === 'ar') {
    const letters = (text.match(/\p{L}/gu) || []).length;
    const arabic = (text.match(/[\u0600-\u06FF]/g) || []).length;
    out.rtl = { dir_ok: info.dir === 'rtl' && info.lang === 'ar' && info.bodyDirection === 'rtl', arabic_share_of_letters: letters ? +(arabic / letters).toFixed(3) : 0,
      nav_first_right_of_last: info.navLinks?.length > 1 ? info.navLinks[0].x > info.navLinks[info.navLinks.length - 1].x : null,
      english_runs_sample: [...new Set((text.match(/(?:\b[A-Za-z][a-z]+\b[ ,]+){4,}[A-Za-z]+\b/g) || []))].slice(0, 8) };
  }
  // CMS: the page's section texts (headings and bodies) found on the page
  if (pg.slug) {
    const doc = await cmsPage(pg.slug, pg.loc);
    const blocks = (doc?.data?.blocks || []).filter((b) => !b.hidden);
    const checks = [];
    for (const b of blocks) {
      for (const f of ['heading', 'body']) {
        const v = b[f];
        if (typeof v !== 'string' || v.trim().length < 6) continue;
        const want = norm(v).slice(0, 60);
        checks.push({ section: b.section_id, field: f, cms: v.slice(0, 90), found: norm(text).includes(want) });
      }
    }
    out.cms = { page_version: doc?.version ?? null, published_at: doc?.published_at ?? null, blocks: blocks.length, checked: checks.length, found: checks.filter((c) => c.found).length, missing: checks.filter((c) => !c.found).slice(0, 12), seo_title: doc?.data?.seo?.title || doc?.data?.title || null };
    if (pg.family) out.family_filter = { family: pg.family, cms_count: famCount[pg.family], cards_visible: info.cardsVisible, active_chip: info.activeChip, ok: info.cardsVisible === famCount[pg.family] && info.activeChip === pg.family };
    if (pg.slug === 'products' && !pg.family) out.catalogue = { cards: info.cards, cms_products: manifest.products.length, ok: info.cards === manifest.products.length };
  }
  if (pg.product) {
    const d = await cmsProduct(pg.product, pg.loc);
    const pd = d?.product?.data || {};
    const want = { name: pd.name, ref: pd.ref, qty: pd.qty, code: pd.code };
    out.cms_product = { want, found: Object.fromEntries(Object.entries(want).map(([k, v]) => [k, v ? norm(text).includes(norm(v)) : null])) };
    const prod = (info.ld || []).flat().find((x) => x && (x['@type'] === 'Product' || (Array.isArray(x['@graph']) && x['@graph'].some((g) => g['@type'] === 'Product'))));
    out.jsonld_product = prod ? { has_offers: JSON.stringify(prod).includes('"offers"'), has_price: /"price"\s*:/.test(JSON.stringify(prod)) } : null;
  }
  out.price_in_page = (text.match(PRICE_RE) || [null])[0];
  if (pg.notFound) out.not_found = { status_404: status === 404, robots_noindex: /noindex/i.test(info.robots || ''), links: info.links };
  out.console_errors = rec.console.filter((c) => c.type === 'error');
  out.console_warnings = rec.console.filter((c) => c.type === 'warning').slice(0, 10);
  out.page_errors = rec.pageErrors;
  out.failed_requests = rec.failed.filter((f) => !(pg.notFound && f.kind === 'http' && f.status === 404 && f.resourceType === 'document'));
  out.public_api_calls = rec.api.map((a) => `${a.method} ${a.path} ${a.status}`);
  results.push(out);
  console.log(`${pg.name.padEnd(28)} ${status} ${msLoad}ms img ${imgs.length}/${broken.length} broken, console err ${out.console_errors.length}, failed ${out.failed_requests.length}${out.cms ? `, cms ${out.cms.found}/${out.cms.checked}` : ''}${out.rtl ? `, rtl ${out.rtl.dir_ok} ar ${out.rtl.arabic_share_of_letters}` : ''}${out.family_filter ? `, filter ${JSON.stringify(out.family_filter)}` : ''}`);
  await page.close();
}

// phone width: no sideways scroll, EN and AR
const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, locale: 'en-US' });
const mobile = [];
for (const p of ['/', '/products', '/contact', '/ar', '/ar/products', '/ar/contact']) {
  const page = await phone.newPage();
  const rec = record(page);
  let status = null;
  try { status = (await page.goto(SITE + p, { waitUntil: 'load', timeout: 120_000 }))?.status(); } catch { /* recorded below */ }
  await sleep(3500);
  const ov = await page.evaluate(() => ({ scrollWidth: document.documentElement.scrollWidth, innerWidth, wide: [...document.querySelectorAll('body *')].filter((e) => { const r = e.getBoundingClientRect(); return r.right > innerWidth + 2 && getComputedStyle(e).position !== 'fixed' && r.width > 0; }).slice(0, 5).map((e) => `${e.tagName.toLowerCase()}.${String(e.className).slice(0, 40)} right=${Math.round(e.getBoundingClientRect().right)}`) })).catch(() => null);
  const s = await shot(page, `web_phone_${p.replace(/\//g, '_') || 'home'}`);
  mobile.push({ path: p, status, ...ov, overflowX: ov ? ov.scrollWidth - ov.innerWidth : null, console_errors: rec.console.filter((c) => c.type === 'error'), screenshot: s });
  console.log(`phone ${p} overflowX ${ov ? ov.scrollWidth - ov.innerWidth : '?'}`);
  await page.close();
}
await phone.close();

// old-site redirects (next.config.ts + the CMS's legacy paths), sitemap, robots
const req = context.request;
const REDIRECTS = [['/products.php', '/products'], ['/8325.php', '/products/ac-8325'], ['/foil.php', '/products?family=foil'], ['/sr-alu-con.php', '/products?family=containers'], ['/pot.php', '/products?family=pots'], ['/index.html', '/'], ['/about.html', '/about'], ['/index.php', '/']];
const cmsRedirects = await (await fetch(`${API}/v1/content/redirects`)).json().catch(() => []);
const covered = new Set(REDIRECTS.map((r) => r[0]));
const configSources = new Set();
const redirects = [];
for (const [from, to] of REDIRECTS) {
  const r = await req.get(SITE + from, { maxRedirects: 0 });
  redirects.push({ from, expected: to, status: r.status(), location: r.headers().location || null, ok: [301, 308].includes(r.status()) && (r.headers().location || '') === to });
}
// a sample of the CMS's legacy paths (each product's legacy_paths): they must land on the product
const sampleCms = (Array.isArray(cmsRedirects) ? cmsRedirects : []).filter((r) => !covered.has(r.source)).slice(0, 6);
for (const r0 of sampleCms) {
  const r = await req.get(SITE + r0.source, { maxRedirects: 0 });
  redirects.push({ from: r0.source, expected: r0.destination, status: r.status(), location: r.headers().location || null, ok: [301, 302, 307, 308].includes(r.status()) && (r.headers().location || '').endsWith(r0.destination), source: 'cms' });
  configSources.add(r0.source);
}
// follow one in the browser
const fpage = await context.newPage();
await fpage.goto(SITE + '/8325.php', { waitUntil: 'load', timeout: 120_000 }).catch(() => {});
const followed = fpage.url();
await fpage.close();

const sm = await req.get(SITE + '/sitemap.xml');
const smText = await sm.text();
const smUrls = [...smText.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]);
const cmsSitemap = await (await fetch(`${API}/v1/content/sitemap`)).json().catch(() => []);
const robots = await req.get(SITE + '/robots.txt');
const robotsText = await robots.text();

await browser.close();

// the CMS reads the site's server made while these pages loaded (the dev server's own log; the browser never calls
// /v1/content/* itself: arifaContent.ts is server-only)
let devLog = { lines: 0 };
if (fs.existsSync(DEV_LOG)) {
  const buf = fs.readFileSync(DEV_LOG).subarray(logStart).toString('utf8');
  const lines = buf.split(/\r?\n/);
  const content = lines.filter((l) => l.includes('/v1/content/'));
  const byPath = {};
  for (const l of content) {
    const m = /GET (\S+\/v1\/content\/[^?\s]+)\S* (\d{3})/.exec(l);
    if (!m) continue;
    const k = m[1].replace(/^https?:\/\/[^/]+/, '').replace(/\/products\/[a-z0-9-]+$/, '/products/{id}').replace(/\/pages\/[a-z-]+$/, '/pages/{slug}');
    byPath[k] = byPath[k] || { n: 0, statuses: {}, cache_hits: 0 };
    byPath[k].n++;
    byPath[k].statuses[m[2]] = (byPath[k].statuses[m[2]] || 0) + 1;
    if (l.includes('cache hit')) byPath[k].cache_hits++;
  }
  devLog = { lines: lines.length, content_reads: content.length, by_path: byPath, warnings: lines.filter((l) => /unavailable|warn|error|⨯/i.test(l)).slice(0, 20), page_requests: lines.filter((l) => /^ ?(GET|HEAD) \/(?!_next)/.test(l.trim())).slice(0, 80) };
}

const summary = {
  when: startedAt, site: SITE, pages: results, mobile, redirects, redirect_followed_8325: followed,
  cms_redirects_total: Array.isArray(cmsRedirects) ? cmsRedirects.length : null,
  sitemap: { status: sm.status(), content_type: sm.headers()['content-type'], urls: smUrls.length, sample: smUrls.slice(0, 6), ar_urls: smUrls.filter((u) => u.includes('/ar')).length, product_urls: smUrls.filter((u) => /\/products\/[a-z0-9-]+$/.test(u)).length, hosts: [...new Set(smUrls.map((u) => new URL(u).host))], cms_entries: Array.isArray(cmsSitemap) ? cmsSitemap.length : null, has_alternates: /xhtml:link|hreflang/.test(smText) },
  robots: { status: robots.status(), text: robotsText.slice(0, 400) },
  dev_log: devLog,
};
console.log('written', writeJson('pages.json', summary));
console.log('redirects', redirects.map((r) => `${r.from} -> ${r.status} ${r.location} ${r.ok ? 'ok' : 'NOT OK'}`).join('\n'));
console.log('sitemap', JSON.stringify(summary.sitemap));
console.log('robots', JSON.stringify(summary.robots));
