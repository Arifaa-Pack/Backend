// Test 9: notes. The CRM has no note on a deal (no endpoint in CRM_API.md, no box on the deal page); the only notes
// field is the company's (Contacts > Companies > Notes, PATCH /v1/companies/{id}). Edits the test buyer's company
// notes as the manager and checks the save. One browser, closed at the end.
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn } from "./crm_lib.mjs";

const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 400)); };
const COMPANY = "E2E Packaging Trading LLC";

await launch();
const ctx = await newContext("notes-manager", { session: "e2emanager" });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  rec.screen = "signin";
  await ensureSignedIn(page, ctx, "e2emanager");
  rec.screen = "companies";
  await page.goto(`${CRM}/contacts`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await page.getByRole("group", { name: "Records" }).getByRole("button", { name: "Companies", exact: true }).click();
  await settle(page);
  await sleep(1000);
  const row = page.getByRole("row").filter({ hasText: COMPANY }).first();
  const found = await row.isVisible().catch(() => false);
  step("Companies list shows the buyer's company", found, {});
  if (found) {
    await row.click();
    await sleep(800);
    const notes = page.getByLabel("Notes");
    await notes.fill("E2E note 2 Dec: asks for 75,000 pcs a quarter; prefers e-mail.");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await settle(page);
    await sleep(1000);
    const patch = rec.calls.filter((c) => c.method === "PATCH" && /\/v1\/companies\//.test(c.path)).at(-1);
    step("manager saves a note on the company (the only notes field in the CRM)", patch?.status === 200 && /E2E note/.test(patch?.body?.notes ?? ""), { status: patch?.status, excerpt: patch?.excerpt });
    results.shot = await shot(page, "09_company_notes", { fullPage: false });
  }
  results.dealNoteBox = "no note box on the deal page (crm_08 button list) and no deal-notes endpoint in CRM_API.md";
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 400) });
}
log(dumpRec(ctx, "09_notes_rec"));
await saveSession(ctx);
writeJson("09_notes_results.json", results);
await closeBrowser();
