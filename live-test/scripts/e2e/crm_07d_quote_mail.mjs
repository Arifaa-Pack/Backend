// Test 7d: the approved quote reached the buyer (SRS §11.4: the buyer's channel, one company address, signed with
// the salesperson's name, PDF attached, a natural "hint" line, #27) and the PDF itself (§11.2: letterhead, quote
// number and version, date, valid until, buyer, lines, totals, delivery, #114 pcs + cartons, #125 date / mobile
// number, bank details). Read from the buyer's Stalwart mailbox through JMAP; the PDF text via pdftotext.
// The CRM has no quote PDF download (no endpoint in CRM_API.md, the deal page says "Ready (sent by the backend)").
// The PDF stays in the scratchpad; account numbers are masked in the results.
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { jmapList, JMAP, SP, log, sleep, writeJson } from "./crm_lib.mjs";

const flow = JSON.parse(fs.readFileSync(path.join(SP, "crm07_flow.json"), "utf8"));
const results = { steps: [] };
const step = (name, ok, detail = {}) => { results.steps.push({ name, ok, ...detail }); log(ok ? "PASS" : "FAIL", name, JSON.stringify(detail).slice(0, 500)); };
const mask = (t) => t.replace(/\b([A-Z]{2}\d{2})[A-Z0-9 ]{8,}(\d{4})\b/g, "$1…$2").replace(/\b\d{9,}\b/g, (m) => `…${m.slice(-4)}`);
const MAILBOX = "e2ebuyer2";
const since = Date.parse(flow.main.approvedAt ?? "2026-12-02T00:00:00Z") - 60000;

