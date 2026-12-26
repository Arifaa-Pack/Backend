// Every Markdown document worth reading -> Word, in docs/word-documents/ (not in git: a reading copy).
//
//   make word-docs
//   (= NODE_PATH=<tools>/node_modules node scripts/word_docs/build.js [only-this.md ...])
//
// The tools live outside the repo (no project dependency): install them once, e.g.
//   npm install --prefix "$TEMP/kxword" docx@9.5.0 mermaid@11.4.1 playwright-core@1.52.0
// and point KX_WORD_TOOLS at that folder. Mermaid diagrams are drawn with the Chromium that Playwright
// installs (%LOCALAPPDATA%/ms-playwright; or set CHROME=<chrome.exe>).
//
// The .md stays the source of truth: edit it, then run this again. Each Word file gets a cover, a clickable
// contents list (also the Word navigation pane: the headings are real Word headings), tables sized to their
// text, nested lists, quotes, links, and every ```mermaid block as a picture.

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const {
  AlignmentType, BorderStyle, Bookmark, Document, ExternalHyperlink, Footer, HeadingLevel, ImageRun,
  InternalHyperlink, LevelFormat, Packer, PageBreak, PageNumber, Paragraph, ShadingType, Tab, Table, TableCell,
  TableRow, TextRun, WidthType,
} = require("docx");

const ROOT = path.resolve(__dirname, "..", "..");
const OUT = path.join(ROOT, "docs", "word-documents");
const DIAGRAMS = path.join(OUT, ".diagrams");
const SRS = "docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md";
const PLATFORM = "docs/Arifaa Platform — Platforms, Pricing & Fallbacks";

