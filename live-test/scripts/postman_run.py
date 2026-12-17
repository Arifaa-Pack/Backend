"""Run the tester's Postman collection (docs/handoff/postman) with newman against the live stack (2 Dec rewrite).

The collection follows the business flow on its own QA deal and is safe on staging (every write works on QA data
or writes back what it read; writes that cannot be put back run only with run_destructive = yes). This harness
plays the tester:

* folder 01 (sign-in) needs a person with an authenticator app, so the harness signs in its own staff accounts
  (kxclient: real TOTP, plus email-code sessions for the refusal tests) and sends each request as the role the
  endpoint is for (docs/handoff/endpoints.json), as a tester switching accounts would;
* the run-only copy of the collection and environment lives in the scratchpad (tokens, test secrets), never in
  the repo; file uploads use the stack's own exports (price list, product workbook: re-importing them changes
  nothing) and Arifa's ERP file as a dry run;
* folders run in groups with fresh 15-minute tokens; the ids one group saves (deal_id, version_id ...) carry on;
* this is a test stack, so run_destructive = yes; fresh QA phone numbers per run.

Only a summary (counts, failing assertions; no tokens or bodies) is written to results/postman_run.json; the
failing requests and answers go to the scratchpad (postman_failures.jsonl) for triage.

Usage: python -I postman_run.py <collection.json> <local environment.json> <newman executable>
"""

from __future__ import annotations

import asyncio
import copy
import json
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kxclient as k  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
RES = REPO / "live-test" / "results"
GROUPS = [
    ["00 Health and keys", "02 Users and admin settings", "03 Contacts, companies and deals"],
    ["04 Products, stock and price list", "05 Quotes, approvals and change requests", "06 Payment, won and orders"],
    ["07 Dashboards and exports", "08 Channels admin", "09 Buyer simulation - WhatsApp",
     "10 Buyer simulation - Website chat"],
    ["12 Unsubscribe link", "13 Telnyx call webhooks", "14 Negative and security tests",
     "15 CMS: website content and editors"],
]  # folder 01 is signed in by the harness; 11 (Payload webhook) was retired on 2 Dec (#79)
ROLE_PREF = ("manager", "md", "admin", "sales")
STAFF = {"token_manager": "kxmgr", "token_sales": "kxsales1", "token_md": "kxmd2", "token_admin": "kxadmin2"}
EMAIL_CODE = {"token_sales_emailcode": "kxsales2", "token_admin_emailcode": "kxadmin"}
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201a5f6"
    "3e2f0000000049454e44ae426082"
)


def container_env(name: str) -> str:
    return subprocess.run(["docker", "exec", "kxlive-api-1", "printenv", name], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=30).stdout.strip()


def clear_throttle() -> None:
    """The harness signs in many times from one IP: clear the stack's sign-in buckets (M3) between groups."""
    subprocess.run(["docker", "exec", "kxlive-redis-1", "sh", "-c",
                    "redis-cli --scan --pattern 'kx:pack:rl:auth*' | xargs -r redis-cli del"],
                   capture_output=True, stdin=subprocess.DEVNULL, timeout=30)


async def email_code_token(c: httpx.AsyncClient, user: str) -> str:
    """A session signed in with the EMAIL code (mfa=false): what the refusal tests N06 / N07 need."""
    s = k.load_state()[user]
    r = await c.post("/v1/auth/login", json={"email": s["email"], "password": s["password"]})
    r.raise_for_status()
    challenge = r.json()["challenge_token"]
    t0 = time.time()
    (await c.post("/v1/auth/mfa/email/send", json={"challenge_token": challenge})).raise_for_status()
    code = await k.latest_code(user, t0)
    r = await c.post("/v1/auth/mfa/email/verify", json={"challenge_token": challenge, "code": code})
    r.raise_for_status()
    return str(r.json()["access_token"])


