// Step 14 (17 Dec, #336): the AI trace proofs. For each scenario of a run, every conversation on its deals as
// Phoenix shows it (the Sessions view: each turn's buyer message, the AI's answer, tokens and time), saved as
// <run>/screens/<scenario>_<nn>_phoenix.png; live_proofs.mjs then numbers them into debug_log_<scenario>_<seq>.png.
//
//   PW_DIR=<folder with node_modules/playwright-core> CHROME=<chrome.exe> node live-test/scripts/live_traces.mjs <run>
//
// Reads only: the run's JSON files, the agents database (which conversation belongs to which deal) and Phoenix.
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(path.join(process.env.PW_DIR, 'package.json'));
const { chromium } = require('playwright-core');
const here = path.dirname(fileURLToPath(import.meta.url));
const run = process.argv[2];
const RUN = path.resolve(here, '../results/live_10_scenarios', run);
const SCREENS = path.join(RUN, 'screens');
const PHX = process.env.PHOENIX_URL || 'http://localhost:6006';
const PROJECT = process.env.PHOENIX_PROJECT || 'UHJvamVjdDoy'; // the "pack" project
fs.mkdirSync(SCREENS, { recursive: true });

const psql = (db, sql) =>
  execFileSync('docker', ['exec', 'kxlocal-postgres-1', 'psql', '-U', 'postgres', '-d', db, '-tAc', sql], { encoding: 'utf8' }).trim();
const uuid = /^[0-9a-f-]{36}$/;

async function phoenixSession(conversationId) {
  const query = `query { node(id: "${PROJECT}") { ... on Project { sessions(first: 1, sessionId: "${conversationId}") { edges { node { id numTraces } } } } } }`;
  const r = await fetch(`${PHX}/graphql`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ query }) });
  const j = await r.json();
  return j?.data?.node?.sessions?.edges?.[0]?.node ?? null;
}

const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true });
const tab = await browser.newPage({ viewport: { width: 1600, height: 1100 } });

for (const f of fs.readdirSync(RUN).filter((x) => /^s\d\d[a-z]?_.*\.json$/.test(x)).sort()) {
  const sc = JSON.parse(fs.readFileSync(path.join(RUN, f), 'utf8'));
  for (const old of fs.readdirSync(SCREENS).filter((x) => x.startsWith(sc.key + '_') && x.endsWith('_phoenix.png'))) {
    fs.unlinkSync(path.join(SCREENS, old)); // a rerun replaces the scenario's earlier trace pages
  }
  let n = 0;
  for (const number of sc.deals) {
    const deal = psql('pack_crm', `select id from crm.deals where number = '${number.replace(/[^A-Z0-9-]/g, '')}'`);
    if (!uuid.test(deal)) continue;
    const convs = psql('pack_agents', `select id from agents.conversations where deal_ref = '${deal}' order by started_at`)
      .split(/\r?\n/).filter((x) => uuid.test(x));
    for (const conv of convs) {
      const s = await phoenixSession(conv);
      if (!s) continue;
      await tab.goto(`${PHX}/projects/${PROJECT}/sessions/${encodeURIComponent(s.id)}`, { waitUntil: 'networkidle', timeout: 60000 });
      await tab.waitForTimeout(2500);
      // the session is a scrolling panel: one picture per screenful, top to bottom
      const pages = await tab.evaluate(() => {
        let best = null;
        for (const el of document.querySelectorAll('*')) {
          if (el.scrollHeight > el.clientHeight + 20 && (!best || el.scrollHeight > best.scrollHeight)) best = el;
        }
        if (!best) return 1;
        best.setAttribute('data-kx-scroll', '1');
        return Math.ceil(best.scrollHeight / (best.clientHeight * 0.92));
      });
      for (let p = 0; p < Math.min(pages, 12); p++) {
        await tab.evaluate((i) => {
          const el = document.querySelector('[data-kx-scroll]');
          if (el) el.scrollTop = Math.round(i * el.clientHeight * 0.92);
        }, p);
        await tab.waitForTimeout(700);
        const file = `${sc.key}_${String(++n).padStart(2, '0')}_phoenix.png`;
        await tab.screenshot({ path: path.join(SCREENS, file) });
        console.log(`  ${file} (${number}, session ${conv}, ${s.numTraces} traces)`);
      }
    }
  }
}
await browser.close();
console.log('trace screens in', SCREENS);