// [source, folder, Word file name, what it is for]
const MANIFEST = [
  ["docs/README.md", "00 Start here", "Docs folder guide", "What every document is for, who reads it and when; the SRS vs the architecture guide"],
  [SRS, "01 Business - SRS and platform", "SRS - Arifaa Pack Business Flow v1", "THE SRS: what the system must do for Arifa (business rules, every flow, roles, AI agents, scenarios), with diagrams"],
  [`${PLATFORM}/Recommendation.md`, "01 Business - SRS and platform", "Platform recommendation", "The agreed platform per field (follows the server plan v2)"],
  [`${PLATFORM}/Fallback plan.md`, "01 Business - SRS and platform", "Platform fallback plan", "What happens when a vendor fails: the paid and free alternative per field"],
  [`${PLATFORM}/Options by field.md`, "01 Business - SRS and platform", "Platform options by field", "The options compared for each field"],
  [`${PLATFORM}/Platform contest.md`, "01 Business - SRS and platform", "Platform contest", "How the platforms were compared and chosen"],
  [`${PLATFORM}/Official sources.md`, "01 Business - SRS and platform", "Platform official sources", "The official price and documentation sources behind the choice"],
  ["docs/ARIFAA_AUTO_NOTES.md", "01 Business - SRS and platform", "Arifaa Auto notes (parked project)", "The one note kept for the second client project, parked"],
  ["docs/ARCHITECTURE.md", "02 Architecture and design", "Architecture (short form)", "How the system is built: layout, processes, a buyer turn, voice, the website assistant, safety, deployment"],
  ["docs/DATABASE.md", "02 Architecture and design", "Database", "The four logical databases, tiers, retention and the tables added 19-20 Nov"],
  ["docs/PLATFORM_MODES.md", "02 Architecture and design", "Platform modes (paid - free)", "The paid / free switch per field and how a vendor switch is logged"],
  ["docs/MULTI_PROJECT.md", "02 Architecture and design", "Multi-project (next client)", "How the next client reuses the platform"],
  ["docs/adr/README.md", "02 Architecture and design", "ADR index", "The architecture decision records"],
  ["docs/adr/0001-modular-monolith-with-feature-slices.md", "02 Architecture and design", "ADR 0001 - Modular monolith with feature slices", "Why each package is split into feature folders"],
  ["docs/adr/0002-split-contracts-and-publish-packages.md", "02 Architecture and design", "ADR 0002 - Split contracts and publish packages", "A later step: publishing the packages"],
  ["docs/adr/0003-cms-package.md", "02 Architecture and design", "ADR 0003 - The CMS package", "Why the CMS is Kairox's own package instead of Payload (D54)"],
  ["docs/arch/CRM_SLICES.md", "02 Architecture and design", "CRM feature folders", "Where each CRM feature lives and the import rules"],
  ["docs/arch/AUTOMATION_AGENTS_SLICES.md", "02 Architecture and design", "Automation, agents and CMS feature folders", "Where each automation, AI and CMS feature lives"],
  ["docs/arch/REPORT.md", "02 Architecture and design", "Restructure report (19 Nov)", "What the 19 Nov restructuring moved and how it was proved unchanged"],
  ["README.md", "03 Code rules and maps", "Repository README", "The repository's front page"],
  ["CLAUDE.md", "03 Code rules and maps", "CLAUDE - guide for the AI coding assistant", "The rules every code change follows (also the best one-page summary of the repo)"],
  ["CONTRACTS.md", "03 Code rules and maps", "Contracts and safety rules", "Package boundaries, shared helpers, hard safety rules"],
  ["docs/REUSE_CATALOGUE.md", "03 Code rules and maps", "Reuse catalogue", "Each capability and the module to import"],
  ["docs/FEATURE_MAP.md", "03 Code rules and maps", "Feature map (generated)", "Every contract, event, route and job and where it is implemented"],
  ["db/README.md", "03 Code rules and maps", "Database scripts README", "The v1 baseline SQL and how schema changes are made"],
  ["services/speech/README.md", "03 Code rules and maps", "Speech server README", "The free speech server (faster-whisper + Piper)"],
  ["docs/V1_CHANGE_PLAN.md", "04 Plans, decisions and progress", "V1 change plan and decisions", "The work lists and every decision (D-numbers) with its state"],
  ["docs/OPEN_QUESTIONS.md", "04 Plans, decisions and progress", "Open questions", "Every open question, the choice made meanwhile and where in the code"],
  ["docs/V1_PROGRESS.md", "04 Plans, decisions and progress", "V1 progress log", "What each work package changed and how it was tested (newest at the end)"],
  ["docs/LOCAL_DEV.md", "05 Running and deploying", "Local development", "Laptop setup, tests, the free version, the website against the local stack"],
  ["live-test/RUN_FROM_SCRATCH.md", "05 Running and deploying", "Run the local test stack from scratch", "Every command to build, load and test the authentic local stack (#315), one at a time"],
  ["docs/DEPLOYMENT.md", "05 Running and deploying", "Deployment", "Services, run order, settings, first deploy"],
  ["docs/GO_LIVE_CHECKLIST.md", "05 Running and deploying", "Go-live checklist", "Accounts, DNS, server, templates, data, live tests, go-live day"],
  ["infra/server/README.md", "05 Running and deploying", "Server README", "The dedicated-server stacks, backups and runbooks"],
  ["infra/server/runbooks/add-project.md", "05 Running and deploying", "Runbook - add a project", "Adding another client project to the server"],
  ["infra/server/runbooks/incident.md", "05 Running and deploying", "Runbook - incident", "What to do when something breaks"],
  ["infra/server/runbooks/restore.md", "05 Running and deploying", "Runbook - restore", "Restoring from the backups"],
  ["infra/server/runbooks/rotate-secrets.md", "05 Running and deploying", "Runbook - rotate secrets", "Changing passwords and keys"],
  ["infra/server/runbooks/switch-mode.md", "05 Running and deploying", "Runbook - switch paid - free", "Switching a field between the paid and the free version"],
  ["docs/handoff/README.md", "06 Hand-off - frontend, CMS, CRM, tester", "Hand-off README", "Who reads what in the hand-off pack and how to regenerate it"],
  ["docs/handoff/FRONTEND_GUIDE.md", "06 Hand-off - frontend, CMS, CRM, tester", "Frontend guide (website developer)", "Eight steps to connect the website, each with a check"],
  ["docs/handoff/WEBSITE_API.md", "06 Hand-off - frontend, CMS, CRM, tester", "Website API (AI assistant)", "Site actions, streaming, voice topics, enquiries; every endpoint"],
  ["docs/handoff/CMS_API.md", "06 Hand-off - frontend, CMS, CRM, tester", "CMS API", "The content model, publish to the website, preview, media; every endpoint"],
  ["docs/handoff/CRM_API.md", "06 Hand-off - frontend, CMS, CRM, tester", "CRM API (staff screens)", "Sign-in, conventions and every CRM endpoint"],
  ["docs/handoff/PRODUCT_FLOW_DIAGRAMS.md", "06 Hand-off - frontend, CMS, CRM, tester", "Product flow diagrams (low fidelity)", "One small diagram per feature, first visit to delivered order: sign-in, authorization, website, CRM, CMS, with the endpoints"],
  ["docs/handoff/FRONTEND_CHANGES_16DEC.md", "06 Hand-off - frontend, CMS, CRM, tester", "Frontend changes 15-17 Dec", "What the website, CRM and CMS screens must change for the 15-17 Dec decisions, per owner, with the API and a check"],
  ["docs/handoff/BUGFIX1_FRONTEND_CHANGES.md", "06 Hand-off - frontend, CMS, CRM, tester", "Frontend changes 4-5 Dec", "The screen changes of the 4 Dec bug report"],
  ["docs/handoff/ARIFA_TICKETS_STATUS.md", "06 Hand-off - frontend, CMS, CRM, tester", "Tester tickets and their state", "Every tester ticket and 5 Dec list item: the decision and its state on 17 Dec"],
  ["live-test/TEST_REPORT.md", "07 Tests and reviews", "Live test report", "The live tests and their real results (newest rounds at the end)"],
  ["docs/AI_TESTED_REPORT.md", "07 Tests and reviews", "AI tested report 17 Dec", "The SRS's ten scenarios live per AI model (Claude Sonnet, Gemini Pro): every step, each model's reply and actions, the fixes"],
  ["docs/handoff/E2E_TEST_REPORT.md", "07 Tests and reviews", "End-to-end test report 2 Dec", "The 2 Dec end-to-end test of the CRM, CMS and website against the backend"],
  ["live-test/results/review_security.md", "07 Tests and reviews", "Review - security", "The security review of the code"],
  ["live-test/results/review_infra.md", "07 Tests and reviews", "Review - infrastructure", "The infrastructure review"],
  ["live-test/results/review_maintainability.md", "07 Tests and reviews", "Review - maintainability", "The maintainability review"],
  ["live-test/results/load_section.md", "07 Tests and reviews", "Load test section", "The load test results"],
  ["resource-usage-bench/README.md", "07 Tests and reviews/Resource usage bench", "Bench README", "What the resource-usage bench measured"],
  ["resource-usage-bench/plan/PLAN.md", "07 Tests and reviews/Resource usage bench", "Bench plan", "The bench plan"],
  ["resource-usage-bench/docs/RESOURCE_USAGE.md", "07 Tests and reviews/Resource usage bench", "Resource usage", "CPU, memory and disk per service"],
  ["resource-usage-bench/docs/RANK.md", "07 Tests and reviews/Resource usage bench", "Rank", "The ranking of the options measured"],
  ["resource-usage-bench/docs/R1_RESULTS.md", "07 Tests and reviews/Resource usage bench", "R1 results", "Bench round 1"],
  ["resource-usage-bench/docs/R2_R3_RESULTS.md", "07 Tests and reviews/Resource usage bench", "R2-R3 results", "Bench rounds 2 and 3"],
  ["resource-usage-bench/docs/R4_RESULTS.md", "07 Tests and reviews/Resource usage bench", "R4 results", "Bench round 4"],
  ["resource-usage-bench/docs/R5_RESULTS.md", "07 Tests and reviews/Resource usage bench", "R5 results", "Bench round 5"],
  ["resource-usage-bench/docs/R6_R8_RESULTS.md", "07 Tests and reviews/Resource usage bench", "R6-R8 results", "Bench rounds 6 to 8"],
  ["resource-usage-bench/docs/LLM_FALLBACK_RESULTS.md", "07 Tests and reviews/Resource usage bench", "LLM fallback results", "The AI model fallback measurements"],
  ["resource-usage-bench/repos/README.md", "07 Tests and reviews/Resource usage bench", "Bench repos README", "The repositories the bench used"],
  ["resource-usage-bench/repos/SOURCES.md", "07 Tests and reviews/Resource usage bench", "Bench sources", "Where the bench repositories come from"],
  ["docs/archive/README.md", "08 Archive - history only", "Archive README", "What each superseded document was and what replaces it (not for review)"],
  ["docs/archive/DELIVERY.md", "08 Archive - history only", "Delivery note 5-16 Nov", "Superseded"],
  ["docs/archive/HANDOFF_CONTEXT.md", "08 Archive - history only", "Hand-off context 11 Nov", "Superseded"],
  ["docs/archive/CONTESTS.md", "08 Archive - history only", "Contests", "Superseded"],
  ["docs/archive/ARCH_RECON_19NOV.md", "08 Archive - history only", "Architecture recon 19 Nov", "Superseded"],
  ["docs/archive/ARCH_RESTRUCTURE_LOG.md", "08 Archive - history only", "Restructure log 19 Nov", "Superseded"],
];