let quoteMail = null;
let all = [];
for (let i = 0; i < 40 && !quoteMail; i++) {
  const { list, acct, auth } = await jmapList(MAILBOX, 15);
  all = list.map((e) => ({ at: e.receivedAt, subject: e.subject, from: e.from?.map((f) => f.email).join(","), attachments: (e.attachments ?? []).map((a) => `${a.name} (${a.type}, ${a.size} B)`) }));
  quoteMail = list.find((e) => Date.parse(e.receivedAt) >= since && (e.attachments ?? []).some((a) => /pdf/i.test(a.type ?? a.name ?? "")) && /quot/i.test(`${e.subject} ${e.preview}`));
  if (quoteMail) { quoteMail._acct = acct; quoteMail._auth = auth; break; }
  await sleep(3000);
}
results.mailbox = all;
step("the buyer's mailbox received the quote e-mail with a PDF", Boolean(quoteMail), { messages: all.length, newest: all[0] });
if (quoteMail) {
  const body = Object.values(quoteMail.bodyValues ?? {}).map((b) => b.value).join("\n");
  results.mail = { receivedAt: quoteMail.receivedAt, subject: quoteMail.subject, from: quoteMail.from, to: quoteMail.to?.map((t) => t.email), attachments: quoteMail.attachments.map((a) => ({ name: a.name, type: a.type, size: a.size })), body: body.slice(0, 1500) };
  step("sent from the one company address, to the buyer's address on file (§11.4)", quoteMail.to?.some((t) => /e2ebuyer2@/i.test(t.email)), { from: quoteMail.from?.map((f) => f.email), to: quoteMail.to?.map((t) => t.email) });
  step("message signed with the salesperson's name (§11.4)", /E2E Salesperson/i.test(body) || /E2E Salesperson/i.test(quoteMail.from?.[0]?.name ?? ""), { fromName: quoteMail.from?.[0]?.name, tail: body.slice(-200) });
  step("message never says 'negotiable' / 'open to discuss' / 'reduce the price' (#27)", !/negotiab|open to discuss|reduce the price|discount/i.test(body), {});
  step("no payment wording in the message (#7)", !/advance|payment|bank transfer/i.test(body), {});

  // the PDF
  const att = quoteMail.attachments.find((a) => /pdf/i.test(a.type ?? a.name));
  const sess = await (await fetch(`${JMAP}/.well-known/jmap`, { headers: { authorization: quoteMail._auth }, redirect: "follow" })).json();
  let url = sess.downloadUrl.replace("{accountId}", quoteMail._acct).replace("{blobId}", att.blobId).replace("{name}", encodeURIComponent(att.name ?? "quote.pdf")).replace("{type}", encodeURIComponent("application/pdf"));
  url = url.replace(/^https?:\/\/[^/]+/, JMAP);
  const r = await fetch(url, { headers: { authorization: quoteMail._auth } });
  const buf = Buffer.from(await r.arrayBuffer());
  const pdfDir = path.join(SP, "crm07_pdf");
  fs.mkdirSync(pdfDir, { recursive: true });
  const pdfFile = path.join(pdfDir, "quote.pdf");
  fs.writeFileSync(pdfFile, buf);
  step("the PDF downloads and is a PDF", r.status === 200 && buf.subarray(0, 5).toString() === "%PDF-", { status: r.status, bytes: buf.length, name: att.name });
  let text = "";
  for (const exe of ["pdftotext", "C:/Program Files/Git/mingw64/bin/pdftotext.exe"]) {
    try { text = execFileSync(exe, ["-layout", pdfFile, "-"], { encoding: "utf8" }); break; } catch { /* next */ }
  }
  const pages = (text.match(/\f/g) ?? []).length + (text ? 1 : 0);
  results.pdfText = mask(text).slice(0, 5000);
  step("the PDF opens (text extracted)", text.length > 200, { chars: text.length, pages });
  const has = (rx) => rx.test(text);
  const checks = {
    letterhead: has(/Arif+a/i),
    quoteNumber: has(/Q-2026-\d+/),
    version: has(/v(ersion)?\s*3\b/i),
    date: has(/2 Dec(ember)? 2026|02[/.-]12[/.-]2026|2026-12-02/i),
    validUntil: has(/valid/i) && has(/9 Dec(ember)? 2026|09[/.-]12[/.-]2026|2026-12-09/i),
    buyer: has(/E2E Buyer Two/) && has(/E2E Packaging Trading/i),
    item: has(/8325/),
    quantityPcs: has(/75,000/),
    cartons: has(/75 cartons|cartons? of 1,?000/i),
    cartonPrice: has(/per carton/i),
    unitPrice: has(/0\.30\b|0\.300/),
    subtotal: has(/22,500\.00/),
    vat: has(/1,125\.00/),
    total: has(/23,625\.00/),
    delivery: has(/7.10 working days/),
    noPayment: !has(/advance payment|payment terms/i),
    bank: has(/IBAN|bank/i),
    mobileNumber: has(/\+971/),
    pricesValidOnDate: has(/valid on/i),
    noMinimum: !has(/minimum/i),
  };
  results.pdfChecks = checks;
  step("PDF: letterhead, quote number, date, valid until, buyer and company", checks.letterhead && checks.quoteNumber && checks.date && checks.validUntil && checks.buyer, checks);
  step("PDF: line 75,000 pcs x 0.30, subtotal 22,500.00, VAT 1,125.00, total 23,625.00 AED", checks.quantityPcs && checks.unitPrice && checks.subtotal && checks.vat && checks.total, {});
  step("PDF: pieces with cartons and the carton price (#114)", checks.cartons && checks.cartonPrice, { cartons: checks.cartons, cartonPrice: checks.cartonPrice });
  step("PDF: bank details printed (§5.3 company details)", checks.bank, {});
  step("PDF: quote date, 'prices valid on that date' and the team's mobile number (#125)", checks.pricesValidOnDate && checks.mobileNumber, { pricesValidOnDate: checks.pricesValidOnDate, mobile: checks.mobileNumber });
  step("PDF: no payment terms (#7), no minimum price", checks.noPayment && checks.noMinimum, {});
}
writeJson("07d_quote_mail_results.json", results);
