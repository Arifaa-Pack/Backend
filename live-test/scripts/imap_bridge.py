"""Test-only MX stand-in: kairoxaitech.com's MX is Hostinger, so a buyer's reply lands there, not in our local
Stalwart. This copies new messages FROM the given sender out of the Hostinger inbox (read-only: BODY.PEEK, flags
untouched) and delivers them to Stalwart over SMTP port 25, exactly as an MX hop would. From there the platform's
own Beat job (automation.mail_poll -> MailboxPoller) has to find, record and route the reply.
  python imap_bridge.py <sender|*> [minutes]

15 Dec (WP-H6, "email receive is very slow"): the bridge logged in again every 20 s, so a reply waited up to 20 s
here before the platform's own 30 s poll even started. It now stays connected and uses IMAP IDLE (Python 3.14
imaplib): Hostinger tells it the moment a mail arrives, and it copies it at once (a check every 5 s when IDLE is
not available). `*` bridges every sender except our own mailbox (any test buyer address). Every copy, wait and
reconnect is one printed line with its reason.
"""

from __future__ import annotations

import imaplib
import json
import os
import smtplib
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import envload  # noqa: E402

envload.load()
SENDER, MINUTES = sys.argv[1], float(sys.argv[2] if len(sys.argv) > 2 else 20)
STALWART = ("localhost", int(os.environ.get("STALWART_SMTP_PORT", "32525")))
RCPT = "hamthan@kairoxaitech.com"
OWN = os.environ.get("KX_MAIL_USER", RCPT).lower()
IDLE_S = 25.0  # one IDLE round; Hostinger answers at once when a mail arrives
POLL_S = 5.0  # without IDLE
done: set[bytes] = set()
log: list[dict[str, object]] = []
end = time.time() + MINUTES * 60
since = time.strftime("%d-%b-%Y")


def say(event: str, **kv: object) -> None:
    print(json.dumps({"event": event, "at": time.strftime("%H:%M:%S"), **kv}), flush=True)


def connect() -> imaplib.IMAP4_SSL:
    m = imaplib.IMAP4_SSL("imap.hostinger.com", 993, timeout=60)
    m.login(os.environ["KX_MAIL_USER"], os.environ["KX_MAIL_PASSWORD"])
    m.select("INBOX", readonly=True)
    return m


def sender_of(m: imaplib.IMAP4_SSL, uid: bytes) -> str:
    _, head = m.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (FROM)])")
    raw = head[0][1] if head and isinstance(head[0], tuple) else b""
    return raw.decode(errors="replace").lower()


def bridge(m: imaplib.IMAP4_SSL) -> int:
    """Copy every new matching message to Stalwart; returns how many."""
    query = f"(SINCE {since})" if SENDER == "*" else f'(FROM "{SENDER}" SINCE {since})'
    _, data = m.uid("search", None, query)
    copied = 0
    for uid in data[0].split():
        if uid in done:
            continue
        done.add(uid)
        if SENDER == "*" and OWN in sender_of(m, uid):
            continue  # our own mail (a copy of what we sent): never fed back as a buyer reply
        _, msg = m.uid("fetch", uid, "(BODY.PEEK[])")
        raw = msg[0][1]
        t0 = time.perf_counter()
        with smtplib.SMTP(*STALWART, timeout=30) as s:
            s.sendmail(SENDER if SENDER != "*" else OWN, [RCPT], raw)
        entry = {"uid": uid.decode(), "bytes": len(raw), "smtp_s": round(time.perf_counter() - t0, 3)}
        log.append(entry)
        say("bridge.copied", **entry)
        copied += 1
    return copied


def wait_for_mail(m: imaplib.IMAP4_SSL) -> None:
    """Until Hostinger says a mail arrived (IDLE), or POLL_S without IDLE."""
    if not hasattr(m, "idle") or "IDLE" not in m.capabilities:
        time.sleep(POLL_S)
        return
    with m.idle(duration=min(IDLE_S, max(1.0, end - time.time()))) as idler:
        for typ, _data in idler:
            if typ == "EXISTS":  # a new message in the inbox
                return


say("bridge.started", sender=SENDER, minutes=MINUTES, mode="idle" if hasattr(imaplib.IMAP4, "idle") else "poll")
m: imaplib.IMAP4_SSL | None = None
while time.time() < end:
    try:
        if m is None:
            m = connect()
        bridge(m)
        wait_for_mail(m)
    except (imaplib.IMAP4.error, OSError, smtplib.SMTPException) as e:
        # never silent: why it failed, and it reconnects
        say("bridge.error", error=f"{type(e).__name__}: {str(e)[:200]}",
            fix="Hostinger IMAP dropped or Stalwart's port 25 is down: reconnecting in 5 s")
        try:
            if m is not None:
                m.logout()
        except Exception:  # noqa: BLE001 - the connection is gone anyway
            pass
        m = None
        time.sleep(5)
if m is not None:
    m.logout()
say("bridge.finished", bridged=len(log))