const FONT = "Arial";
const MONO = "Consolas";
const ACCENT = "1F4E79";
const PAGE_W = 11906;
const PAGE_H = 16838;
const MARGIN = 1134;
const W = PAGE_W - 2 * MARGIN;
const MAX_IMG_W = 640; // px at 96 dpi = the text width
const MAX_IMG_H = 880;
const line = { style: BorderStyle.SINGLE, size: 4, color: "BFBFBF" };
const borders = { top: line, bottom: line, left: line, right: line };

// ------------------------------------------------------------------ Mermaid -> PNG (cached by content)
function findChrome() {
  if (process.env.CHROME) return process.env.CHROME;
  const base = path.join(process.env.LOCALAPPDATA || "", "ms-playwright");
  if (!fs.existsSync(base)) return undefined;
  for (const d of fs.readdirSync(base).filter((n) => /^chromium-\d+$/.test(n)).sort().reverse()) {
    const exe = path.join(base, d, "chrome-win64", "chrome.exe");
    if (fs.existsSync(exe)) return exe;
  }
  return undefined;
}

async function renderDiagrams(codes) {
  fs.mkdirSync(DIAGRAMS, { recursive: true });
  const want = [...new Set(codes)].filter((c) => !fs.existsSync(diagramFile(c)));
  if (!want.length) return {};
  const { chromium } = require("playwright-core");
  let browser;
  let page;
  const open = async () => {
    if (browser) await browser.close().catch(() => {});
    browser = await chromium.launch({ executablePath: findChrome(), headless: true });
    page = await browser.newPage({ deviceScaleFactor: 2, viewport: { width: 1600, height: 1200 } });
    await page.setContent('<html><body style="margin:0;background:#fff"><div id="c" style="display:inline-block;padding:12px"></div></body></html>');
    await page.addScriptTag({ path: require.resolve("mermaid/dist/mermaid.min.js") });
    await page.evaluate(() => window.mermaid.initialize({
      startOnLoad: false, theme: "default", securityLevel: "loose", fontFamily: "Arial",
      themeVariables: { fontSize: "17px" },
      flowchart: { useMaxWidth: false, htmlLabels: true, nodeSpacing: 40, rankSpacing: 45 },
      sequence: { useMaxWidth: false, messageFontSize: 17, actorFontSize: 17, noteFontSize: 16 },
      state: { useMaxWidth: false },
    }));
  };
  await open();
  const failed = {};
  for (const [i, code] of want.entries()) {
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        await drawOne(page, code, i, failed);
        break;
      } catch (e) {
        if (attempt === 2) failed[code] = String(e.message || e);
        else await open();
      }
    }
  }
  await browser.close();
  return failed;
}

