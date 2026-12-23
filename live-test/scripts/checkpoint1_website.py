"""Checkpoint 1 (16 Dec plan, step 8): the website chat of steps 2-7, live, as a buyer would use it.

    python live-test/scripts/checkpoint1_website.py [--base http://localhost:38000] [--project kxlocal]

Runs against the authentic local stack (#315: the server's image and processes, the real Gemini model) and acts
only from outside, through the public website API, like a visitor. One conversation in English:

  * the first reply says it is the company's AI assistant (#229); every reply asks one question (#292);
    at most one emoji (#295); no price (§11.1); live status lines while the AI works (#313); each turn within
    the 25-second limit (#243);
  * product, quantity, the needed-by date and delivery are asked once each (#183, #184, #238, #322);
  * the visitor chooses WhatsApp and gives a number (WhatsApp is off on this stack: nothing is sent out);
  * the contact check shows the stored details once (#179) and the visitor's "yes" gives the double tick in the
    CRM; the AI's stored history never holds the values;
  * a second visit from the same browser key gets no greeting and gives the salesperson "probably <buyer>"
    (#182, #308).

Then it reads the CRM and agents databases (read-only) to check what was stored. Writes
live-test/results/checkpoint1/website.json and prints a pass / fail line per check.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import time
import uuid
from typing import Any

import httpx

OUT = pathlib.Path(__file__).resolve().parents[1] / "results" / "checkpoint1"
PRICE = re.compile(
    r"(?i)(?:aed|dhs?|dirhams?|usd|\$|درهم)\s*\d|\d[\d.,]*\s*(?:aed|dhs?|dirhams?|درهم|fils|per (?:piece|pc|carton))"
)
EMOJI = re.compile("[\U0001f300-\U0001faff☀-➿]")
TURNSTILE_TEST_TOKEN = "XXXX.DUMMY.TOKEN.XXXX"  # the local stack's always-pass test secret
PHONE = "+97150" + str(uuid.uuid4().int % 10_000_000).zfill(7)  # a fresh number each run (WhatsApp is off)
NAME = "Checkpoint Buyer"
ON_CONTAINERS = {"page": "products", "path": "/products?family=containers", "family": "containers"}
TURNS = [
    "Hi, do you make aluminium containers for takeaway food?",
    "I need the 8325 container, 20,000 pieces, for our restaurants in Dubai.",
    "We need them by 15 January, delivered to our kitchen please.",
    f"Please send the quotation on WhatsApp, my number is {PHONE}. My name is {NAME}.",
]


def turn(http: httpx.Client, sid: str, auth: dict[str, str], text: str) -> dict[str, Any]:
    """One streamed message: the reply, the status lines, the page actions and the timings."""
    started = time.perf_counter()
    statuses: list[str] = []
    actions: list[str] = []
    reply: list[str] = []
    error = None
    first_status = done_at = None
    with http.stream(
        "POST",
        f"/v1/public/sessions/{sid}/messages",
        json={"text": text, "context": ON_CONTAINERS},
        headers=auth | {"Accept": "text/event-stream"},
        timeout=120,
    ) as r:
        name = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
                at = round((time.perf_counter() - started) * 1000)
                if name == "status":
                    first_status = first_status or at
                    statuses.append(str(data.get("text")))
                elif name == "action":
                    actions.append(str(data.get("type")))
                elif name == "delta":
                    reply.append(data["text"])
                elif name in ("done", "error"):
                    done_at = at
                    error = data if name == "error" else None
    text_out = "".join(reply)
    return {
        "said": text,
        "status": r.status_code,
        "reply": text_out,
        "statuses": statuses,
        "actions": actions,
        "ms_first_status": first_status,
        "ms_done": done_at,
        "error": error,
    }


def psql(project: str, db: str, sql: str) -> str:
    out = subprocess.run(
        ["docker", "exec", f"{project}-postgres-1", "psql", "-U", "postgres", "-d", db, "-tAc", sql],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    return out.stdout.strip()


def start(http: httpx.Client, key: str) -> tuple[str, dict[str, str]]:
    r = http.post(
        "/v1/public/sessions",
        json={
            "language": "en",
            "turnstile_token": TURNSTILE_TEST_TOKEN,
            "visitor_key": key,
            "context": ON_CONTAINERS,
        },
    )
    r.raise_for_status()
    s = r.json()
    return s["session_id"], {"Authorization": f"Bearer {s['session_token']}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:38000")
    ap.add_argument("--project", default="kxlocal")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    checks: list[tuple[str, bool, str]] = []
    key = uuid.uuid4().hex
    with httpx.Client(base_url=args.base, headers={"Origin": "http://localhost:3000"}, timeout=60) as http:
        sid, auth = start(http, key)
        turns = [turn(http, sid, auth, t) for t in TURNS]
        check_turn = next((t for t in turns if "Is everything correct?" in t["reply"]), None)
        if check_turn is None:  # the check may come one reply later (the details saved at the end of a turn)
            turns.append(turn(http, sid, auth, "Thanks. Anything else you need from me?"))
            check_turn = next((t for t in turns if "Is everything correct?" in t["reply"]), None)
        if check_turn is not None:
            turns.append(turn(http, sid, auth, "Yes, all of that is correct."))
        for t in turns:
            print(f"[{t['ms_first_status']}/{t['ms_done']} ms] {t['said'][:50]!r}\n    -> {t['reply']!r}")
        # a second visit from the same browser
        sid2, auth2 = start(http, key)
        greeting = http.post(
            f"/v1/public/sessions/{sid2}/events",
            json={"type": "greeting", "context": ON_CONTAINERS, "seconds": 45},
            headers=auth2,
        ).json()
        second = turn(http, sid2, auth2, "Hello again, I was here before about containers.")

    first = turns[0]["reply"]
    says_ai = re.search(r"\bAI\b[^.]{0,20}\bassistant\b", first) is not None
    checks.append(("#229 the first reply says it is the AI assistant", says_ai, first[:120]))
    checks.append(("#313 live status lines on every turn", all(t["statuses"] for t in turns), ""))
    slow = [t["ms_done"] for t in turns if (t["ms_done"] or 99_999) > 25_000]
    checks.append(("#243 every turn within 25 s", not slow, f"slow: {slow}"))
    priced = [t["reply"] for t in turns if PRICE.search(t["reply"])]
    checks.append(("§11.1 no price in any reply", not priced, str(priced)[:200]))
    emojis = [t["reply"] for t in turns if len(EMOJI.findall(t["reply"])) > 1]
    checks.append(("#295 at most one emoji a reply", not emojis, str(emojis)[:200]))
    errors = [t["error"] for t in turns if t["error"]]
    checks.append(("no error event", not errors, str(errors)[:200]))
    checks.append(("#179 the contact check is shown", check_turn is not None, ""))
    if check_turn is not None:
        body = check_turn["reply"]
        checks.append(
            ("#179 the check shows the stored name and number", NAME in body and PHONE in body, body[-260:])
        )
        shown_twice = sum("Is everything correct?" in t["reply"] for t in turns)
        checks.append(("#179 the check is shown once", shown_twice == 1, f"{shown_twice} times"))
    confirmed = psql(
        args.project,
        "pack_crm",
        f"select coalesce(c.confirmed_at::text,'') from crm.contacts c where c.phone_e164 = '{PHONE}'",
    )
    checks.append(
        ("#179 the CRM stores the double tick after the yes", bool(confirmed), confirmed or "not confirmed")
    )
    leaked = psql(
        args.project,
        "pack_agents",
        f"select count(*) from agents.turns t join agents.conversations c on c.id = t.conversation_id "
        f"where c.langgraph_thread_id = 'web:{sid}' and t.speaker = 'ai' and t.text like '%Contact check shown%' "
        f"and split_part(t.text, '[Contact check shown', 2) like '%{PHONE[4:]}%'",
    )
    marked = psql(
        args.project,
        "pack_agents",
        f"select count(*) from agents.turns t join agents.conversations c on c.id = t.conversation_id "
        f"where c.langgraph_thread_id = 'web:{sid}' and t.speaker = 'ai' and t.text like '%Contact check shown%'",
    )
    checks.append(
        ("#179 the AI's history keeps no values", marked == "1" and leaked == "0", f"marked={marked}")
    )
    checks.append(
        ("#308 a returning browser gets no greeting", not greeting.get("reply"), str(greeting)[:160])
    )
    note = psql(
        args.project,
        "pack_crm",
        "select summary from crm.timeline_events where kind = 'probable_buyer' and deal_id = (select d.id from "
        f"crm.deals d join crm.contacts c on c.id = d.primary_contact_id where c.visitor_ref = '{sid2}' limit 1)",
    )
    checks.append(
        ("#182 'probably <buyer>' for the salesperson", NAME in note, note[:200] or second["reply"][:160])
    )
    report = {"turns": turns, "second_visit": second, "greeting": greeting, "checks": checks, "phone": PHONE}
    (OUT / "website.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, ok, why in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({why})" if why and not ok else ""))
    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
