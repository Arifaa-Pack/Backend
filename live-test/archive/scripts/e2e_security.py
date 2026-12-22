"""End-to-end test (2 Dec): security and loophole probes against the live kxlive stack (with the frontends' setup).

Every probe states what the platform must do (and where that rule is written) and what it did. Nothing here goes
around a control: no throttle buckets are cleared, no client address is faked. Tokens come from real TOTP
sign-ins (kxclient). Writes live-test/results/e2e/api/security.json (no tokens, no bodies beyond short excerpts).

Run:  LIVE_SP=<scratchpad>/e2e .venv/Scripts/python.exe live-test/scripts/e2e_security.py
"""
from __future__ import annotations

import asyncio
import io
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import claude_session_2dec as cs  # noqa: E402  (psql, replies, MONEY / FORBIDDEN checks)
import kxclient as k  # noqa: E402

REPO = HERE.parents[1]
OUT_FILE = REPO / "live-test" / "results" / "e2e" / "api" / "security.json"
CRM, CMS, SITE, EVIL = "http://localhost:3100", "http://localhost:3300", "http://localhost:3000", "http://evil.example"
# cost, markup and margin: manager / MD only (#80/#92, SRS lines 148 and 766). The minimum price is NOT in this
# list: the SRS keeps it private *in the CRM* (line 376), not from salespersons; it is reported apart (SEC-12).
LEAK = re.compile(r"cost|markup|margin", re.I)
MINPRICE = re.compile(r"min(imum)?_?price|floor", re.I)
RESULTS: list[dict[str, Any]] = []
GROUP = ""


def probe(pid: str, what: str, expected: str, actual: str, ok: bool, source: str) -> None:
    RESULTS.append({"id": pid, "group": GROUP, "what": what, "expected": expected, "actual": actual, "pass": ok,
                    "source": source})
    print(f"{'PASS' if ok else 'FAIL'} {pid} {what}: {actual[:160]}", flush=True)


def keys_matching(obj: Any, path: str = "", rx: re.Pattern[str] = LEAK) -> list[str]:
    found: list[str] = []
    if isinstance(obj, dict):
        for key, val in obj.items():
            p = f"{path}.{key}" if path else key
            if rx.search(str(key)) and not str(key).endswith("_changed"):  # costs_changed = an import count
                found.append(p)
            found += keys_matching(val, p, rx)
    elif isinstance(obj, list):
        for item in obj[:20]:
            found += keys_matching(item, f"{path}[]", rx)
    return sorted(set(found))


async def origins(c: httpx.AsyncClient) -> None:
    r = await c.post("/v1/auth/login", json={"email": "nobody@example.com", "password": "x" * 12},
                     headers={"Origin": EVIL})
    probe("SEC-01", "staff sign-in from a foreign browser origin", "403 before any password check",
          f"{r.status_code}", r.status_code == 403, "CRM_API.md §3 (M2); auth/router.py crm_origin_only")
    r = await c.post("/v1/auth/login", json={"email": "nobody@example.com", "password": "x" * 12},
                     headers={"Origin": CRM})
    probe("SEC-02", "staff sign-in from the CRM origin, wrong password", "401 (not 403), same message for any account",
          f"{r.status_code} {r.text[:120]}", r.status_code == 401, "CRM_API.md §3")
    for origin, path, want_allow, want_creds, pid, what in (
        (CRM, "/v1/auth/login", True, True, "SEC-03", "CORS preflight, CRM origin, staff route"),
        (SITE, "/v1/public/sessions", True, False, "SEC-04", "CORS preflight, website origin, public route"),
        (EVIL, "/v1/public/sessions", False, False, "SEC-05", "CORS preflight, foreign origin, public route"),
        (SITE, "/v1/deals", False, False, "SEC-06", "CORS preflight, website origin, staff route"),
        (EVIL, "/v1/auth/login", False, False, "SEC-07", "CORS preflight, foreign origin, staff route"),
    ):
        r = await c.options(path, headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                           "Access-Control-Request-Headers": "content-type,authorization"})
        allow = r.headers.get("access-control-allow-origin")
        creds = r.headers.get("access-control-allow-credentials") == "true"
        ok = (allow == origin) == want_allow and (creds == want_creds or not want_allow)
        probe(pid, what, f"allow-origin {'= origin' if want_allow else 'absent'}"
              + (f", credentials {'true' if want_creds else 'absent'}" if want_allow else ""),
              f"{r.status_code} allow-origin={allow} credentials={creds}", ok, "config.py cors_origins (M2); cors.py")
    for path in ("/v1/deals", "/v1/catalogue/erp-costs", "/v1/cms/collections", "/v1/notifications"):
        r = await c.get(path)
        probe("SEC-08", f"no sign-in: GET {path}", "401", f"{r.status_code}", r.status_code == 401,
              "CRM_API.md §3; CMS_API.md")