async function drawOne(page, code, i, failed) {
  {
    const err = await page.evaluate(async ({ code, i }) => {
      try {
        const { svg } = await window.mermaid.render(`m${i}`, code);
        document.getElementById("c").innerHTML = svg;
        return null;
      } catch (e) {
        return String(e && e.message ? e.message : e);
      }
    }, { code, i });
    if (err) {
      failed[code] = err;
      return;
    }
    fs.writeFileSync(diagramFile(code), await page.locator("#c").screenshot({ type: "png", animations: "disabled", timeout: 20000 }));
  }
}

function diagramFile(code) {
  return path.join(DIAGRAMS, crypto.createHash("sha1").update(code).digest("hex").slice(0, 16) + ".png");
}

function pngSize(data) {
  return { w: data.readUInt32BE(16), h: data.readUInt32BE(20) };
}

function imageParagraphs(data, caption, scale = 1) {
  const { w, h } = pngSize(data);
  let width = Math.min(MAX_IMG_W, w / scale);
  let height = (h * width) / w;
  if (height > MAX_IMG_H) {
    width = (width * MAX_IMG_H) / height;
    height = MAX_IMG_H;
  }
  const out = [new Paragraph({ alignment: AlignmentType.CENTER, keepNext: true, children: [new ImageRun({ type: "png", data, transformation: { width: Math.round(width), height: Math.round(height) } })] })];
  if (caption) out.push(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 160 }, children: inline(caption, { size: 18, italics: true, color: "595959" }) }));
  return out;
}

