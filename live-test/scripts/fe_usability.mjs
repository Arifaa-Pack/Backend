// Usability walk-through of the frontends (19 Dec, Hamthan's frontend document): the CRM and the CMS on the
// frontend team's current branches (Nishath: vercel_version1; the website: rizwan), `next dev` against the
// local stack kxlocal (API :38000), signed in like a person (password, then the emailed code read from the
// staff member's own Stalwart mailbox). Per page: a screenshot, the browser console errors and every /v1 call
// that failed (status and path). Nothing is clicked that changes data.
//
//   PW_DIR=<folder with node_modules/playwright-core> CHROME=<chrome.exe> node live-test/scripts/fe_usability.mjs
// Output: live-test/results/fe_usability/report.json + shots/*.png (the frontend document's images);
// OUT_NAME=fe_usability_fixed writes elsewhere (19 Dec: the screens after the Hamthan_Fix changes).
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(path.join(process.env.PW_DIR, 'package.json'));
const { chromium } = require('playwright-core');
const here = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(here, '../results', process.env.OUT_NAME || 'fe_usability');
const SHOTS = path.join(OUT, 'shots');
fs.mkdirSync(SHOTS, { recursive: true });
const STAFF = JSON.parse(fs.readFileSync(path.resolve(here, '../.local/kx_staff.json'), 'utf8'));
const MAIL = process.env.LIVE_MAIL || 'http://localhost:8090';
const CRM = process.env.CRM || 'http://localhost:3100';
const CMS = process.env.CMS || 'http://localhost:3300';
const SITE = process.env.SITE || 'http://localhost:3000';
const report = { started: new Date().toISOString(), pages: [] };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function latestCode(role, since) {
  // The newest 6-digit code in the staff member's own mailbox, received after `since`.
  const { email, mailbox_password: pw } = STAFF[role];
  const auth = 'Basic ' + Buffer.from(`${email}:${pw}`).toString('base64');
  for (let i = 0; i < 60; i++) {
    try {
      const s = await (await fetch(`${MAIL}/.well-known/jmap`, { headers: { authorization: auth } })).json();
      const acct = s.primaryAccounts['urn:ietf:params:jmap:mail'];
      const body = { using: ['urn:ietf:params:jmap:core', 'urn:ietf:params:jmap:mail'], methodCalls: [
        ['Email/query', { accountId: acct, sort: [{ property: 'receivedAt', isAscending: false }], limit: 5 }, 'q'],
        ['Email/get', { accountId: acct, '#ids': { resultOf: 'q', name: 'Email/query', path: '/ids' },
          properties: ['receivedAt', 'subject', 'preview'] }, 'g']] };
      const r = await (await fetch(`${MAIL}/jmap`, { method: 'POST', headers: { authorization: auth,
        'content-type': 'application/json' }, body: JSON.stringify(body) })).json();
      for (const e of r.methodResponses[1][1].list) {
        if (Date.parse(e.receivedAt) >= since - 2000) {
          const m = `${e.subject} ${e.preview}`.match(/\b(\d{6})\b/);
          if (m) return m[1];
        }
      }
    } catch { /* the mail server is busy: ask again */ }
    await sleep(1500);
  }
  throw new Error(`no sign-in code for ${role}`);
}

function watch(page, rec) {
  page.on('console', (m) => { if (m.type() === 'error') rec.console.push(m.text().slice(0, 300)); });
  page.on('pageerror', (e) => rec.console.push(`pageerror: ${String(e).slice(0, 300)}`));
  page.on('response', (r) => {
    const u = new URL(r.url());
    if (u.pathname.startsWith('/v1/') && r.status() >= 400) rec.failed.push(`${r.status()} ${r.request().method()} ${u.pathname}${u.search}`);
  });
}