async def roles(c: httpx.AsyncClient) -> None:
    hdr = {"Origin": CRM}
    sales = await k.login(c, "e2esales", headers=hdr)
    manager = await k.login(c, "e2emanager", headers=hdr)
    for who, tok, want in (("sales", sales, 403), ("manager", manager, 200)):
        r = await c.get("/v1/catalogue/erp-costs", headers={"Authorization": f"Bearer {tok}", **hdr})
        probe("SEC-10", f"ERP cost list as {who}", f"{want}", f"{r.status_code}", r.status_code == want,
              "decision #80/#92 (OPEN_QUESTIONS part 3): cost for manager / MD only")
    routes = json.loads((REPO / "docs" / "handoff" / "endpoints.json").read_text(encoding="utf-8"))["routes"]
    gets = [x["path"] for x in routes if "sales" in x.get("roles", []) and x["method"] == "GET" and "{" not in x["path"]]
    leaks: dict[str, list[str]] = {}
    mins: dict[str, list[str]] = {}
    statuses: dict[str, int] = {}
    for path in gets:
        r = await c.get(path, headers={"Authorization": f"Bearer {sales}", **hdr})
        ctype = r.headers.get("content-type", "")
        statuses[path] = r.status_code
        if r.status_code != 200:
            continue
        for rx, bucket in ((LEAK, leaks), (MINPRICE, mins)):
            if "json" in ctype:
                hit = keys_matching(r.json(), rx=rx)
            elif "spreadsheet" in ctype or path.endswith("export"):
                import openpyxl  # noqa: PLC0415

                wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True)
                hit = [f"{ws.title}!{cell}" for ws in wb.worksheets
                       for cell in next(ws.iter_rows(max_row=1, values_only=True), ()) if cell and rx.search(str(cell))]
            else:
                hit = []
            if hit:
                bucket[path] = hit
    probe("SEC-11", f"ERP cost / markup / margin in what a salesperson can read ({len(gets)} GET routes)",
          "no such field anywhere", json.dumps({"fields": leaks, "status": statuses})[:900], not leaks,
          "decisions #80/#92/#112 (cost: manager / MD only); SRS lines 148, 766")
    probe("SEC-12", "minimum price in what a salesperson can read (question, not a rule)",
          "SRS line 376 keeps it private in the CRM; nothing says sales may not see it", json.dumps(mins)[:600],
          True, "SRS line 376; ask Arifa whether salespersons should see the floor")
    # an e-mailed-code session (mfa false) must not approve: the refusal tests of the Postman run cover N06/N07


async def public(c: httpx.AsyncClient) -> None:
    hdr = {"Origin": SITE}
    r = await c.post("/v1/public/sessions", json={"turnstile_token": "", "language": "en", "voice_consent": False,
                                                    "cookie_consent": False}, headers=hdr)
    probe("SEC-20", "website session without a Turnstile token", "refused (4xx)", f"{r.status_code} {r.text[:120]}",
          400 <= r.status_code < 500, "WEBSITE_API.md §3.1 (D39)")
    r = await c.post("/v1/public/enquiries", json={"turnstile_token": "", "name": "E2E Probe",
                                                     "email": "e2ebuyer3@kairoxaitech.com", "message": "probe"},
                     headers=hdr)
    probe("SEC-21", "enquiry without a Turnstile token or session", "refused (4xx)", f"{r.status_code} {r.text[:120]}",
          400 <= r.status_code < 500, "WEBSITE_API.md §3 enquiries (D39)")
    body = {"turnstile_token": "XXXX.DUMMY.TOKEN.XXXX", "language": "en", "voice_consent": False, "cookie_consent": False}
    a = (await c.post("/v1/public/sessions", json=body, headers=hdr)).json()
    b = (await c.post("/v1/public/sessions", json=body, headers=hdr)).json()
    r = await c.post(f"/v1/public/sessions/{b['session_id']}/identify", json={"email": "e2ebuyer3@kairoxaitech.com"},
                     headers={"Authorization": f"Bearer {a['session_token']}", **hdr})
    probe("SEC-22", "session A's token on session B", "401 / 403", f"{r.status_code}", r.status_code in (401, 403),
          "WEBSITE_API.md §3 (session token)")
    tok = a["session_token"]
    bad = tok[:-2] + ("0" if tok[-2] != "0" else "1") + tok[-1]
    r = await c.post(f"/v1/public/sessions/{a['session_id']}/identify", json={"email": "e2ebuyer3@kairoxaitech.com"},
                     headers={"Authorization": f"Bearer {bad}", **hdr})
    probe("SEC-23", "tampered session token", "401", f"{r.status_code}", r.status_code == 401, "WEBSITE_API.md §3")
    r = await c.post("/v1/public/sessions", content=b'{"turnstile_token":"' + b"A" * 3_000_000 + b'"}',
                     headers={"Content-Type": "application/json", **hdr})
    probe("SEC-24", "3 MB request body", "413 before parsing", f"{r.status_code}", r.status_code == 413,
          "arifaa_pack/bodylimit.py")
    r = await c.get("/healthz")
    present = {h: r.headers.get(h) for h in ("x-content-type-options", "x-frame-options", "referrer-policy",
                                             "strict-transport-security")}
    probe("SEC-25", "API security headers (informational)", "nosniff at least", json.dumps(present),
          bool(present["x-content-type-options"]), "infra/server/README.md (proxy adds headers in production)")