// ------------------------------------------------------------------ inline Markdown
const ESC = { "\\_": "", "\\*": "", "\\[": "", "\\]": "", "\\|": "", "\\`": "", "\\#": "", "\\>": "", "\\-": "", "\\.": "", "\\(": "", "\\)": "" };
const UNESC = Object.fromEntries(Object.entries(ESC).map(([k, v]) => [v, k.slice(1)]));

function decode(text) {
  return String(text)
    .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)))
    .replace(/&nbsp;/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
}

function restore(text) {
  return text.replace(/[-]/g, (c) => UNESC[c]);
}

function inline(text, opts = {}) {
  let t = String(text);
  for (const [k, v] of Object.entries(ESC)) t = t.split(k).join(v);
  t = t.replace(/<br\s*\/?>/gi, "").replace(/<\/?[a-zA-Z][^>]*>/g, "");
  return tokens(decode(t), opts);
}

function tokens(t, opts) {
  const out = [];
  const re = /(`[^`]+`|\*\*[^*]+?\*\*|\[[^\]]+\]\([^)\s]+\)|(?<![\w*])\*[^*\s][^*]*?\*(?![\w*]))/;
  for (const part of t.split(re).filter(Boolean)) {
    if (part.startsWith("`") && part.endsWith("`") && part.length > 1) {
      out.push(...textRuns(restore(part.slice(1, -1)), { ...opts, font: MONO, size: (opts.size || 20) - 1, shading: { type: ShadingType.CLEAR, fill: "F2F2F2", color: "auto" } }));
    } else if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      out.push(...tokens(part.slice(2, -2), { ...opts, bold: true }));
    } else if (/^\[[^\]]+\]\([^)\s]+\)$/.test(part)) {
      const m = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
      const url = restore(m[2]);
      if (/^https?:\/\//.test(url)) {
        out.push(new ExternalHyperlink({ link: url, children: textRuns(restore(m[1]), { ...opts, color: "0563C1", underline: {} }) }));
      } else {
        out.push(...tokens(m[1], { ...opts, color: "1F4E79" }));
      }
    } else if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      out.push(...tokens(part.slice(1, -1), { ...opts, italics: true }));
    } else {
      out.push(...textRuns(restore(part), opts));
    }
  }
  return out;
}

function textRuns(text, opts) {
  return text.split("").map((piece, i) => new TextRun({ text: piece, font: FONT, ...opts, break: i ? 1 : undefined }));
}

function plain(text) {
  return decode(String(text).replace(/<[^>]+>/g, "")).replace(/\*\*|`/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/\\([_*[\]|`#>().-])/g, "$1").trim();
}

// ------------------------------------------------------------------ tables
function splitRow(l) {
  let s = l.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  return s.split(/(?<!\\)\|/).map((c) => c.trim());
}

function table(lines) {
  const rows = lines.filter((l) => !/^\s*\|?\s*:?-{2,}/.test(l)).map(splitRow);
  const cols = Math.max(...rows.map((r) => r.length));
  const size = cols <= 3 ? 19 : cols <= 5 ? 17 : 15;
  const lens = Array.from({ length: cols }, (_, c) => Math.min(60, Math.max(6, ...rows.map((r) => plain(r[c] || "").length))));
  const total = lens.reduce((a, b) => a + b, 0);
  const widths = lens.map((l) => Math.floor((W * l) / total));
  return new Table({
    width: { size: W, type: WidthType.DXA },
    columnWidths: widths,
    rows: rows.map((r, i) => new TableRow({
      tableHeader: i === 0,
      cantSplit: false,
      children: widths.map((cw, c) => new TableCell({
        borders,
        width: { size: cw, type: WidthType.DXA },
        shading: i === 0 ? { fill: "DCE6F1", type: ShadingType.CLEAR, color: "auto" } : undefined,
        margins: { top: 40, bottom: 40, left: 70, right: 70 },
        children: [new Paragraph({ children: inline(r[c] || "", { size, bold: i === 0 || undefined }) })],
      })),
    })),
  });
}

// ------------------------------------------------------------------ one document
function listInfo(l) {
  const m = /^(\s*)([*+-]|\d+[.)])\s+(.*)$/.exec(l);
  if (!m) return null;
  const ind = m[1].replace(/\t/g, "    ").length;
  return { level: ind === 0 ? 0 : ind <= 4 ? 1 : ind <= 7 ? 2 : 3, numbered: /\d/.test(m[2]), text: m[3], ind };
}

function convert(md, mdDir, title, source, failedDiagrams) {
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  const body = [];
  const contents = [];
  let inList = false;
  let bm = 0;
  let skippedTitle = false;
  const isBlockStart = (l) => /^\s*(#{1,6}\s|\||```|>|([*+-]|\d+[.)])\s|---+\s*$|!\[)/.test(l);

  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i];
    const l = raw.trimEnd();
    if (!l.trim()) continue;
    const t = l.trim();
    const indent = raw.length - raw.trimStart().length;

    if (t.startsWith("```")) {
      const lang = t.slice(3).trim().toLowerCase();
      const code = [];
      for (i += 1; i < lines.length && !lines[i].trim().startsWith("```"); i += 1) code.push(lines[i].slice(Math.min(indent, lines[i].length - lines[i].trimStart().length)));
      if (lang === "mermaid") {
        const c = code.join("\n");
        const f = diagramFile(c);
        if (fs.existsSync(f)) body.push(...imageParagraphs(fs.readFileSync(f), "", 2));
        else body.push(new Paragraph({ children: [new TextRun({ text: `[diagram could not be drawn: ${failedDiagrams[c] || "unknown"}]`, color: "C00000", font: FONT })] }));
      } else {
        for (const c of code) {
          body.push(new Paragraph({ shading: { fill: "F2F2F2", type: ShadingType.CLEAR, color: "auto" }, spacing: { after: 0 }, indent: inList ? { left: 360 } : undefined,
            children: [new TextRun({ text: c || " ", font: MONO, size: 16 })] }));
        }
        body.push(new Paragraph({ spacing: { after: 60 }, children: [] }));
      }
      continue;
    }

    const img = /^!\[([^\]]*)\]\(([^)]+)\)\s*$/.exec(t);
    if (img) {
      const file = [path.join(mdDir, img[2]), path.join(mdDir, "results", img[2])].find((f) => fs.existsSync(f) && /\.png$/i.test(f));
      if (file) body.push(...imageParagraphs(fs.readFileSync(file), img[1]));
      else body.push(new Paragraph({ children: inline(`[picture: ${img[1] || img[2]}]`, { italics: true, color: "7F7F7F" }) }));
      continue;
    }

    const h = /^(#{1,6})\s+(.*?)\s*#*$/.exec(t);
    if (h && indent < 4) {
      inList = false;
      const level = h[1].length;
      if (level === 1 && !skippedTitle && plain(h[2]) === title) {
        skippedTitle = true;
        continue;
      }
      const id = `h${(bm += 1)}`;
      const heading = [HeadingLevel.HEADING_1, HeadingLevel.HEADING_1, HeadingLevel.HEADING_2, HeadingLevel.HEADING_3, HeadingLevel.HEADING_4, HeadingLevel.HEADING_5, HeadingLevel.HEADING_6][level];
      body.push(new Paragraph({ heading, keepNext: true, spacing: { before: level <= 2 ? 300 : 200, after: 100 },
        children: [new Bookmark({ id, children: inline(h[2], { color: ACCENT }) })] }));
      if (level <= 3) contents.push({ level, text: plain(h[2]), id });
      continue;
    }

    if (t.startsWith("|")) {
      const block = [];
      for (; i < lines.length && lines[i].trim().startsWith("|"); i += 1) block.push(lines[i]);
      i -= 1;
      inList = false;
      body.push(table(block));
      body.push(new Paragraph({ spacing: { after: 60 }, children: [] }));
      continue;
    }

    if (/^(---+|\*\*\*+|___+)$/.test(t)) {
      body.push(new Paragraph({ border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: "BFBFBF", space: 1 } }, children: [] }));
      continue;
    }

    if (t.startsWith(">")) {
      let text = t.replace(/^>\s?/, "");
      for (; i + 1 < lines.length && lines[i + 1].trim().startsWith(">"); i += 1) text += "" + lines[i + 1].trim().replace(/^>\s?/, "");
      body.push(new Paragraph({ indent: { left: 560 + (inList ? 360 : 0) }, spacing: { after: 120 },
        border: { left: { style: BorderStyle.SINGLE, size: 12, color: "9DC3E6", space: 8 } },
        children: inline(text.replace(//g, "<br>"), { size: 20, italics: true, color: "404040" }) }));
      continue;
    }

    const li = listInfo(raw);
    if (li) {
      let text = li.text;
      for (; i + 1 < lines.length && lines[i + 1].trim() && !isBlockStart(lines[i + 1]) && /^\s+\S/.test(lines[i + 1]); i += 1) text += " " + lines[i + 1].trim();
      inList = true;
      if (li.numbered) {
        const num = /^\s*(\d+)/.exec(raw)[1];
        body.push(new Paragraph({ indent: { left: 360 * (li.level + 1) + 60, hanging: 360 }, spacing: { after: 50 },
          children: [new TextRun({ font: FONT, size: 20, children: [`${num}.`, new Tab()] }), ...inline(text, { size: 20 })] }));
      } else {
        body.push(new Paragraph({ numbering: { reference: "bullets", level: li.level }, spacing: { after: 50 }, children: inline(text, { size: 20 }) }));
      }
      continue;
    }

    let text = t;
    for (; i + 1 < lines.length && lines[i + 1].trim() && !isBlockStart(lines[i + 1]); i += 1) text += " " + lines[i + 1].trim();
    if (indent === 0) inList = false;
    const left = indent >= 2 ? 360 * Math.min(3, Math.ceil(indent / 3)) : 0;
    body.push(new Paragraph({ indent: left ? { left } : undefined, spacing: { after: 120 }, keepNext: /^\*\*Diagram:/.test(text) || undefined, children: inline(text, { size: 20 }) }));
  }

  const cover = [
    new Paragraph({ spacing: { before: 2600, after: 200 }, children: [new TextRun({ text: title, bold: true, size: 48, font: FONT, color: ACCENT })] }),
    new Paragraph({ spacing: { after: 120 }, children: [new TextRun({ text: `Source: ${source}`, size: 20, font: FONT, color: "595959" })] }),
    new Paragraph({ spacing: { after: 120 }, children: [new TextRun({ text: `Word copy generated ${new Date().toISOString().slice(0, 10)} by make word-docs. The .md file is the original: changes go there, then regenerate.`, size: 20, font: FONT, color: "595959" })] }),
  ];
  const useLevels = contents.length > 70 ? 2 : 3;
  const toc = contents.filter((c) => c.level <= useLevels);
  if (toc.length >= 3) {
    cover.push(new Paragraph({ children: [new PageBreak()] }));
    cover.push(new Paragraph({ spacing: { after: 160 }, children: [new TextRun({ text: "Contents", bold: true, size: 32, font: FONT, color: ACCENT })] }));
    const top = Math.min(...toc.map((c) => c.level));
    for (const c of toc) {
      cover.push(new Paragraph({ indent: { left: 360 * (c.level - top) }, spacing: { after: 30 },
        children: [new InternalHyperlink({ anchor: c.id, children: [new TextRun({ text: c.text, font: FONT, size: c.level === top ? 20 : 18, color: "1F4E79", bold: c.level === top || undefined })] })] }));
    }
  }
  cover.push(new Paragraph({ children: [new PageBreak()] }));
  return makeDoc(title, [...cover, ...body]);
}

function makeDoc(title, children) {
  const lvl = (n, fmt, text) => Array.from({ length: n }, (_, l) => ({ level: l, format: fmt, text: text(l), alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 360 * (l + 1), hanging: 300 } } } }));
  return new Document({
    title,
    creator: "Kairox",
    styles: {
      default: { document: { run: { font: FONT, size: 20 } } },
      paragraphStyles: [
        { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true, run: { size: 32, bold: true, font: FONT, color: ACCENT }, paragraph: { outlineLevel: 0 } },
        { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true, run: { size: 26, bold: true, font: FONT, color: ACCENT }, paragraph: { outlineLevel: 1 } },
        { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true, run: { size: 23, bold: true, font: FONT, color: ACCENT }, paragraph: { outlineLevel: 2 } },
        { id: "Heading4", name: "Heading 4", basedOn: "Normal", next: "Normal", quickFormat: true, run: { size: 21, bold: true, font: FONT, color: ACCENT }, paragraph: { outlineLevel: 3 } },
      ],
    },
    numbering: {
      config: [
        { reference: "bullets", levels: lvl(4, LevelFormat.BULLET, (l) => ["•", "–", "◦", "·"][l]) },
        { reference: "numbers", levels: lvl(4, LevelFormat.DECIMAL, (l) => `%${l + 1}.`).map((x, l) => (l === 1 ? { ...x, format: LevelFormat.LOWER_LETTER } : x)) },
      ],
    },
    sections: [{
      properties: { page: { size: { width: PAGE_W, height: PAGE_H }, margin: { top: MARGIN, bottom: MARGIN, left: MARGIN, right: MARGIN } } },
      footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [
        new TextRun({ text: `${title}   ·   page `, size: 16, font: FONT, color: "7F7F7F" }),
        new TextRun({ children: [PageNumber.CURRENT], size: 16, font: FONT, color: "7F7F7F" }),
      ] })] }) },
      children,
    }],
  });
}