async function signIn(page, base, role) {
  await page.goto(`${base}/login`, { waitUntil: 'domcontentloaded' });
  // `next dev` hydrates late: a click before that is a plain form post that only reloads the page
  await page.waitForLoadState('networkidle', { timeout: 60000 }).catch(() => {});
  await sleep(3000);
  await page.getByLabel('Email').first().fill(STAFF[role].email);
  await page.getByLabel('Password', { exact: true }).fill(STAFF[role].password);
  await page.getByRole('button', { name: 'Login' }).click();
  const since = Date.now();
  try {
    await page.getByRole('button', { name: /Send code to my email/ }).click({ timeout: 45000 });
  } catch (e) {
    const app = base === CMS ? 'cms' : 'crm';
    await page.screenshot({ path: path.join(SHOTS, `${app}_${role}_login_failed.png`) });
    throw new Error(`no code choice; the page says: ${(await page.locator('main, body').first().innerText()).slice(0, 300)}`);
  }
  const code = await latestCode(role, since);
  await page.getByLabel('6-digit code').fill(code);
  await page.getByRole('button', { name: 'Login' }).click();
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 30000 });
}

async function visit(ctx, app, role, name, url, opts = {}) {
  const page = await ctx.newPage();
  const rec = { app, role, name, url, console: [], failed: [], shot: `${app}_${role}_${name}.png`, notes: [] };
  watch(page, rec);
  const t0 = Date.now();
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForLoadState('networkidle', { timeout: 20000 }).catch(() => rec.notes.push('network still busy after 20 s'));
    await sleep(opts.wait ?? 1500);
    if (opts.act) await opts.act(page, rec);
    rec.load_ms = Date.now() - t0;
    rec.title = await page.title();
    rec.h1 = (await page.locator('h1').allInnerTexts()).slice(0, 3);
    rec.text_sample = (await page.locator('main').first().innerText().catch(() => '')).slice(0, 600);
    await page.screenshot({ path: path.join(SHOTS, rec.shot), fullPage: opts.full ?? false });
  } catch (e) {
    rec.notes.push(`error: ${String(e).slice(0, 300)}`);
    await page.screenshot({ path: path.join(SHOTS, rec.shot) }).catch(() => {});
  }
  report.pages.push(rec);
  console.log(`${app}/${role}/${name}: ${rec.failed.length} failed calls, ${rec.console.length} console errors ${rec.notes.join('; ')}`);
  await page.close();
  return rec;
}

// The deals of the final test: DEALS="D-2026-00078=<uuid>,..." (the script that starts this reads them from the
// CRM database; the browser's sign-in token lives in the page, so the API is not called from here)
const DEALS = Object.fromEntries((process.env.DEALS || '').split(',').filter(Boolean).map((x) => x.split('=')));
const PARTS = (process.env.PARTS || 'crm,cms,web').split(',');
async function dealId(ctx, base, number) { return DEALS[number] || null; }