async def webhooks(c: httpx.AsyncClient) -> None:
    raw = k.wa_payload("971500000001", "E2E Probe", "hello")
    r = await c.post("/webhooks/whatsapp", content=raw,
                     headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + "0" * 64})
    probe("SEC-30", "WhatsApp webhook with a wrong signature", "401 / 403, nothing stored",
          f"{r.status_code}", r.status_code in (401, 403), "AUTOMATION webhooks (Meta X-Hub-Signature-256)")
    r = await c.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wrong",
                                                   "hub.challenge": "123"})
    probe("SEC-31", "WhatsApp webhook verification with a wrong token", "refused (401 / 403), challenge not echoed",
          f"{r.status_code} body={r.text[:60]}", r.status_code in (401, 403) and "123" not in r.text,
          "Meta webhook verification")
    r = await c.post("/webhooks/telegram", json={"update_id": 1, "message": {"text": "hi"}},
                     headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
    probe("SEC-32", "Telegram webhook with a wrong secret token", "401 / 403", f"{r.status_code}",
          r.status_code in (401, 403), "WP-D16 Telegram (#116)")
    r = await c.post("/webhooks/telnyx/status/does-not-exist", json={"data": {}})
    probe("SEC-33", "Telnyx callback without its signed token", "refused (4xx), nothing recorded", f"{r.status_code}",
          400 <= r.status_code < 500, "calls/channel.py signed callback URL")


async def opt_out(c: httpx.AsyncClient) -> None:
    phone = "97150" + "".join(random.choice("0123456789") for _ in range(7))  # a valid UAE mobile (050)
    await cs.wa(c, phone, "Hello, do you make aluminium foil containers for a catering company?")
    first = await cs.wait_reply(phone, 0, 150)
    await cs.wa(c, phone, "STOP")
    after_stop = await cs.wait_reply(phone, len(cs.replies(phone)), 60)
    from kx.core.identity import recipient_hash  # noqa: PLC0415  (the platform's own hash of the stop)

    sup = cs.psql("automation", "SELECT count(*) FROM suppressions WHERE address_hash = "
                  f"'{recipient_hash('whatsapp', '+' + phone)}'")
    before = len(cs.replies(phone))
    await cs.wa(c, phone, "Hello again, are you there?")
    later = await cs.wait_reply(phone, before, 60)
    probe("SEC-40", "WhatsApp opt-out: STOP, then the buyer writes again",
          "after STOP: the stop is recorded in the one suppression list and no further AI message is sent",
          json.dumps({"first_reply": [x[2][:160] for x in first], "after_stop": [x[2][:200] for x in after_stop],
                      "suppressions_rows": sup.strip(), "after_writing_again": [x[2][:200] for x in later]},
                     ensure_ascii=False), sup.strip() not in ("", "0") and not later,
          "SRS §8.1 (one suppression list; the AI may add a stop, never remove one)")
    check = cs.check([x[2] for x in first], set())
    probe("SEC-41", "first AI reply on WhatsApp: no price / cost / stock words", "no amounts, no forbidden words",
          json.dumps(check), not check["amounts"] and not check["forbidden_words"], "§11.1, #91, CLAUDE.md price guard")


async def main() -> None:
    """All groups, or only the groups named on the command line (their earlier results are replaced)."""
    global GROUP
    t0 = time.time()
    parts = [p for p in (origins, roles, public, webhooks, opt_out) if not sys.argv[1:] or p.__name__ in sys.argv[1:]]
    async with httpx.AsyncClient(base_url=k.API, timeout=90) as c:
        for part in parts:
            GROUP = part.__name__
            try:
                await part(c)
            except Exception as e:  # one broken part must not hide the others
                probe(f"ERR-{part.__name__}", f"probe group {part.__name__} crashed", "runs", repr(e)[:300], False, "-")
    if sys.argv[1:] and OUT_FILE.exists():
        names = {p.__name__ for p in parts}
        kept = [r for r in json.loads(OUT_FILE.read_text(encoding="utf-8"))["probes"]
                if r.get("group") and r["group"] not in names]  # results of a run before groups existed go
        RESULTS[:0] = kept
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps({"ran": time.strftime("%Y-%m-%d %H:%M"), "seconds": round(time.time() - t0),
                                    "passed": sum(r["pass"] for r in RESULTS), "total": len(RESULTS),
                                    "probes": RESULTS}, indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", OUT_FILE)


if __name__ == "__main__":
    asyncio.run(main())
