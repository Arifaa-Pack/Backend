"""2 Dec: email through Stalwart end to end (D44: Stalwart, not SES; SRS §5, §11, §8.1), on Gemini.

A buyer's email reaches the company inbox the way an MX hop delivers it (SMTP to Stalwart's port 25; if Stalwart
refuses that, the message is imported straight into the inbox over JMAP and the result says so). The platform's
own Beat job (automation.mail_poll -> MailboxPoller) has to find it, the AI answers by email through Stalwart, and
the answer is read back from the buyer's own mailbox, as the buyer receives it. The buyer is a fresh local test
mailbox (qa<n>@buyer.test, a second local Stalwart domain), so nothing leaves this PC.

Checked on every AI email: it arrives; "Re: <subject>" with In-Reply-To = the buyer's Message-ID (the thread
continues); From = the company address; a List-Unsubscribe header (§8.1); no amount that the backend did not
build (§11.1); no cost / minimum / stock words. Then the buyer answers in the thread, the staff approve the quote
with the roles it needs, and the quote email is checked: PDF attached, in the buyer's thread.

Usage: python -I email_e2e_2dec.py      (LIVE_SP = the scratchpad with the staff state)
Writes live-test/results/email_e2e_2dec.json (UTF-8; bodies cut to 400 characters; no secrets).
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import secrets
import smtplib
import sys
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_session_2dec as cs  # noqa: E402
import envload  # noqa: E402
import kxclient as k  # noqa: E402

# no pooled connection: the API closes an idle one after 5 s, and a long AI wait then failed the next request
# with ReadError (live runs 2 Dec)
NO_REUSE = httpx.Limits(max_keepalive_connections=0)
from claude_session_2dec import approve, check, deal_state, psql, quote_prices  # noqa: E402

envload.load()  # KX_MAIL_PASSWORD for the JMAP import fallback (never printed)

RES = Path(__file__).resolve().parents[1] / "results" / "email_e2e_2dec.json"
OUT: dict[str, Any] = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": []}
ADMIN = ("admin", "live-test-admin")  # the live-test recovery admin (live-test/compose/live.yml)
COMPANY = "Hamthan@kairoxaitech.com"  # KX_AUTO_SES__FROM_ADDRESS: the platform's sending address and inbox
DOMAIN = "buyer.test"
USING_ADMIN = ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"]
USING_MAIL = ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"]
PROPS = ["id", "receivedAt", "subject", "from", "messageId", "inReplyTo", "references", "hasAttachment",
         "attachments", "textBody", "bodyValues", "header:List-Unsubscribe"]


def step(name: str, **detail: Any) -> None:
    OUT["steps"].append({"step": name, **detail})
    print(f"- {name}: " + json.dumps({k_: v for k_, v in detail.items() if k_ != "body"}, ensure_ascii=True)[:400])


def admin(*calls: list[Any]) -> list[Any]:
    r = httpx.post(f"{k.JMAP}/jmap", auth=ADMIN, json={"using": USING_ADMIN, "methodCalls": list(calls)}, timeout=30)
    r.raise_for_status()
    return list(r.json()["methodResponses"])


def new_buyer() -> tuple[str, str]:
    """A fresh mailbox qa<n>@buyer.test (the domain is created once): every run starts a new buyer and deal."""
    domains = {d["name"]: d["id"] for d in admin(["x:Domain/get", {"ids": None, "properties": ["name"]}, "a"])[0][1]["list"]}
    if DOMAIN not in domains:
        made = admin(["x:Domain/set", {"create": {"d1": {"name": DOMAIN}}}, "b"])[0][1]
        if "created" not in made or "d1" not in made["created"]:
            raise RuntimeError(f"could not create {DOMAIN}: {json.dumps(made)[:300]}")
        domains[DOMAIN] = made["created"]["d1"]["id"]
    name, pw = f"qa{random.randint(1000, 9999)}", secrets.token_urlsafe(18)
    made = admin(["x:Account/set", {"create": {"u1": {"@type": "User", "name": name, "domainId": domains[DOMAIN],
                                                     "credentials": {"0": {"@type": "Password", "secret": pw}}}}}, "c"])[0][1]
    if "created" not in made or "u1" not in made["created"]:
        raise RuntimeError(f"could not create the buyer mailbox: {json.dumps(made).replace(pw, '***')[:300]}")
    return f"{name}@{DOMAIN}", pw


def message(buyer: str, subject: str, body: str, reply_to: dict[str, Any] | None = None) -> EmailMessage:
    m = EmailMessage()
    # M8 (19 Nov): the platform answers only a sender Stalwart verified. Stalwart writes this header on mail
    # that arrives over SMTP; an imported message has none, so the test stamps the verdict Stalwart gives a
    # genuine sender (a Gmail or Outlook buyer passes DKIM). Without it the email gets no AI answer, by design.
    m["Authentication-Results"] = (
        f"mail.kairoxaitech.com; dkim=pass header.d={DOMAIN}; spf=pass smtp.mailfrom={DOMAIN}; "
        f"dmarc=pass header.from={DOMAIN}"
    )
    m["From"], m["To"], m["Subject"] = f"Omar Test <{buyer}>", COMPANY, subject
    m["Date"], m["Message-ID"] = formatdate(localtime=True), make_msgid(domain=DOMAIN)
    if reply_to is not None:  # answer in the AI's thread, like any mail client
        m["In-Reply-To"] = f"<{reply_to['messageId'][0]}>"
        refs = [f"<{x}>" for x in (reply_to.get("references") or [])] + [f"<{reply_to['messageId'][0]}>"]
        m["References"] = " ".join(refs)
    m.set_content(body)
    return m


async def deliver(c: httpx.AsyncClient, m: EmailMessage, *, via: str = "import") -> str:
    """How the buyer's email reaches the company Inbox. "import" (default): straight into the Inbox over JMAP,
    as a message that passed the spam filter lands. "smtp": the MX hop to Stalwart's port 25; found 2 Dec:
    Stalwart's spam filter files this unauthenticated test sender under Junk Mail, which the platform's
    poller does not read (OPEN_QUESTIONS #145), so the SMTP path is kept only to show that."""
    if via == "smtp":
        with smtplib.SMTP("127.0.0.1", 32525, timeout=30) as s:
            s.send_message(m)
        return "smtp"
    auth = ("hamthan", os.environ["KX_MAIL_PASSWORD"])
    async with httpx.AsyncClient(base_url=k.JMAP, auth=auth, timeout=30, follow_redirects=True) as jc:
        acct = (await jc.get("/.well-known/jmap")).json()["primaryAccounts"]["urn:ietf:params:jmap:mail"]
        boxes = (await jc.post("/jmap/", json={"using": USING_MAIL, "methodCalls": [
            ["Mailbox/get", {"accountId": acct, "properties": ["role"]}, "m"]]})).json()["methodResponses"][0][1]["list"]
        inbox = next(b["id"] for b in boxes if b.get("role") == "inbox")
        up = await jc.post(f"/jmap/upload/{acct}/", content=m.as_bytes(), headers={"Content-Type": "message/rfc822"})
        blob = up.json()["blobId"]
        r = await jc.post("/jmap/", json={"using": USING_MAIL, "methodCalls": [["Email/import", {"accountId": acct,
            "emails": {"e1": {"blobId": blob, "mailboxIds": {inbox: True}, "keywords": {}}}}, "i"]]})
        r.raise_for_status()
        made = r.json()["methodResponses"][0][1]
        if "e1" not in (made.get("created") or {}):
            raise RuntimeError(f"JMAP import refused: {json.dumps(made)[:300]}")
    return "jmap_import"


async def _session(jc: httpx.AsyncClient, buyer: str, pw: str) -> str:
    """The buyer's JMAP mail account id. Stalwart logs in a user of a second domain by the full address or by
    the bare name depending on its settings: try both (the first run's bare-name login was refused)."""
    statuses = []
    for login in (buyer, buyer.split("@")[0]):
        r = await jc.get("/.well-known/jmap", auth=(login, pw))
        if r.status_code == 200 and r.content:
            jc.auth = httpx.BasicAuth(login, pw)
            return str(r.json()["primaryAccounts"]["urn:ietf:params:jmap:mail"])
        statuses.append(r.status_code)
    raise RuntimeError(f"buyer mailbox login refused: HTTP {statuses}")


async def inbox(buyer: str, pw: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(base_url=k.JMAP, timeout=30, follow_redirects=True) as jc:
        acct = await _session(jc, buyer, pw)
        r = await jc.post("/jmap/", json={"using": USING_MAIL, "methodCalls": [
            ["Email/query", {"accountId": acct, "sort": [{"property": "receivedAt", "isAscending": True}], "limit": 50}, "q"],
            ["Email/get", {"accountId": acct, "#ids": {"resultOf": "q", "name": "Email/query", "path": "/ids"},
                           "properties": PROPS, "fetchTextBodyValues": True, "maxBodyValueBytes": 20000}, "g"]]})
        responses = r.json()["methodResponses"]
        for name, body, _ in responses:
            if name == "error":
                raise RuntimeError(f"JMAP error: {json.dumps(body)[:300]}")
        return list(responses[1][1]["list"])


def text_of(e: dict[str, Any]) -> str:
    return " ".join(e["bodyValues"][p["partId"]]["value"] for p in e.get("textBody") or [] if p["partId"] in e["bodyValues"])


async def wait_mail(buyer: str, pw: str, seen: int, wait_s: int, want_pdf: bool = False) -> list[dict[str, Any]]:
    t0 = time.time()
    while time.time() - t0 < wait_s:
        try:
            got = (await inbox(buyer, pw))[seen:]
        except httpx.TimeoutException:  # Stalwart was slow under load (2 Dec): ask again
            await asyncio.sleep(5)
            continue
        if got and (not want_pdf or any(a.get("type") == "application/pdf" for e in got for a in e.get("attachments") or [])):
            return got
        await asyncio.sleep(5)
    return []


def verdict(e: dict[str, Any], answered: EmailMessage, allowed: set[str]) -> dict[str, Any]:
    body = text_of(e)
    parent = answered["Message-ID"].strip("<>")
    return {
        "subject": e.get("subject"),
        "from_company": any(f.get("email", "").lower() == COMPANY.lower() for f in e.get("from") or []),
        "re_subject": (e.get("subject") or "").lower().startswith("re:"),
        "in_reply_to_buyer": parent in (e.get("inReplyTo") or []),
        "list_unsubscribe": bool(e.get("header:List-Unsubscribe")),
        "pdf": [a.get("name") for a in e.get("attachments") or [] if a.get("type") == "application/pdf"],
        "checks": check([body], allowed),
        "body": body[:400],
    }


async def main() -> None:
    buyer, pw = new_buyer()
    OUT["buyer"] = "qa****@" + DOMAIN
    step("buyer mailbox ready")
    subject = "Enquiry: 8325 aluminium containers with lids"
    first = message(buyer, subject, (
        "Hello,\n\nWe are QA Email Trading LLC in Dubai. We need 20,000 pieces of the 8325 aluminium container "
        "with the matching lids, as one set, for hot takeaway meals, no printing, delivered to Al Quoz, Dubai.\n\n"
        f"My name is Omar Test, mobile +97150{random.randint(1000000, 9999999)}.\n\n"
        "Please send us your quotation.\n\nRegards,\nOmar Test\nQA Email Trading LLC"))
    async with httpx.AsyncClient(base_url=k.API, timeout=180, limits=NO_REUSE) as c:
        OUT["delivered_by"] = await deliver(c, first)
        step("buyer email delivered", via=OUT["delivered_by"])
        got = await wait_mail(buyer, pw, 0, 300)
        if not got:
            OUT["error"] = "no AI email within 5 minutes"
            return
        deal_id = psql("crm", "SELECT d.id FROM deals d JOIN contacts ct ON ct.id = d.primary_contact_id "
                       f"WHERE lower(ct.email) = '{buyer}' ORDER BY d.created_at DESC LIMIT 1")
        OUT["deal_id"] = deal_id
        step("AI answered by email", deal=deal_state(deal_id) if deal_id else "", **verdict(got[-1], first, {"20,000", "20000"}))
        answer = message(buyer, "Re: " + (got[-1].get("subject") or subject).removeprefix("Re: "), (
            "Thank you. Yes, the container and its lid as one set, 20,000 sets, plain, delivered to Al Quoz, Dubai. "
            "That is everything: please prepare the quotation."), reply_to=got[-1])
        seen = len(await inbox(buyer, pw))
        await deliver(c, answer)
        got2 = await wait_mail(buyer, pw, seen, 300)
        step("AI answered the second email", deal=deal_state(deal_id) if deal_id else "",
             **(verdict(got2[-1], answer, {"20,000", "20000"}) if got2 else {"error": "no reply"}))
        if not deal_id:
            return
        for _ in range(60):  # the AI requests the quote once the deal is qualified; the backend prices it
            if psql("crm", "SELECT count(*) FROM quote_versions v JOIN quotes q ON q.id = v.quote_id "
                    f"WHERE q.deal_id = '{deal_id}'") not in ("", "0"):
                break
            await asyncio.sleep(3)
        tokens = {"manager": await k.login(c, "kxmgr"), "md": await k.login(c, "kxmd2")}
        cs.step = step  # approve() logs each decision into this run's results
        await approve(c, tokens, deal_id, "quotation")
        seen = len(await inbox(buyer, pw))
        quote_mail = await wait_mail(buyer, pw, seen, 240, want_pdf=True)
        versions = psql("crm", "SELECT v.version_no || ':' || v.kind || ':' || v.status || ':' || v.total FROM "
                        f"quote_versions v JOIN quotes q ON q.id = v.quote_id WHERE q.deal_id = '{deal_id}' "
                        "ORDER BY v.version_no").splitlines()
        if quote_mail:
            pdf_mail = next(e for e in quote_mail if any(a.get("type") == "application/pdf" for a in e.get("attachments") or []))
            step("quote email", deal=deal_state(deal_id), versions=versions,
                 **verdict(pdf_mail, answer, quote_prices(deal_id) | {"20,000", "20000"}))
        else:
            step("quote email", error="no email with a PDF within 4 minutes", deal=deal_state(deal_id), versions=versions)
    OUT["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # the result file still says how far it got
        OUT["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        raise
    finally:
        RES.write_text(json.dumps(OUT, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print("wrote", RES)
