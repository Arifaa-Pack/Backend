"""End-to-end test (2 Dec): the AI sales agent through the whole business flow on WhatsApp, real Claude.

Runs claude_session_2dec.py (one WhatsApp buyer: enquiry, qualification, backend-priced quotation approved by the
salesperson, a lower price asked, agreement, final quote and Approval 2, advance, WON; every AI reply checked for
prices the backend did not build, cost / minimum / price steps, stock levels and invented certificates) on the
fresh e2e database:
* its staff names (kxmgr, kxmd2) are aliases of this test's e2emanager and e2emd (same account, same TOTP);
* the result goes to live-test/results/e2e/agents/claude_session.json (the earlier run's file stays untouched).

Run:  LIVE_SP=<scratchpad>/e2e .venv/Scripts/python.exe -I live-test/scripts/e2e_agents.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kxclient as k  # noqa: E402

state = k.load_state()
for alias, user in {"kxmgr": "e2emanager", "kxmd2": "e2emd"}.items():
    state[alias] = dict(state[user])
k.save_state(state)

import claude_session_2dec as cs  # noqa: E402

cs.RES = HERE.parent / "results" / "e2e" / "agents" / "claude_session.json"
cs.RES.parent.mkdir(parents=True, exist_ok=True)

if __name__ == "__main__":
    try:
        asyncio.run(cs.main())
    finally:  # the original writes its result only under its own __main__: do it here, always
        cs.RES.write_text(json.dumps(cs.OUT, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print("wrote", cs.RES)
        print(json.dumps({k_: v for k_, v in cs.OUT.items() if k_ != "steps"}, ensure_ascii=False)[:800])
