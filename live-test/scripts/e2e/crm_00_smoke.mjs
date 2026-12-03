// Smoke: the CRM login page loads through the dev server and the recorder works (no sign-in).
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log } from "./crm_lib.mjs";

await launch();
const ctx = await newContext("smoke");
const page = await ctx.newPage();
const rec = record(page, ctx);
rec.screen = "login";
const t0 = Date.now();
await page.goto(`${CRM}/login`, { waitUntil: "domcontentloaded", timeout: 90000 });
await page.locator('input[type="email"]').waitFor({ timeout: 60000 });
await settle(page);
log("login page ready in", Date.now() - t0, "ms");
log("title:", await page.title());
log("heading:", await page.locator("h1").first().innerText());
await shot(page, "00_login_page");
// An unauthenticated visit to a protected route
rec.screen = "root-unauth";
await page.goto(`${CRM}/pipeline`, { waitUntil: "domcontentloaded", timeout: 90000 });
await page.waitForURL((u) => u.pathname.startsWith("/login"), { timeout: 30000 }).catch(() => {});
await settle(page);
log("after /pipeline unauthenticated:", page.url());
await shot(page, "00_pipeline_unauth");
log(dumpRec(ctx, "00_smoke_rec"));
for (const c of ctx._rec.calls) log(c.method, c.path, c.status, c.ms + "ms", c.excerpt ?? "");
for (const c of ctx._rec.console) log("console", c.type, c.text.slice(0, 200));
await closeBrowser();