async def tokens() -> dict[str, str]:
    async with httpx.AsyncClient(base_url=k.API, timeout=60) as c:
        out = {var: await k.login(c, user) for var, user in STAFF.items()}
        for var, user in EMAIL_CODE.items():
            out[var] = await email_code_token(c, user)
    out["access_token"] = out["token_manager"]  # the scripts' own reads (pm.sendRequest) use it
    return out


async def files(token: str) -> dict[str, Path]:
    """Upload files that change nothing: the stack's own price list and product workbook, the ERP stock list
    without costs (data/crm/erp-stock.xlsx: Arifa's own export is kept out of git since 17 Dec, #112)."""
    out = {"logo": k.SP / "qa-logo.png", "erp": REPO / "data" / "crm" / "erp-stock.xlsx"}
    out["logo"].write_bytes(PNG_1X1)
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(base_url=k.API, timeout=120) as c:
        for name, url in (("price_list", "/v1/price-list/export"), ("workbook", "/v1/catalogue/workbook")):
            r = await c.get(url, headers=h)
            if r.status_code == 200:
                out[name] = k.SP / f"qa-{name}.xlsx"
                out[name].write_bytes(r.content)
            else:
                print(f"could not download {url}: {r.status_code}")
    return out


def unsubscribe_token(secret: str) -> str:
    from kx.automation.optout.router import make_token  # noqa: PLC0415 - the platform's own signer
    from kx.core.identity import recipient_hash  # noqa: PLC0415

    return make_token(secret, recipient_hash("email", "qa.unsubscribe@example.com"))


def uae_mobile() -> str:
    return "+97150" + "".join(random.choice("0123456789") for _ in range(7))


def run_copy(collection: dict[str, Any], uploads: dict[str, Path]) -> dict[str, Any]:
    """Each request as the role its endpoint is for; file bodies pointed at real files."""
    routes = json.loads((REPO / "docs" / "handoff" / "endpoints.json").read_text(encoding="utf-8"))["routes"]
    roles = {r["name"]: r["roles"] for r in routes}
    by_path = {
        "/v1/company/logo": uploads.get("logo"),
        "/v1/price-list/import": uploads.get("price_list"),
        "/v1/catalogue/workbook/preview": uploads.get("workbook"),
        "/v1/catalogue/workbook/apply": uploads.get("workbook"),
        "/v1/catalogue/erp-import": uploads.get("erp"),
    }
    out = copy.deepcopy(collection)

    def walk(items: list[dict[str, Any]]) -> None:
        for it in items:
            if "item" in it:
                walk(it["item"])
                continue
            req = it["request"]
            if "auth" not in req:  # inherits the collection's {{access_token}}: use the endpoint's own role
                role = next((r for r in ROLE_PREF if r in roles.get(it["name"], [])), None)
                if role is not None:
                    req["auth"] = {"type": "bearer",
                                   "bearer": [{"key": "token", "value": "{{token_" + role + "}}", "type": "string"}]}
            body = req.get("body") or {}
            if body.get("mode") == "file":
                path = "/" + "/".join(req["url"].get("path", [])) if isinstance(req["url"], dict) else ""
                src = by_path.get(path.split("?")[0])
                if src is not None:
                    body["file"] = {"src": str(src)}

    walk(out["item"])
    return out


