"""Set up a Stalwart v1.1.1 over its JMAP admin API (x: objects), the same steps as the web wizard
(infra/server/stacks/compose.mail.yml header). Every value comes from .env, so the same steps serve the PC test
(kxtest@arifa.parts) and the server (sales@arifa.parts):
  * first start only (bootstrap mode): server name mail.<domain> and domain <domain> (the domain of
    KX_MAIL_USER), no DKIM keys of its own (19 Dec: the relay signs, cPanel's Exim for arifa.parts; a key whose
    record is not in the DNS only adds a failing signature), logs to the container's output; then Stalwart is
    restarted once (the setting applies on restart). Stalwart's own new admin login is saved to
    live-test/.local/stalwart_admin.txt (git-ignored), never printed. After this, Stalwart's admin page no longer
    opens at http://localhost:38090 ("Unknown client id": it then believes its address is https://mail.<domain>);
    stalwart_webadmin.py gives it https://stalwart.localhost/admin instead
  * domains: <domain> and, optional, KX_MAIL_LOCAL_DOMAINS (comma-separated): only for the live-test scripts'
    made-up mailboxes (kx.md@ / buyer.s01@kairoxaitech.com, live_lib.py); leave it out for a test by hand.
    Each passes on (allowRelaying) an address that has no mailbox here, and has no DKIM keys of its own
  * user account KX_AUTO_STALWART__USERNAME (default: KX_MAIL_USER before the @) in <domain>, password
    KX_AUTO_STALWART__PASSWORD (default KX_MAIL_PASSWORD) -> the app's JMAP login; its address is the app's From
    address (KX_AUTO_SES__FROM_ADDRESS)
  * relay route `relay`: KX_MAIL_RELAY_HOST:KX_MAIL_RELAY_PORT (default smtp.hostinger.com:465, the 18 Nov set-up),
    TLS from the first byte on 465, SMTP AUTH as KX_MAIL_USER / KX_MAIL_PASSWORD; rewritten on every run, so a
    changed .env takes effect
  * outbound strategy: an address with a mailbox in this Stalwart -> 'local', every other address -> 'relay'
    (19 Dec, #290: "local domain" kept the mail for the domain's other addresses here, info@ or a staff mailbox
    on cPanel, and bounced it; the relay's server knows where each of them lives)
  * never-ban list: the private ranges, so this PC (the Docker gateway) is never banned as a scanner
  * then one restart: Stalwart reads the routes only when it starts
Admin credential: argv[1] (user:password). Secrets never printed. Safe to run again (an existing account keeps
its password).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, os.path.dirname(__file__))
import envload  # noqa: E402

envload.load()
URL = os.environ.get("STALWART_URL", "http://localhost:38090/jmap")
USER, PWD = sys.argv[1].split(":", 1)
USING = ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"]

MAIL_USER = os.environ["KX_MAIL_USER"].strip()
DOMAIN = MAIL_USER.split("@", 1)[1].lower()
RELAY_PW = os.environ["KX_MAIL_PASSWORD"]
ACCOUNT = (os.environ.get("KX_AUTO_STALWART__USERNAME") or MAIL_USER.split("@", 1)[0]).strip().lower()
ACCOUNT_PW = os.environ.get("KX_AUTO_STALWART__PASSWORD") or RELAY_PW
RELAY_HOST = os.environ.get("KX_MAIL_RELAY_HOST", "smtp.hostinger.com").strip()
RELAY_PORT = int(os.environ.get("KX_MAIL_RELAY_PORT", "465"))
EXTRA_DOMAINS = [d.strip().lower() for d in os.environ.get("KX_MAIL_LOCAL_DOMAINS", "").split(",") if d.strip()]


def call(*calls: list) -> list:
    r = httpx.post(URL, auth=(USER, PWD), json={"using": USING, "methodCalls": list(calls)}, timeout=30)
    r.raise_for_status()
    return r.json()["methodResponses"]


def show(resp: list) -> None:
    txt = json.dumps(resp)
    for secret in (RELAY_PW, ACCOUNT_PW, PWD):
        txt = txt.replace(secret, "***")
    print(txt[:1500])


def domains() -> dict | None:
    """The x:Domain/get answer, or None while the server is in bootstrap mode (a new, empty Stalwart)."""
    name, body, _ = call(["x:Domain/get", {"ids": None, "properties": ["name"]}, "a"])[0]
    if name == "error":
        if "bootstrap" in str(body.get("description", "")).lower():
            return None
        sys.exit(f"Stalwart refused: {body}")
    return body


def finish_bootstrap() -> None:
    """3 Dec (Hamthan's first kxuser start): a new Stalwart answers nothing but its bootstrap object until the
    server name and domain are set and it has restarted once. The 18 Nov stack had this done by hand."""
    tracer = {"@type": "Stdout", "level": "info", "ansi": False, "multiline": False, "enable": True,
              "lossy": False, "events": {}, "eventsPolicy": "exclude"}
    resp = call(["x:Bootstrap/set", {"update": {"singleton": {
        "defaultHostname": f"mail.{DOMAIN}", "defaultDomain": DOMAIN, "requestTlsCertificate": False,
        "generateDkimKeys": False, "tracer": tracer}}}, "z"])[0][1]
    done = (resp.get("updated") or {}).get("singleton")
    if done is None:
        sys.exit(f"Stalwart refused the first set-up: {resp.get('notUpdated')}")
    if done.get("username") and done.get("secret"):  # Stalwart's own admin, for its web admin page
        local = Path(__file__).resolve().parent.parent / ".local"
        local.mkdir(exist_ok=True)
        (local / "stalwart_admin.txt").write_text(f"{done['username']}:{done['secret']}\n", encoding="utf-8")
        print("Stalwart's own admin login saved to live-test/.local/stalwart_admin.txt")
    if not restart(f"First set-up saved (domain {DOMAIN})"):
        sys.exit("First set-up saved. Now restart Stalwart (docker @dc restart stalwart) and run this again.")


def restart(why: str) -> bool:
    """Restart the one container that publishes the admin port and wait until it answers. Stalwart reads the
    first set-up and the outbound strategy only when it starts (19 Dec, probe: a changed route was ignored until
    the restart). False when the container cannot be told apart (then the person restarts it)."""
    port = URL.split("://", 1)[1].split("/", 1)[0].rsplit(":", 1)[-1]
    listing = ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"]
    found = subprocess.run(
        listing, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False
    ).stdout.split()
    if len(found) != 1:
        return False
    print(f"{why}; restarting {found[0]} ...")
    command = ["docker", "restart", found[0]]
    subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=True)
    for _ in range(60):
        time.sleep(2)
        try:
            if domains() is not None:
                return True
        except httpx.HTTPError:
            continue  # still starting
    sys.exit("Stalwart did not come back within 2 minutes: docker @dc logs stalwart")


def ensure_domains(listed: dict) -> str:
    """Every domain this Stalwart holds mailboxes for (the main one, then the test scripts' extra ones); returns
    the main domain's id. A Stalwart first set up for another domain gets the new one added.
    allowRelaying: an address of the domain without a mailbox here (info@, a staff mailbox on cPanel) is passed
    to the relay instead of refused with "mailbox does not exist" (19 Dec, probe). Manual DKIM: a domain made
    here would otherwise get keys of its own (Automatic) that no DNS record backs."""
    have = {str(d["name"]).lower(): d["id"] for d in listed["list"]}
    for name in [DOMAIN, *EXTRA_DOMAINS]:
        if name in have:
            show(call(["x:Domain/set", {"update": {have[name]: {"allowRelaying": True}}}, "b"]))
            continue
        new = {"name": name, "allowRelaying": True, "dkimManagement": {"@type": "Manual"}}
        made = call(["x:Domain/set", {"create": {"d": new}}, "b"])[0][1]
        show([made])
        have[name] = ((made.get("created") or {}).get("d") or {}).get("id")
    if not have[DOMAIN]:
        sys.exit(f"Stalwart did not create the domain {DOMAIN}")
    return str(have[DOMAIN])


def ensure_relay() -> None:
    """The one route out: the mail server of the From address's domain, logged in as KX_MAIL_USER."""
    relay = {
        "@type": "Relay", "name": "relay", "description": f"{RELAY_HOST} as {MAIL_USER}",
        "host": RELAY_HOST, "port": RELAY_PORT, "protocol": "smtp", "implicitTls": RELAY_PORT == 465,
        "allowInvalidCerts": False, "authUsername": MAIL_USER, "authSecret": {"@type": "Value", "secret": RELAY_PW},
    }
    routes = {r["name"]: r["id"] for r in call(["x:MtaRoute/get", {"ids": None}, "r"])[0][1]["list"]}
    if "relay" in routes:  # name and type are fixed once made: send only what can change
        patch = {k: v for k, v in relay.items() if k not in ("@type", "name")}
        show(call(["x:MtaRoute/set", {"update": {routes["relay"]: patch}}, "c"]))
    else:
        show(call(["x:MtaRoute/set", {"create": {"r1": relay}}, "c"]))


listed = domains()
if listed is None:
    finish_bootstrap()
    listed = domains()
assert listed is not None
domain_id = ensure_domains(listed)
show(call(["x:Account/set", {"create": {"u1": {
    "@type": "User", "name": ACCOUNT, "domainId": domain_id,
    "credentials": {"0": {"@type": "Password", "secret": ACCOUNT_PW}},
}}}, "b"]))
ensure_relay()
route = {"match": {"0": {"if": "is_local_address(rcpt)", "then": "'local'"}}, "else": "'relay'"}
show(call(["x:MtaOutboundStrategy/set", {"update": {"singleton": {"route": route}}}, "e"]))
# 3 Dec: a browser opened on the mail port (32525) sends lines Stalwart reads as a port scan and bans the sender
# for good; every connection from this PC comes from the Docker gateway, so the whole PC was banned. Private
# ranges (Docker networks, the LAN) go on the never-ban list. A ban already in place: stalwart_unban.py.
NEVER_BAN = ("172.16.0.0/12", "10.0.0.0/8", "192.168.0.0/16")
allowed = {a["address"] for a in call(["x:AllowedIp/get", {"ids": None}, "h"])[0][1]["list"]}
missing = {f"n{i}": {"address": a} for i, a in enumerate(NEVER_BAN) if a not in allowed}
if missing:
    show(call(["x:AllowedIp/set", {"create": missing}, "i"]))
if not restart("Routes saved"):
    print("Now restart Stalwart (docker @dc restart stalwart): the new routes apply only after a restart.")
show(call(
    ["x:MtaOutboundStrategy/get", {"ids": ["singleton"]}, "f"],
    ["x:Account/get", {"ids": None, "properties": ["name"]}, "g"],
    ["x:Domain/get", {"ids": None, "properties": ["name"]}, "j"],
    ["x:MtaRoute/get", {"ids": None, "properties": ["name", "host", "port"]}, "k"],
))
