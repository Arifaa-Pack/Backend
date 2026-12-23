// Test 7e: from the sent quote to READY_TO_CLOSE (SRS §12, §14, #104).
//  1. sales on the deal page: Move to Negotiation (with a reason), then try "Move to Ready to close": the backend
//     must refuse it until the final quote is approved (Approval 2, rules.py, #104);
//  2. the buyer replies by e-mail from the local Stalwart mailbox (JMAP EmailSubmission) accepting the quote;
//     the platform's mail poll hands it to the AI, which should draft the FINAL quote for the salesperson.
// Waits up to 4 minutes for the AI's answer and a final version; part 7f approves it and closes the deal.
import fs from "node:fs";
import path from "node:path";
import { launch, closeBrowser, newContext, record, shot, settle, dumpRec, CRM, JMAP, log, sleep, writeJson, saveSession,
  ensureSignedIn, apiCall, jmapList, SP } from "./crm_lib.mjs";

const FLOW = path.join(SP, "crm07_flow.json");
const flow = JSON.parse(fs.readFileSync(FLOW, "utf8"));
const saveFlow = () => fs.writeFileSync(FLOW, JSON.stringify(flow, null, 1));
const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 500)); };
const DEAL = flow.main.id;
const toast = async (page) => (await page.locator('[aria-live="polite"]').innerText().catch(() => "")).trim();

