"""End-to-end test (2 Dec): the tester's Postman collection against the fresh kxlive stack, through postman_run.py.

Differences from a plain postman_run.py run, so this run respects the platform's own controls and the earlier
results:
* the sign-in rate-limit buckets are NOT cleared between groups (postman_run.clear_throttle is a no-op here): a
  429 on the e-mailed-code step is waited out like a person would;
* the roles map onto this test's staff (e2emanager, e2esales, e2emd, e2eadmin; the e-mailed-code sessions of the
  refusal tests use e2esales and e2eadmin), made by e2e_bootstrap.py;
* the summary goes to live-test/results/e2e/api/postman_run.json (the earlier results/postman_run.json stays).

Run:  LIVE_SP=<scratchpad>/e2e .venv/Scripts/python.exe live-test/scripts/e2e_postman.py \
        docs/handoff/postman/Kairox.postman_collection.json docs/handoff/postman/Kairox-local.postman_environment.json \
        <newman.cmd>
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, os.path.dirname(__file__))
import postman_run as pr  # noqa: E402

pr.RES = Path(__file__).resolve().parents[1] / "results" / "e2e" / "api"
pr.RES.mkdir(parents=True, exist_ok=True)
pr.STAFF = {"token_manager": "e2emanager", "token_sales": "e2esales", "token_md": "e2emd", "token_admin": "e2eadmin"}
pr.EMAIL_CODE = {"token_sales_emailcode": "e2esales", "token_admin_emailcode": "e2eadmin"}
pr.clear_throttle = lambda: None  # never go around the sign-in limits

_email_code_token = pr.email_code_token


async def email_code_token(c: httpx.AsyncClient, user: str) -> str:
    for attempt in range(8):
        try:
            return await _email_code_token(c, user)
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 429 or attempt == 7:
                raise
            print(f"{user}: 429 on {e.request.url.path}, waiting 65 s", flush=True)
            await asyncio.sleep(65)
    raise RuntimeError("unreachable")


pr.email_code_token = email_code_token

if __name__ == "__main__":
    pr.main()