def main() -> None:
    collection_file, env_file, newman = sys.argv[1:4]
    collection = json.loads(Path(collection_file).read_text(encoding="utf-8"))
    env = json.loads(Path(env_file).read_text(encoding="utf-8"))
    clear_throttle()
    fill = asyncio.run(tokens())
    uploads = asyncio.run(files(fill["token_manager"]))
    run_col = k.SP / "postman_run_collection.json"
    run_col.write_text(json.dumps(run_copy(collection, uploads)), encoding="utf-8")
    fill |= {
        "telnyx_callback_secret": container_env("KX_AUTO_TELNYX__CALLBACK_SECRET"),
        "wa_verify_token": container_env("KX_AUTO_WHATSAPP__VERIFY_TOKEN"),
        "unsubscribe_token": unsubscribe_token(container_env("KX_SERVICE_TOKEN_SECRET")),
        "run_destructive": "yes",  # a test stack
        "staff_email": "nobody.qa@example.com",  # N19 locks this address out, never a real account
        "buyer_e164": uae_mobile(),  # a fresh QA buyer per run (an earlier run's buyer may have opted out)
        "closing_buyer_e164": uae_mobile(),
        "custom_buyer_e164": uae_mobile(),
        "turnstile_token": "live-test",
    }
    values = {v["key"]: v for v in env["values"]}
    for key, value in fill.items():
        values.setdefault(key, {"key": key, "type": "secret", "enabled": True})["value"] = value
    env["values"] = list(values.values())
    run_env = k.SP / "postman_run_env.json"  # scratchpad only: it holds tokens and test secrets
    run_env.write_text(json.dumps(env), encoding="utf-8")

    stats: dict[str, int] = {"requests": 0, "assertions": 0, "failed": 0, "skipped": 0}
    failures: list[dict[str, Any]] = []
    triage: list[str] = []
    for n, group in enumerate(GROUPS):
        if n:  # fresh 15-minute tokens for each group; the ids saved so far carry on
            clear_throttle()
            env = json.loads(run_env.read_text(encoding="utf-8"))
            fresh = asyncio.run(tokens())
            for v in env["values"]:
                if v["key"] in fresh:
                    v["value"] = fresh[v["key"]]
            run_env.write_text(json.dumps(env), encoding="utf-8")
        report = k.SP / f"postman_run_report_{n}.json"
        cmd = [newman, "run", str(run_col), "-e", str(run_env), "--export-environment", str(run_env),
               "--reporters", "cli,json", "--reporter-json-export", str(report), "--delay-request", "150",
               "--timeout-request", "120000", "--color", "off"]
        for folder in group:
            cmd += ["--folder", folder]
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=3600, shell=newman.endswith(".cmd"))
        (k.SP / f"postman_run_cli_{n}.txt").write_text(done.stdout + done.stderr, encoding="utf-8")
        run = json.loads(report.read_text(encoding="utf-8"))["run"]
        stats["requests"] += run["stats"]["requests"]["total"]
        stats["assertions"] += run["stats"]["assertions"]["total"]
        stats["failed"] += run["stats"]["assertions"]["failed"]
        stats["skipped"] += sum(1 for ex in run["executions"] if not ex.get("response"))
        failed_ids = set()
        for f in run.get("failures", []):
            failed_ids.add(f.get("source", {}).get("id"))
            failures.append({"group": n, "request": f.get("source", {}).get("name"),
                             "assertion": f.get("error", {}).get("test"),
                             "message": (f.get("error", {}).get("message") or "")[:200]})
        for ex in run["executions"]:
            if ex.get("item", {}).get("id") not in failed_ids:
                continue
            req, resp = ex.get("request", {}), ex.get("response") or {}
            url = req.get("url", {})
            path = "/" + "/".join(url.get("path", [])) if isinstance(url, dict) else str(url)
            stream = resp.get("stream")
            text = bytes(stream["data"]).decode("utf-8", "replace") if isinstance(stream, dict) else ""
            triage.append(json.dumps({"name": ex["item"].get("name"), "req": f"{req.get('method')} {path}",
                                      "body": ((req.get("body") or {}).get("raw") or "")[:400],
                                      "status": resp.get("code"), "resp": text[:600]}, ensure_ascii=True))
        print(f"group {n}: {json.dumps(run['stats']['assertions'])}")
    (k.SP / "postman_failures.jsonl").write_text("\n".join(triage), encoding="utf-8")
    clear_throttle()
    summary = {"stats": stats, "failures": failures, "groups": GROUPS}
    (RES / "postman_run.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(stats))
    for f in failures:
        print("FAIL", f["request"], "|", f["assertion"], "|", f["message"][:120])


if __name__ == "__main__":
    main()
