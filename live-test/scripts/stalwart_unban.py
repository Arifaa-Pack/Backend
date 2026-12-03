"""Lift Stalwart's ban on this PC and make sure it cannot happen again (3 Dec).

Opening Stalwart's mail port (32525 -> 25) in a browser sends HTTP lines a mail server reads as "Invalid SMTP
command"; after 30 of them Stalwart bans the sender for good (Security.scanBanPeriod null). Inside Docker every
connection from the PC comes from the stack network's gateway (172.20.0.1), so the whole PC is banned:
stalwart_setup.py and every other connection from the PC are refused. The app keeps working (own address).

The PC cannot lift the ban itself, so this runs INSIDE the api container (not banned), fed through stdin:

    Get-Content live-test\\scripts\\stalwart_unban.py | docker exec -i kxuser-api-1 python - admin:live-test-admin
    docker @dc restart stalwart          # the ban list is re-read on restart

It removes every ban and puts the private ranges (Docker's networks, the LAN) on the never-ban list. Safe to run
again. Tested 3 Dec on a throwaway Stalwart v1.1.1: banned exactly as reported, unbanned after the restart, and 15
more browser-style hits no longer banned the PC.
"""

import json
import sys

import httpx

URL = "http://stalwart:8080/jmap"  # the stack's own name for Stalwart, inside its Docker network
NEVER_BAN = ("172.16.0.0/12", "10.0.0.0/8", "192.168.0.0/16")
USER, PWD = (sys.argv[1] if len(sys.argv) > 1 else "admin:live-test-admin").split(":", 1)


def call(*calls: list) -> list:
    body = {"using": ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"], "methodCalls": list(calls)}
    r = httpx.post(URL, auth=(USER, PWD), json=body, timeout=30)
    r.raise_for_status()
    return r.json()["methodResponses"]


bans = call(["x:BlockedIp/get", {"ids": None}, "a"])[0][1]["list"]
for b in bans:
    print(f"ban: {b['address']} ({b.get('reason')}, since {b.get('createdAt')})")
if bans:
    print(json.dumps(call(["x:BlockedIp/set", {"destroy": [b["id"] for b in bans]}, "b"])[0][1]))
have = {a["address"] for a in call(["x:AllowedIp/get", {"ids": None}, "c"])[0][1]["list"]}
missing = {f"n{i}": {"address": a} for i, a in enumerate(NEVER_BAN) if a not in have}
if missing:
    print(json.dumps(call(["x:AllowedIp/set", {"create": missing}, "d"])[0][1]))
print(f"{len(bans)} ban(s) removed; never-ban list: {', '.join(NEVER_BAN)}.")
print("Now restart Stalwart (docker @dc restart stalwart): the change applies on restart.")