const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true });
try {
  // ---------------------------------------------------------------- CRM, the manager (sees almost every screen)
  for (const role of PARTS.includes('crm') ? (process.env.CRM_ROLES || 'manager,sales').split(',') : []) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const login = await ctx.newPage();
    const lrec = { app: 'crm', role, name: 'login', url: `${CRM}/login`, console: [], failed: [], shot: `crm_${role}_login.png`, notes: [] };
    watch(login, lrec);
    try { await signIn(login, CRM, role); } catch (e) { lrec.notes.push(`sign-in failed: ${String(e).slice(0, 300)}`); }
    report.pages.push(lrec);
    await login.close();
    const pages = role === 'manager'
      ? ['', 'pipeline', 'inbox', 'requests', 'orders', 'contacts', 'products', 'stock', 'dashboards', 'settings', 'account']
      : ['', 'pipeline', 'inbox', 'requests', 'orders', 'contacts', 'products'];
    for (const p of pages) await visit(ctx, 'crm', role, p || 'home', `${CRM}/${p}`);
    for (const number of Object.keys(DEALS)) {
      const id = await dealId(ctx, CRM, number);
      if (id) await visit(ctx, 'crm', role, `deal_${number}`, `${CRM}/deals/${id}`, { full: true, wait: 3000 });
      else report.pages.push({ app: 'crm', role, name: `deal_${number}`, notes: ['deal not found in the list for this role'], console: [], failed: [] });
    }
    if (role === 'manager') {
      const r = await ctx.request.get(`${CRM}/v1/change-requests`);
      const j = r.ok() ? await r.json() : {};
      const first = (j.items || j || [])[0];
      if (first && first.id) await visit(ctx, 'crm', role, 'request_detail', `${CRM}/requests/${first.id}`, { full: true });
      for (const tab of ['Users', 'Prices', 'Channels', 'Message texts', 'Company', 'Kill switch', 'Deleted items']) {
        await visit(ctx, 'crm', role, `settings_${tab.replace(/ /g, '_').toLowerCase()}`, `${CRM}/settings`, {
          act: async (page, rec) => {
            const tabEl = page.getByText(tab, { exact: true }).first();
            if (await tabEl.count()) { await tabEl.click(); await sleep(1800); } else rec.notes.push(`no "${tab}" tab`);
          } });
      }
      await visit(ctx, 'crm', role, 'pipeline_mobile', `${CRM}/pipeline`, {
        act: async (page) => { await page.setViewportSize({ width: 390, height: 844 }); await sleep(1200); } });
    }
    await ctx.close();
  }
  // ---------------------------------------------------------------- CMS, the MD (holds every role, D70)
  if (PARTS.includes('cms')) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const login = await ctx.newPage();
    const lrec = { app: 'cms', role: 'md', name: 'login', url: `${CMS}/login`, console: [], failed: [], shot: 'cms_md_login.png', notes: [] };
    watch(login, lrec);
    try { await signIn(login, CMS, 'md'); } catch (e) { lrec.notes.push(`sign-in failed: ${String(e).slice(0, 300)}`); }
    report.pages.push(lrec);
    await login.close();
    await visit(ctx, 'cms', 'md', 'home', `${CMS}/`);
    // 19 Dec (#355): one search over all content, typed like a person
    await visit(ctx, 'cms', 'md', 'search', `${CMS}/`, { act: async (page) => {
      await page.getByPlaceholder('Search all content').fill('8325');
      await sleep(2500);
    } });
    for (const c of ['products', 'pages', 'categories']) await visit(ctx, 'cms', 'md', `content_${c}`, `${CMS}/content/${c}`);
    // the list's rows open by a click handler, not a link (improvment_frontend 3.8), so the editor is opened directly
    await visit(ctx, 'cms', 'md', 'product_edit', `${CMS}/content/products/ac-8325`, { full: true, wait: 2500 });
    // 19 Dec (#355): the website order panel (opened, not saved)
    await visit(ctx, 'cms', 'md', 'products_order', `${CMS}/content/products`, { act: async (page, rec) => {
      const b = page.getByRole('button', { name: 'Change order' });
      if (await b.count()) { await b.click(); await sleep(1200); } else rec.notes.push('no Change order button');
    } });
    // 19 Dec (#354): a rich-text field with its toolbar and preview (nothing saved)
    await visit(ctx, 'cms', 'md', 'rich_text', `${CMS}/content/products/ac-8325`, { act: async (page, rec) => {
      // the editor opens on its section cards: the description is under Details
      const details = page.getByText('Details', { exact: true }).first();
      if (await details.count()) { await details.click(); await sleep(1500); } else rec.notes.push('no Details card');
      const b = page.getByRole('button', { name: 'Bold' }).first();
      if (await b.count()) await b.scrollIntoViewIfNeeded(); else rec.notes.push('no rich-text toolbar');
      await sleep(800);
    } });
    await visit(ctx, 'cms', 'md', 'media', `${CMS}/media`);
    await visit(ctx, 'cms', 'md', 'deleted', `${CMS}/deleted`);
    await ctx.close();
  }
  // ---------------------------------------------------------------- the website (Rizwan), a visitor
  if (PARTS.includes('web')) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    await visit(ctx, 'web', 'visitor', 'home', `${SITE}/`, { wait: 3000 });
    // 19 Dec (#353): a product page, its packing from specs.pieces_per_carton
    await visit(ctx, 'web', 'visitor', 'product', `${SITE}/products/ac-8325`, { wait: 3000 });
    await visit(ctx, 'web', 'visitor', 'home_mobile', `${SITE}/`, {
      act: async (page) => { await page.setViewportSize({ width: 390, height: 844 }); await sleep(1500); } });
    await ctx.close();
  }
} finally {
  report.finished = new Date().toISOString();
  const name = process.env.REPORT || 'report.json';
  fs.writeFileSync(path.join(OUT, name), JSON.stringify(report, null, 1));
  await browser.close();
}
