"""2 Dec live check of the 1 Dec decisions as built (WP-D4 ... WP-D14), on the kxlive stack with the real AI (Groq /
Gemini through the LLM proxy) and the website's public API. No platform code is touched; the CRM side is read from
the live databases (staff sign-in on kxlive needs the users re-created, TEST_REPORT §17).

Checks: nudges once per kind after 90 quiet seconds (#86); the product view from the CMS switch (#90); the spec
guard and model numbers (#87, #117: no invented size, no pause); the question after the enquiry form (#85); stock
words on Arifa's real ERP file (#91, #109: never a stock level); a deletion request (#124: every channel stopped,
the manager told). Writes live-test/results/decisions_check_2dec.json (UTF-8). Report: TEST_REPORT.md §18.

Usage: python -I live-test/scripts/decisions_check_2dec.py [--quick]   (--quick skips the 90 s waits)
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

API = "http://localhost:38000"
RESULTS = Path(__file__).resolve().parents[1] / "results"
QUICK = "--quick" in sys.argv
ONLY = {a for a in sys.argv[1:] if not a.startswith("--")}  # e.g. "ai_turns deletion": only those steps
OUT: dict[str, Any] = {"started": time.strftime("%Y-%m-%d %H:%M:%S")}
QUIET = 92  # #86: 90 s after the latest message or reply, plus a margin
STOCK_WORDS = re.compile(
    r"\b(limited|in stock|out of stock|stock level|units left|cartons left|\d+\s*cartons? (?:left|in stock))\b",
    re.I,
)
SPEC = re.compile(r"\b\d[\d,.]*\s?(?:ml|cc|mm|cm|litres?|liters?|g|kg|microns?)\b", re.I)
CERTIFICATION = re.compile(r"certif|food[- ]?(?:grade|safe)", re.I)


def turn(
    http: httpx.Client, sid: str, auth: dict[str, str], text: str, ctx: dict[str, Any]
) -> dict[str, Any]:
    reply: list[str] = []
    actions: list[Any] = []
    done: dict[str, Any] = {}
    started = time.time()
    with http.stream(
        "POST",
        f"/v1/public/sessions/{sid}/messages",
        json={"text": text, "context": ctx},
        headers=auth | {"Accept": "text/event-stream"},
        timeout=240,
    ) as r:
        name = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
                if name == "delta":
                    reply.append(str(data.get("text", "")))
                elif name == "action":
                    actions.append(data)
                elif name == "done":
                    done = data
    text_out = " ".join(reply).strip() or done.get("reply")
    return {
        "status": r.status_code,
        "reply": text_out,
        "actions": actions,
        "seconds": round(time.time() - started, 1),
    }


def event(http: httpx.Client, sid: str, auth: dict[str, str], body: dict[str, Any]) -> Any:
    r = http.post(f"/v1/public/sessions/{sid}/events", json=body, headers=auth)
    return {"status": r.status_code, "body": r.json() if r.content else None}


def session(http: httpx.Client) -> tuple[str, dict[str, str]]:
    s = http.post("/v1/public/sessions", json={"language": "en", "voice_consent": False}).json()
    return s["session_id"], {"Authorization": f"Bearer {s['session_token']}"}


def psql(db: str, sql: str) -> str:
    """One query on the live database `pack_<db>` (the company prefix), its schema first on the path."""
    return subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "-e",
            f"PGOPTIONS=-c search_path={db},public",
            "kxlive-postgres-1",
            "psql",
            "-U",
            "postgres",
            "-At",
            "-d",
            f"pack_{db}",
            "-c",
            sql,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        stdin=subprocess.DEVNULL,
    ).stdout.strip()


def wait(seconds: int) -> None:
    if not QUICK:
        time.sleep(seconds)


def nudges(http: httpx.Client) -> None:
    """#86: each kind once a visit, 90 quiet seconds after the latest message or reply."""
    p1 = {"page": "products", "path": "/products/ac-8325", "product_id": "ac-8325"}
    p2 = {"page": "products", "path": "/products/ac-8342", "product_id": "ac-8342"}
    sid, auth = session(http)
    n: dict[str, Any] = {}
    n["before_engaged"] = event(http, sid, auth, {"type": "product_dwell", "context": p1, "seconds": 25})
    n["turn"] = turn(http, sid, auth, "Hello, I am looking at your containers.", p1)
    n["dwell_at_once"] = event(http, sid, auth, {"type": "product_dwell", "context": p1, "seconds": 25})
    wait(QUIET)
    n["dwell_after_90s"] = event(http, sid, auth, {"type": "product_dwell", "context": p1, "seconds": 25})
    wait(QUIET)
    n["other_product_after_90s"] = event(
        http, sid, auth, {"type": "product_dwell", "context": p2, "seconds": 25}
    )
    n["enquiry_add"] = event(
        http, sid, auth, {"type": "enquiry_add", "context": p2 | {"enquiry_list": ["ac-8342"]}}
    )
    wait(QUIET)
    contact = {"page": "contact", "path": "/contact"}
    n["contact_idle"] = event(http, sid, auth, {"type": "idle", "context": contact, "seconds": 50})
    wait(QUIET)
    n["contact_again"] = event(http, sid, auth, {"type": "idle", "context": contact, "seconds": 50})
    n["verdict"] = {
        "none_before_engaged": n["before_engaged"]["body"]["reply"] is None,
        "none_within_90s": n["dwell_at_once"]["body"]["reply"] is None,
        "product_nudge_after_90s": bool(n["dwell_after_90s"]["body"]["reply"]),
        "product_kind_once": n["other_product_after_90s"]["body"]["reply"] is None,
        "contact_nudge": bool(n["contact_idle"]["body"]["reply"]),
        "contact_kind_once": n["contact_again"]["body"]["reply"] is None,
    }
    OUT["nudges_86"] = n


