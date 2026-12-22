// Step 14 (17 Dec, #336): the image proofs of the live scenarios, named debug_log_<scenario>_<seq>.png.
//
//   PW_DIR=<folder with node_modules/playwright-core> CHROME=<chrome.exe> node live-test/scripts/live_proofs.mjs <run>
//
// For each scenario of live-test/results/live_10_scenarios/<run>/ (written by live_scenarios.py):
//   _01  the checks (PASS / FAIL with the detail) and the steps, as the runner recorded them
//   _02  the conversation: the buyer's words and the AI's answers (with the time each took)
//   _03… the platform's own debug story of each deal (`kx debug deal <number> --texts`), one page per ~55 lines
//   then any extra screens in <run>/screens/<scenario>_*.png (Phoenix AI traces, CRM pages), renumbered after them
// Nothing is invented: every line comes from the run's files. Images go to <run>/proofs/.
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(path.join(process.env.PW_DIR, 'package.json'));
const { chromium } = require('playwright-core');
const here = path.dirname(fileURLToPath(import.meta.url));
const run = process.argv[2];
const RUN = path.resolve(here, '../results/live_10_scenarios', run);
const PROOFS = path.join(RUN, 'proofs');
fs.mkdirSync(PROOFS, { recursive: true });

const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const CSS = `body{margin:0;background:#0f1115;color:#d7dae0;font:13px/1.45 Consolas,"Cascadia Mono",monospace}
.wrap{padding:22px 26px;width:1360px} h1{font:600 18px Segoe UI,sans-serif;color:#fff;margin:0 0 4px}
.sub{color:#8b93a1;margin-bottom:14px;font-family:Segoe UI,sans-serif} .pass{color:#3fb950} .fail{color:#f85149}
.row{padding:3px 0;border-bottom:1px solid #1e232b;white-space:pre-wrap;word-break:break-word}
.tag{display:inline-block;min-width:58px;font-weight:700} .detail{color:#8b93a1;margin-left:64px}
.buyer{color:#79c0ff} .ai{color:#e3b341} .meta{color:#6e7681} .box{background:#161b22;border:1px solid #30363d;border-radius:6px;padding:10px 14px;margin:8px 0}
.verdict{font:700 15px Segoe UI,sans-serif;padding:6px 10px;border-radius:4px;display:inline-block;margin-bottom:10px}`;
const page = (title, sub, body) => `<!doctype html><html><head><meta charset="utf-8"><style>${CSS}</style></head>
<body><div class="wrap"><h1>${esc(title)}</h1><div class="sub">${esc(sub)}</div>${body}</div></body></html>`;

const exe = process.env.CHROME;
const browser = await chromium.launch({ executablePath: exe, headless: true });
const tab = await browser.newPage({ viewport: { width: 1412, height: 900 }, deviceScaleFactor: 1 });
async function shoot(html, file) {
  await tab.setContent(html, { waitUntil: 'load' });
  await tab.screenshot({ path: path.join(PROOFS, file), fullPage: true });
  console.log('  ' + file);
}

const files = fs.readdirSync(RUN).filter((f) => /^s\d\d[a-z]?_.*\.json$/.test(f)).sort();
for (const f of files) {
  const sc = JSON.parse(fs.readFileSync(path.join(RUN, f), 'utf8'));
  const key = sc.key;
  const n = { i: 0 };
  const next = () => `debug_log_${key}_${String(++n.i).padStart(2, '0')}.png`;
  const head = `Run ${run} · started ${sc.started} UTC · finished ${sc.finished} UTC · deals ${sc.deals.join(', ') || '-'} · channels ${sc.channels.join(', ')}`;
  const ok = sc.checks.filter((c) => c.ok).length;
  const verdict = `<div class="verdict" style="background:${sc.passed ? '#12361f' : '#3d1214'}">${sc.passed ? 'PASSED' : 'FAILED'} · ${ok}/${sc.checks.length} checks</div>`;
  const checks = sc.checks.map((c) => `<div class="row"><span class="tag ${c.ok ? 'pass' : 'fail'}">${c.ok ? 'PASS' : 'FAIL'}</span>${esc(c.label)}${c.detail ? `<div class="detail">${esc(c.detail)}</div>` : ''}</div>`).join('');
  const steps = sc.steps.map((s) => `<div class="row meta">${esc(s)}</div>`).join('');
  const notes = (sc.notes || []).filter((x) => !x.startsWith('Traceback')).map((x) => `<div class="box">${esc(x)}</div>`).join('');
  await shoot(page(`${key} — ${sc.title}`, head, `${verdict}<div class="box">${checks}</div>${notes}<h1 style="margin-top:16px">Steps</h1><div class="box">${steps}</div>`), next());

  const turns = (sc.conversation || []).map((t) => {
    const parts = [];
    if (t.buyer) parts.push(`<div class="row"><span class="tag buyer">BUYER</span><span class="buyer">${esc(t.buyer)}</span> <span class="meta">[${esc(t.channel)}${t.webhook_status ? ' webhook ' + t.webhook_status : ''}]</span></div>`);
    if (t.ai) parts.push(`<div class="row"><span class="tag ai">AI</span><span class="ai">${esc(t.ai)}</span>${t.ms ? ` <span class="meta">[${t.ms} ms]</span>` : ''}${t.english ? `<div class="detail">English (#323): ${esc(t.english)}</div>` : ''}</div>`);
    return parts.join('');
  }).join('');
  await shoot(page(`${key} — the conversation`, head, `<div class="box">${turns || '<span class="meta">(no chat in this scenario)</span>'}</div>`), next());

  // only this run's deals (a rerun of the scenario leaves the earlier deal's story beside it)
  const mine = (x) => x.startsWith(key + '__') && x.endsWith('__debug.txt') && sc.deals.some((d) => x === `${key}__${d}__debug.txt`);
  for (const dbg of fs.readdirSync(RUN).filter(mine).sort()) {
    const number = dbg.split('__')[1];
    const lines = fs.readFileSync(path.join(RUN, dbg), 'utf8').split(/\r?\n/);
    for (let i = 0; i < lines.length; i += 55) {
      const chunk = lines.slice(i, i + 55).map((l) => `<div class="row">${esc(l) || '&nbsp;'}</div>`).join('');
      await shoot(page(`${key} — debug story of ${number} (part ${i / 55 + 1})`, `source: docker exec kxlocal-api-1 kx debug deal ${number} --texts (the platform's own log story; times in Asia/Dubai)`, `<div class="box">${chunk}</div>`), next());
    }
  }

  const screens = path.join(RUN, 'screens');
  if (fs.existsSync(screens)) {
    for (const s of fs.readdirSync(screens).filter((x) => x.startsWith(key + '_') && x.endsWith('.png')).sort()) {
      fs.copyFileSync(path.join(screens, s), path.join(PROOFS, next()));
    }
  }
}
await browser.close();
console.log('proofs in', PROOFS);
