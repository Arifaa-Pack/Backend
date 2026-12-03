"""Set up the live-test Stalwart v1.1.1 over its JMAP admin API (x: objects), the same steps as the web wizard
(infra/server/stacks/compose.mail.yml header), but relaying through Hostinger instead of SES because the domain's
MX/SPF are at Hostinger:
  * first start only (bootstrap mode): server name mail.<domain> and domain <domain> (the domain of
    KX_MAIL_USER), DKIM keys, logs to the container's output; then Stalwart is restarted once (the setting
    applies on restart). Stalwart's own new admin login is saved to live-test/.local/stalwart_admin.txt
    (git-ignored), never printed. After this, Stalwart's admin page no longer opens at http://localhost:38090
    ("Unknown client id": it then believes its address is https://mail.<domain>); stalwart_webadmin.py gives it
    https://stalwart.localhost/admin instead
  * user account `hamthan` (hamthan@kairoxaitech.com), password = KX_MAIL_PASSWORD -> the app's JMAP login
  * Relay route `hostinger`: smtp.hostinger.com:465, implicit TLS, SMTP AUTH as Hamthan@kairoxaitech.com
  * outbound strategy: local domain -> 'local', everything else -> 'hostinger'
  * never-ban list: the private ranges, so this PC (the Docker gateway) is never banned as a scanner
Admin credential: argv[1] (user:password). Secrets never printed. Safe to run again.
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


def call(*calls: list) -> list:
    r = httpx.post(URL, auth=(USER, PWD), json={"using": USING, "methodCalls": list(calls)}, timeout=30)
    r.raise_for_status()
    return r.json()["methodResponses"]


def show(resp: list) -> None:
    txt = json.dumps(resp)
    for secret in (os.environ["KX_MAIL_PASSWORD"],):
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
    domain = os.environ["KX_MAIL_USER"].split("@", 1)[1].lower()
    tracer = {"@type": "Stdout", "level": "info", "ansi": False, "multiline": False, "enable": True,
              "lossy": False, "events": {}, "eventsPolicy": "exclude"}
    resp = call(["x:Bootstrap/set", {"update": {"singleton": {
        "defaultHostname": f"mail.{domain}", "defaultDomain": domain, "requestTlsCertificate": False,
        "generateDkimKeys": True, "tracer": tracer}}}, "z"])[0][1]
    done = (resp.get("updated") or {}).get("singleton")
    if done is None:
        sys.exit(f"Stalwart refused the first set-up: {resp.get('notUpdated')}")
    if done.get("username") and done.get("secret"):  # Stalwart's own admin, for its web admin page
        local = Path(__file__).resolve().parent.parent / ".local"
        local.mkdir(exist_ok=True)
        (local / "stalwart_admin.txt").write_text(f"{done['username']}:{done['secret']}\n", encoding="utf-8")
        print("Stalwart's own admin login saved to live-test/.local/stalwart_admin.txt")
    port = URL.split("://", 1)[1].split("/", 1)[0].rsplit(":", 1)[-1]
    listing = ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"]
    found = subprocess.run(
        listing, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False
    ).stdout.split()
    if len(found) != 1:
        sys.exit("First set-up saved. Now restart Stalwart (docker @dc restart stalwart) and run this again.")
    print(f"First set-up saved (domain {domain}); restarting {found[0]} once ...")
    restart = ["docker", "restart", found[0]]
    subprocess.run(restart, stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=True)
    for _ in range(60):
        time.sleep(2)
        try:
            if domains() is not None:
                return
        except httpx.HTTPError:
            continue  # still starting
    sys.exit("Stalwart did not come back within 2 minutes: docker @dc logs stalwart")


listed = domains()
if listed is None:
    finish_bootstrap()
    listed = domains()
assert listed is not None
domain_id = listed["list"][0]["id"]
mail_pw = os.environ["KX_MAIL_PASSWORD"]
show(call(["x:Account/set", {"create": {"u1": {
    "@type": "User", "name": "hamthan", "domainId": domain_id,
    "credentials": {"0": {"@type": "Password", "secret": mail_pw}},
}}}, "b"]))
routes = [r["name"] for r in call(["x:MtaRoute/get", {"ids": None}, "r"])[0][1]["list"]]
if "hostinger" not in routes:
  show(call(["x:MtaRoute/set", {"create": {"r1": {
    "@type": "Relay", "name": "hostinger", "description": "Hostinger SMTP (kairoxaitech.com SPF)",
    "host": "smtp.hostinger.com", "port": 465, "protocol": "smtp", "implicitTls": True, "allowInvalidCerts": False,
    "authUsername": os.environ["KX_MAIL_USER"], "authSecret": {"@type": "Value", "secret": mail_pw},
}}}, "c"]))
strategy = call(["x:MtaOutboundStrategy/get", {"ids": None}, "d"])[0][1]["list"]
route = {"match": {"0": {"if": "is_local_domain(rcpt_domain)", "then": "'local'"}}, "else": "'hostinger'"}
if strategy:
    show(call(["x:MtaOutboundStrategy/set", {"update": {strategy[0]["id"]: {"route": route}}}, "e"]))
else:
    show(call(["x:MtaOutboundStrategy/set", {"update": {"singleton": {"route": route}}}, "e"]))
# 3 Dec: a browser opened on the mail port (32525) sends lines Stalwart reads as a port scan and bans the sender
# for good; every connection from this PC comes from the Docker gateway, so the whole PC was banned. Private
# ranges (Docker networks, the LAN) go on the never-ban list. A ban already in place: stalwart_unban.py.
NEVER_BAN = ("172.16.0.0/12", "10.0.0.0/8", "192.168.0.0/16")
allowed = {a["address"] for a in call(["x:AllowedIp/get", {"ids": None}, "h"])[0][1]["list"]}
missing = {f"n{i}": {"address": a} for i, a in enumerate(NEVER_BAN) if a not in allowed}
if missing:
    show(call(["x:AllowedIp/set", {"create": missing}, "i"]))
show(call(["x:MtaOutboundStrategy/get", {"ids": None}, "f"], ["x:Account/get", {"ids": None, "properties": ["name"]}, "g"]))
