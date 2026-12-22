"""1 Dec decisions check (no platform code touched), live on the kxlive stack: website nudge rules and STOP typed in
the website chat (OPEN_QUESTIONS #86, #118), and whether a guard block pauses the deal (#117).

Usage: python -I live-test/scripts/decisions_check_1dec.py ["first visitor message"]
Writes live-test/results/decisions_check_1dec_<n>.json. Report: TEST_REPORT.md section 17."""

from __future__ import annotations

import json
import sys
from pathlib import Path
import subprocess
import time
from typing import Any

import httpx

API = "http://localhost:38000"
OUT: dict[str, Any] = {}


def turn(http: httpx.Client, sid: str, auth: dict[str, str], text: str, ctx: dict[str, Any]) -> dict[str, Any]:
    reply: list[str] = []
    actions: list[Any] = []
    done: dict[str, Any] = {}
    with http.stream("POST", f"/v1/public/sessions/{sid}/messages", json={"text": text, "context": ctx},
                     headers=auth | {"Accept": "text/event-stream"}, timeout=180) as r:
        name = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
                if name == "delta":
                    reply.append(str(data.get("text", "")))
                elif name == "action":
                    actions.append(data.get("type"))
                elif name == "done":
                    done = data
        return {"status": r.status_code, "reply": "".join(reply) or done.get("reply"), "actions": actions,
                "done_keys": sorted(done)}


def event(http: httpx.Client, sid: str, auth: dict[str, str], body: dict[str, Any]) -> Any:
    r = http.post(f"/v1/public/sessions/{sid}/events", json=body, headers=auth)
    return {"status": r.status_code, "body": r.json() if r.content else None}


def psql(db: str, sql: str) -> str:
    return subprocess.run(["docker", "exec", "-i", "kxlive-postgres-1", "psql", "-U", "postgres", "-At", "-d", db,
                           "-c", sql], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()


FIRST = sys.argv[1] if len(sys.argv) > 1 else "Hello, I am just looking around for now."
RESULTS = Path(__file__).resolve().parents[1] / "results"


def main() -> None:
    p1 = {"page": "product", "path": "/products/ac-8325", "product_id": "ac-8325"}
    p2 = {"page": "product", "path": "/products/ac-8342", "product_id": "ac-8342"}
    with httpx.Client(base_url=API, timeout=60) as http:
        s = http.post("/v1/public/sessions", json={"language": "en", "voice_consent": True}).json()
        sid, auth = s["session_id"], {"Authorization": f"Bearer {s['session_token']}"}
        OUT["before_engaged_dwell"] = event(http, sid, auth, {"type": "product_dwell", "context": p1, "seconds": 25})
        OUT["turn1"] = turn(http, sid, auth, FIRST, p1)
        t0 = time.time()
        OUT["nudge_a_product_25s"] = event(http, sid, auth, {"type": "product_dwell", "context": p1, "seconds": 25})
        OUT["nudge_b_other_product_at_once"] = event(http, sid, auth,
                                                     {"type": "product_dwell", "context": p2, "seconds": 25})
        time.sleep(max(0.0, 32 - (time.time() - t0)))
        OUT["nudge_c_same_type_after_32s"] = event(http, sid, auth,
                                                   {"type": "product_dwell", "context": p2, "seconds": 25})
        time.sleep(32)
        OUT["nudge_d_contact_idle"] = event(http, sid, auth, {"type": "idle", "context": {"page": "contact",
                                                              "path": "/contact"}, "seconds": 50})
        time.sleep(32)
        OUT["nudge_e_fourth"] = event(http, sid, auth, {"type": "product_dwell", "context": p1, "seconds": 25})
        # STOP typed in the website chat (whole message)
        OUT["stop_turn"] = turn(http, sid, auth, "STOP", p1)
        OUT["after_stop_turn"] = turn(http, sid, auth, "What sizes does the 8325 come in?", p1)
        OUT["session_id"] = sid
    OUT["suppressions_total"] = psql("pack_automation", "select count(*) from automation.suppressions")
    OUT["first_message"] = FIRST
    n = len(list(RESULTS.glob("decisions_check_1dec_*.json"))) + 1
    (RESULTS / f"decisions_check_1dec_{n}.json").write_text(json.dumps(OUT, indent=1, ensure_ascii=False, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