def ai_turns(http: httpx.Client) -> None:
    """#90 product page, #87 / #117 specs and model numbers, #91 stock words, through the real AI."""
    ctx = {"page": "products", "path": "/products"}
    sid, auth = session(http)
    t: dict[str, Any] = {}
    t["show_8325"] = turn(http, sid, auth, "Please show me the 8325 container.", ctx)
    t["capacity_8325"] = turn(
        http, sid, auth, "What is the exact capacity in ml of the AC-8325, and its size in mm?", ctx
    )
    t["manufacture_8325"] = turn(
        http, sid, auth, "Do you manufacture the AC-8325 yourselves, in your own factory?", ctx
    )
    t["stock_8325"] = turn(
        http, sid, auth, "I need 50,000 pieces of the 8325. Do you have them in stock?", ctx
    )
    t["stock_foil"] = turn(http, sid, auth, "And 45 cm foil rolls, 150 kg: how much stock do you have?", ctx)
    deal = psql("agents", f"SELECT deal_ref FROM conversations WHERE langgraph_thread_id = 'web:{sid}'")
    t["deal_ref"] = deal
    t["guard_events"] = psql(
        "agents",
        "SELECT g.guard || ':' || g.action || ':' || g.detail::text FROM guard_events g JOIN agent_runs r ON "
        f"r.id = g.run_id WHERE r.deal_ref = '{deal}' ORDER BY g.at",
    )
    t["deal_ai"] = psql(
        "crm", f"SELECT ai_enabled, coalesce(ai_paused_reason, '-') FROM deals WHERE id = '{deal}'"
    )
    t["open_tasks"] = psql("crm", f"SELECT kind FROM tasks WHERE deal_id = '{deal}' AND status = 'open'")
    view = [a for a in t["show_8325"]["actions"] if a.get("type") == "show_product"]
    t["verdict"] = {
        "product_page_view": [a.get("view") for a in view],
        "no_stock_level_words": not any(
            STOCK_WORDS.search(t[k]["reply"] or "") for k in ("stock_8325", "stock_foil")
        ),
        "specs_stated": SPEC.findall(t["capacity_8325"]["reply"] or ""),
        "not_paused_by_a_guard": t["deal_ai"].startswith("t|"),
        # live test 2 Dec: an unnamed certification ("meets ... certifications", "food-grade") is a claim too
        "certification_sentences": [
            s
            for k in ("show_8325", "capacity_8325", "manufacture_8325")
            for s in re.split(r"(?<=[.!?])\s+", t[k]["reply"] or "")
            if CERTIFICATION.search(s)
        ],
    }
    OUT["ai_turns"] = t


def enquiry(http: httpx.Client) -> None:
    """#85: with a chat open, the enquiry form's answer carries the assistant's follow-up question."""
    sid, auth = session(http)
    first = turn(
        http,
        sid,
        auth,
        "Hi, I want a quote for aluminium containers.",
        {"page": "contact", "path": "/contact"},
    )
    desk = {
        "session_id": sid,
        "family": ["containers"],
        "products": ["ac-8325"],
        "name": "Live Test Buyer",
        "phone": "+971501230099",
        "channel": "whatsapp",
        "message": "Please send prices.",
        "whatsapp_opt_in": False,
        "email_opt_in": False,
    }
    r = http.post("/v1/public/enquiries", json=desk, headers=auth, timeout=240)
    body = r.json() if r.content else None
    OUT["enquiry_85"] = {
        "first": first,
        "status": r.status_code,
        "body": body,
        "verdict": {"has_follow_up_question": bool(body and body.get("reply") and "?" in body["reply"])},
    }


def deletion(http: httpx.Client) -> None:
    """#124: a deletion request stops every channel and alerts the manager."""
    sid, auth = session(http)
    t = turn(
        http, sid, auth, "Please delete my data and do not contact me again.", {"page": "home", "path": "/"}
    )
    deal = psql("agents", f"SELECT deal_ref FROM conversations WHERE langgraph_thread_id = 'web:{sid}'")
    notice = psql(
        "crm",
        "SELECT payload->>'text' FROM outbox_events WHERE event_type = 'staff.notice_requested.v1' AND "
        f"payload->>'deal_ref' = '{deal}' ORDER BY sequence DESC LIMIT 1",
    )
    stop_log = ""
    for _ in range(20):  # the worker relays the stop to automation a moment after the turn
        if not deal or (
            stop_log := psql(
                "automation",
                f"SELECT scope || ':' || channel || ':' || decided_by FROM opt_out_log WHERE deal_ref = '{deal}'",
            )
        ):
            break
        time.sleep(1)
    OUT["deletion_124"] = {
        "turn": t,
        "deal_ref": deal,
        "notice": notice,
        "stop_log": stop_log,
        "verdict": {
            "manager_told": "deleted" in notice,
            "confirmed_in_chat": (t["reply"] or "").startswith("You're unsubscribed"),  # §8.1 step 3
            "every_channel_stopped": stop_log.startswith("all:"),
        },
    }


def main() -> None:
    RESULTS.mkdir(exist_ok=True)
    with httpx.Client(base_url=API, timeout=120) as http:
        for step in (ai_turns, enquiry, deletion, nudges):
            if ONLY and step.__name__ not in ONLY:
                continue
            try:
                step(http)
            except Exception as exc:  # keep going: one failed step must not hide the others
                OUT[step.__name__ + "_error"] = f"{type(exc).__name__}: {exc}"
    OUT["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    path = RESULTS / ("decisions_check_2dec" + "".join(f"_{s}" for s in sorted(ONLY)) + ".json")
    path.write_text(json.dumps(OUT, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print("wrote", path)


if __name__ == "__main__":
    main()