function indexDoc(rows) {
  const children = [
    new Paragraph({ spacing: { before: 1800, after: 200 }, children: [new TextRun({ text: "Kairox platform - documents in Word", bold: true, size: 48, font: FONT, color: ACCENT })] }),
    new Paragraph({ spacing: { after: 160 }, children: inline(`Generated ${new Date().toISOString().slice(0, 10)}. Every file here is a reading copy of a Markdown (.md) document in the repository. The .md is the original: changes are made there and this folder is regenerated with **make word-docs**. This folder is not in git.`, { size: 21 }) }),
    new Paragraph({ spacing: { after: 160 }, children: inline("**Reading order for a review:** 01 the SRS (what the system must do), then 02 Architecture (how it is built), 04 the decisions and open questions, then the rest as needed. The archive (08) is history only.", { size: 21 }) }),
    new Paragraph({ spacing: { after: 240 }, children: inline("In Word, open **View > Navigation Pane** to jump between the headings of a long document; the Contents page of each file is clickable too.", { size: 21 }) }),
  ];
  let group = "";
  const tableRows = [["Folder", "Word file", "What it is for", "Source (.md)"]];
  for (const r of rows) {
    tableRows.push([r.folder === group ? "" : `**${r.folder}**`, r.name, r.purpose, `\`${r.src}\``]);
    group = r.folder;
  }
  children.push(table(tableRows.map((r) => `| ${r.map((c) => c.replace(/\|/g, "\\|")).join(" | ")} |`)));
  return makeDoc("Read me first", children);
}