/** Sends a plain-text e-mail from a local Stalwart mailbox (JMAP: Identity, Email/set, EmailSubmission/set). */
async function jmapSend(mailbox, to, subject, text, inReplyTo) {
  const { acct, auth } = await jmapList(mailbox, 1);
  const call = async (methodCalls) => (await (await fetch(`${JMAP}/jmap/`, { method: "POST", headers: { authorization: auth, "content-type": "application/json" },
    body: JSON.stringify({ using: ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail", "urn:ietf:params:jmap:submission"], methodCalls }) })).json()).methodResponses;
  const [[, boxes], [, ids]] = await call([["Mailbox/get", { accountId: acct, properties: ["id", "role", "name"] }, "m"], ["Identity/get", { accountId: acct }, "i"]]);
  const drafts = boxes.list.find((b) => b.role === "drafts") ?? boxes.list.find((b) => b.role === "sent") ?? boxes.list[0];
  const sent = boxes.list.find((b) => b.role === "sent") ?? drafts;
  let identityId = ids.list?.[0]?.id;
  const address = `${mailbox}@kairoxaitech.com`;
  if (!identityId) {
    const [[, made]] = await call([["Identity/set", { accountId: acct, create: { me: { name: "E2E Buyer Two", email: address } } }, "c"]]);
    identityId = made.created?.me?.id;
  }
  const email = { mailboxIds: { [drafts.id]: true }, keywords: { $draft: true, $seen: true }, from: [{ name: "E2E Buyer Two", email: address }], to: [{ email: to }], subject,
    bodyValues: { b: { value: text } }, textBody: [{ partId: "b", type: "text/plain" }] };
  if (inReplyTo) { email.inReplyTo = [inReplyTo]; email.references = [inReplyTo]; }
  const res = await call([
    ["Email/set", { accountId: acct, create: { draft: email } }, "e"],
    ["EmailSubmission/set", { accountId: acct, create: { sub: { identityId, emailId: "#draft" } },
      onSuccessUpdateEmail: { "#sub": { [`mailboxIds/${drafts.id}`]: null, [`mailboxIds/${sent.id}`]: true, "keywords/$draft": null } } }, "s"],
  ]);
  return { identityId: Boolean(identityId), email: res[0]?.[1]?.created ? "created" : JSON.stringify(res[0]?.[1]?.notCreated ?? res[0]).slice(0, 300), submission: res[1]?.[1]?.created ? "created" : JSON.stringify(res[1]?.[1]?.notCreated ?? res[1]).slice(0, 300) };
}

await launch();
const ctx = await newContext("flow-sales", { session: "e2esales" });
const page = await ctx.newPage();
const rec = record(page, ctx);
try {
  rec.screen = "signin";
  await ensureSignedIn(page, ctx, "e2esales");
  rec.screen = "stage";
  await page.goto(`${CRM}/deals/${DEAL}`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(1500);
  let det = (await apiCall(ctx, "GET", `/v1/deals/${DEAL}`)).json;
  results.stageAtStart = det?.stage;
  if (det?.stage === "QUOTATION") {
    await page.getByRole("button", { name: "Move to Negotiation" }).click();
    await page.getByPlaceholder("Reason (optional)").fill("Buyer is reviewing the special price (e2e)");
    await page.getByRole("button", { name: "Move to Negotiation" }).click();
    await settle(page);
    await sleep(1000);
    const c = rec.calls.filter((x) => /\/stage$/.test(x.path)).at(-1);
    step("Move to Negotiation from the deal page (with a reason)", c?.status === 200, { status: c?.status, excerpt: c?.excerpt, toast: await toast(page) });
  }
  det = (await apiCall(ctx, "GET", `/v1/deals/${DEAL}`)).json;
  if (det?.stage === "NEGOTIATION") {
    const btn = page.getByRole("button", { name: "Move to Ready to close" });
    if (await btn.isVisible().catch(() => false)) {
      await btn.click();
      await page.getByRole("button", { name: "Move to Ready to close" }).last().click();
      await settle(page);
      await sleep(1000);
      const c = rec.calls.filter((x) => /\/stage$/.test(x.path)).at(-1);
      step("Ready to close is refused without an approved final quote (#104, rules.py)", c?.status === 422, { status: c?.status, excerpt: c?.excerpt, toast: await toast(page) });
      results.shotRtcRefused = await shot(page, "07e_ready_to_close_refused", { fullPage: false });
      await page.getByRole("button", { name: "Cancel" }).last().click().catch(() => {});
    } else step("deal page offers 'Move to Ready to close' from Negotiation", false, {});
  }

  // the buyer accepts by e-mail
  if (!flow.main.buyerAcceptSentAt) {
    const { list } = await jmapList("e2ebuyer2", 5);
    const quoteMail = list.find((e) => /Quotation Q-2026/.test(e.subject ?? ""));
    const msgId = null; // Message-ID header is not in the property list; the platform matches the sender's address
    flow.main.buyerAcceptSentAt = new Date().toISOString();
    saveFlow();
    const sent = await jmapSend("e2ebuyer2", "Hamthan@kairoxaitech.com", `Re: ${quoteMail?.subject ?? "Quotation"}`,
      "Hello,\n\nThank you. We accept your quotation Q-2026-00002: 75,000 pcs of the 8325 aluminium container at AED 0.30 per piece, total AED 23,625.00 including VAT.\nPlease send the final quotation so we can place the order.\n\nBest regards,\nE2E Buyer Two\nE2E Packaging Trading LLC", msgId);
    results.buyerEmail = sent;
    step("buyer's acceptance e-mail submitted from the local mailbox (JMAP)", sent.submission === "created", sent);
  }

  // wait for the platform: the inbound message on the timeline, the AI's answer, a final version
  let final = null;
  let tl = [];
  for (let i = 0; i < 48 && !final; i++) {
    await sleep(5000);
    tl = ((await apiCall(ctx, "GET", `/v1/deals/${DEAL}/timeline`)).json?.items ?? []).filter((t) => Date.parse(t.at) >= Date.parse(flow.main.buyerAcceptSentAt) - 5000);
    const q = (await apiCall(ctx, "GET", `/v1/deals/${DEAL}/quotes`)).json ?? [];
    final = q.find((v) => v.kind === "final") ?? null;
    if (i % 6 === 0) log(`  waiting for the AI: ${tl.length} new timeline rows, final=${Boolean(final)}`);
  }
  results.timelineSinceBuyerMail = tl.map((t) => `${t.at?.slice(11, 19)} ${t.actor_type ?? ""} ${t.channel ?? ""} ${t.kind}: ${(t.summary ?? "").slice(0, 200)}`);
  step("the buyer's e-mail reached the deal (inbound on the timeline)", tl.some((t) => /message_in/.test(t.kind)), { rows: results.timelineSinceBuyerMail.slice(0, 8) });
  step("the AI drafted the FINAL quote for the salesperson's Approval 2 (§14)", Boolean(final), final ? { id: final.id, version: final.version_no, status: final.status, total: final.total } : {});
  if (final) { flow.main.final = final.id; saveFlow(); }
  const d2 = (await apiCall(ctx, "GET", `/v1/deals/${DEAL}`)).json;
  results.dealAfterBuyer = { stage: d2?.stage, ai_enabled: d2?.ai_enabled, open_request: d2?.open_request, taken_over_channels: d2?.taken_over_channels, ai_summary: d2?.ai_summary };
  await page.goto(`${CRM}/deals/${DEAL}`, { waitUntil: "domcontentloaded" });
  await settle(page, { maxMs: 30000 });
  await sleep(1500);
  results.shotAfterBuyer = await shot(page, "07e_deal_after_buyer_accepts");
  const buyerMails = await jmapList("e2ebuyer2", 6);
  results.buyerMailbox = buyerMails.list.map((e) => `${e.receivedAt} ${e.subject} [${(e.attachments ?? []).length} att] ${(e.preview ?? "").slice(0, 160)}`);
} catch (e) {
  step("script error", false, { error: String(e).slice(0, 500) });
  await shot(page, "07e_error").catch(() => {});
}
results.failedCalls = rec.calls.filter((c) => c.status >= 400).map((c) => `${c.screen} ${c.method} ${c.path} ${c.status} ${c.excerpt ?? ""}`.slice(0, 400));
writeJson("07e_buyer_accepts_results.json", results);
log(dumpRec(ctx, "07e_buyer_accepts_rec"));
await saveSession(ctx);
await closeBrowser();
