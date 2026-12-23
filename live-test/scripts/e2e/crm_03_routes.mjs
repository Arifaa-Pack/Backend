// Test 2: every CRM route for each role (sales, manager, md, admin) on the live data. Per screen: the URL it ended
// on, visible error / empty-state texts, the /v1 calls (status, timing), console errors and a screenshot.
// Usage: node crm_03_routes.mjs [role ...]   (default: all four)
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, log, sleep, writeJson, saveSession,
  ensureSignedIn } from "./crm_lib.mjs";

const USERS = { sales: "e2esales", manager: "e2emanager", md: "e2emd", admin: "e2eadmin" };
const ROUTES = ["/", "/inbox", "/pipeline", "/requests", "/contacts", "/orders", "/products", "/stock", "/dashboards", "/settings", "/account"];
const roles = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(USERS);
const ERR_RX = /Couldn.t load|Request failed|Not allowed|Something went wrong|Can.t reach|Application error|Unhandled Runtime Error|undefined|NaN|\[object Object\]/;

async function screenFacts(page) {
  const main = page.locator("main").first();
  const text = (await main.innerText().catch(() => "")).replace(/\s+\n/g, "\n");
  const headings = await page.locator("main h1, main h2").allInnerTexts().catch(() => []);
  const errLines = text.split("\n").filter((l) => ERR_RX.test(l)).slice(0, 12);
  const demo = await page.getByText("Sample data", { exact: true }).isVisible().catch(() => false);
  const nextIssues = await page.locator("nextjs-portal").count().catch(() => 0);
  return { url: page.url().replace(CRM, ""), headings: headings.slice(0, 12), errLines, demoBadge: demo, nextPortal: nextIssues, text: text.slice(0, 2500) };
}

const all = {};
await launch();
for (const role of roles) {
  const user = USERS[role];
  const ctx = await newContext(`routes-${role}`, { session: user });
  const page = await ctx.newPage();
  const rec = record(page, ctx);
  const out = { role, user, screens: {} };
  try {
    rec.screen = "signin";
    const s = await ensureSignedIn(page, ctx, user);
    out.sessionReused = s.reused;
    let dealId = null;
    for (const route of ROUTES) {
      rec.screen = route;
      const t0 = Date.now();
      await page.goto(`${CRM}${route}`, { waitUntil: "domcontentloaded", timeout: 90000 });
      await settle(page, { maxMs: 30000 });
      await sleep(1200);
      const facts = await screenFacts(page);
      facts.loadMs = Date.now() - t0;
      facts.calls = rec.calls.filter((c) => c.screen === route).map((c) => `${c.method} ${c.path} ${c.status} ${c.ms}ms`);
      facts.failedCalls = rec.calls.filter((c) => c.screen === route && c.status >= 400).map((c) => ({ call: `${c.method} ${c.path}`, status: c.status, excerpt: c.excerpt }));
      facts.consoleErrors = rec.console.filter((c) => c.screen === route && c.type === "error").map((c) => c.text.slice(0, 300));
      facts.shot = await shot(page, `03_${role}_${route === "/" ? "today" : route.slice(1)}`);
      out.screens[route] = facts;
      log(role, route, facts.url, `${facts.loadMs}ms`, "fail:", facts.failedCalls.length, "console:", facts.consoleErrors.length, facts.errLines.join(" / ").slice(0, 160));
      if (route === "/pipeline" && !dealId) {
        const deals = rec.calls.find((c) => c.screen === "/pipeline" && c.path.startsWith("/v1/deals") && c.status === 200);
        dealId = deals?.body?.items?.[0]?.id ?? null;
      }
      if (route === "/settings") {
        const tabs = await page.locator('[role="radiogroup"] [role="radio"], [aria-label="Section"] button').allInnerTexts().catch(() => []);
        out.settingsTabs = tabs;
        for (const tab of tabs) {
          const key = `/settings#${tab}`;
          rec.screen = key;
          await page.locator('[role="radiogroup"] [role="radio"], [aria-label="Section"] button').filter({ hasText: tab }).first().click();
          await settle(page, { maxMs: 20000 });
          await sleep(1000);
          const f = await screenFacts(page);
          f.calls = rec.calls.filter((c) => c.screen === key).map((c) => `${c.method} ${c.path} ${c.status} ${c.ms}ms`);
          f.failedCalls = rec.calls.filter((c) => c.screen === key && c.status >= 400).map((c) => ({ call: `${c.method} ${c.path}`, status: c.status, excerpt: c.excerpt }));
          f.consoleErrors = rec.console.filter((c) => c.screen === key && c.type === "error").map((c) => c.text.slice(0, 300));
          f.shot = await shot(page, `03_${role}_settings_${tab.toLowerCase().replace(/\W+/g, "-")}`);
          out.screens[key] = f;
          log(role, key, "fail:", f.failedCalls.length, "console:", f.consoleErrors.length, f.errLines.join(" / ").slice(0, 160));
        }
      }
    }
    if (dealId) {
      const route = `/deals/${dealId}`;
      rec.screen = "/deals/[id]";
      const t0 = Date.now();
      await page.goto(`${CRM}${route}`, { waitUntil: "domcontentloaded", timeout: 90000 });
      await settle(page, { maxMs: 30000 });
      await sleep(1500);
      const facts = await screenFacts(page);
      facts.loadMs = Date.now() - t0;
      facts.calls = rec.calls.filter((c) => c.screen === "/deals/[id]").map((c) => `${c.method} ${c.path} ${c.status} ${c.ms}ms`);
      facts.failedCalls = rec.calls.filter((c) => c.screen === "/deals/[id]" && c.status >= 400).map((c) => ({ call: `${c.method} ${c.path}`, status: c.status, excerpt: c.excerpt }));
      facts.consoleErrors = rec.console.filter((c) => c.screen === "/deals/[id]" && c.type === "error").map((c) => c.text.slice(0, 300));
      facts.shot = await shot(page, `03_${role}_deal`);
      out.screens["/deals/[id]"] = facts;
      log(role, "/deals/[id]", facts.url, "fail:", facts.failedCalls.length, "console:", facts.consoleErrors.length, facts.errLines.join(" / ").slice(0, 160));
    } else out.screens["/deals/[id]"] = { skipped: "no deal visible to this role" };
    // an unknown deal id
    rec.screen = "/deals/unknown";
    await page.goto(`${CRM}/deals/0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12`, { waitUntil: "domcontentloaded" });
    await settle(page, { maxMs: 20000 });
    await sleep(1000);
    const unk = await screenFacts(page);
    unk.failedCalls = rec.calls.filter((c) => c.screen === "/deals/unknown" && c.status >= 400).map((c) => ({ call: `${c.method} ${c.path}`, status: c.status }));
    unk.shot = await shot(page, `03_${role}_deal_unknown`);
    out.screens["/deals/unknown"] = unk;
  } catch (e) {
    out.error = String(e).slice(0, 500);
    log("ERROR", role, out.error);
    await shot(page, `03_${role}_error`).catch(() => {});
  }
  out.pageErrors = rec.pageErrors;
  all[role] = out;
  log(dumpRec(ctx, `03_routes_rec_${role}`));
  await saveSession(ctx);
  await ctx.close();
}
writeJson(`03_routes_results_${roles.join("_")}.json`, all);
await closeBrowser();