// ------------------------------------------------------------------ main
async function main() {
  const only = process.argv.slice(2);
  const items = MANIFEST.filter(([src]) => !only.length || only.some((o) => src.endsWith(o)));
  const missing = items.filter(([src]) => !fs.existsSync(path.join(ROOT, src)));
  if (missing.length) console.warn("missing (skipped):", missing.map((m) => m[0]).join(", "));
  const present = items.filter(([src]) => fs.existsSync(path.join(ROOT, src)));

  const codes = [];
  for (const [src] of present) {
    const md = fs.readFileSync(path.join(ROOT, src), "utf8").replace(/\r\n/g, "\n");
    for (const m of md.matchAll(/^([ \t]*)```mermaid\s*\n([\s\S]*?)^[ \t]*```/gm)) {
      const ind = m[1].length;
      codes.push(m[2].replace(/\n$/, "").split("\n").map((x) => x.slice(Math.min(ind, x.length - x.trimStart().length))).join("\n"));
    }
  }
  const failed = await renderDiagrams(codes);
  for (const [code, err] of Object.entries(failed)) console.error(`DIAGRAM FAILED: ${err}\n${code.split("\n")[0]}`);

  const written = [];
  for (const [src, folder, name, purpose] of present) {
    const file = path.join(ROOT, src);
    const md = fs.readFileSync(file, "utf8");
    const h1 = /^#\s+(.+)$/m.exec(md);
    const title = h1 ? plain(h1[1]) : name;
    const doc = convert(md, path.dirname(file), title, src, failed);
    const outDir = path.join(OUT, folder);
    fs.mkdirSync(outDir, { recursive: true });
    const outFile = path.join(outDir, `${name}.docx`);
    fs.writeFileSync(outFile, await Packer.toBuffer(doc));
    written.push({ src, folder, name, purpose });
    console.log(`wrote ${path.relative(ROOT, outFile)}`);
  }
  if (!only.length) {
    fs.writeFileSync(path.join(OUT, "00 Read me first.docx"), await Packer.toBuffer(indexDoc(written)));
    console.log(`wrote ${written.length} documents + 00 Read me first.docx; ${codes.length} diagrams, ${Object.keys(failed).length} failed`);
  }
  if (Object.keys(failed).length) process.exitCode = 1;
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
