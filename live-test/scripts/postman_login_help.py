"""Sign-in help for testing the live stack with Postman (3 Dec): the test staff and their codes.

The live-test stack has one test user per role (e2esales, e2esales2, e2emanager, e2emd, e2eadmin; e2eeditor for the
CMS), made by e2e_bootstrap.py, each with a password and an authenticator (TOTP) secret. Postman's sign-in folder asks
for an e-mailed code or an authenticator code; this prints them.

  python live-test/scripts/postman_login_help.py users             # each test user's e-mail and role
  python live-test/scripts/postman_login_help.py totp e2emanager   # the current 6-digit authenticator code
  python live-test/scripts/postman_login_help.py code e2esales     # the newest e-mailed sign-in code (local mailbox)
  python live-test/scripts/postman_login_help.py logins            # writes live-test/.local/postman_logins.md:
                                                                   # passwords and authenticator links (git-ignored)

Approvals, prices and settings need an authenticator session (MFA); an e-mailed-code session cannot approve.
The test logins live in live-test/.local/ (git-ignored); nothing secret is printed except the code asked for.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
LOCAL = HERE.parent / ".local"
os.environ.setdefault("LIVE_SP", str(LOCAL))
sys.path.insert(0, str(HERE))
import kxclient as k  # noqa: E402

USAGE = __doc__ or ""


def _state() -> dict[str, dict[str, str]]:
    if not (LOCAL / "staff_state.json").exists():
        sys.exit(f"no test logins in {LOCAL}: run the e2e bootstrap first (see live-test/FRONTEND_SETUP.md)")
    return json.loads((LOCAL / "staff_state.json").read_text(encoding="utf-8"))


def _user(st: dict[str, dict[str, str]], name: str) -> dict[str, str]:
    if name not in st:
        sys.exit(f"unknown test user {name!r}; known: {', '.join(sorted(st))}")
    return st[name]


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return
    st = _state()
    cmd = argv[0]
    if cmd == "users":
        for name, u in sorted(st.items()):
            mfa = "authenticator" if u.get("totp_secret") else "e-mailed code only"
            print(f"{name:<12} {u.get('role', '?'):<14} {u.get('email', '')}  ({mfa})")
    elif cmd == "totp" and len(argv) == 2:
        secret = _user(st, argv[1]).get("totp_secret")
        if not secret:
            sys.exit(f"{argv[1]} has no authenticator: use the e-mailed code ('code {argv[1]}')")
        left = 30 - int(time.time()) % 30
        print(f"{k.totp(secret)}   (valid {left} s more)")
    elif cmd == "code" and len(argv) == 2:
        _user(st, argv[1])
        print(asyncio.run(k.latest_code(argv[1], time.time() - 600)))
    elif cmd == "logins":
        lines = ["# Test logins for the live-test stack (local only; never commit)", "",
                 "| user | role | e-mail | password | authenticator (add to your app) |", "|---|---|---|---|---|"]
        for name, u in sorted(st.items()):
            secret = u.get("totp_secret")
            link = (f"otpauth://totp/Kairox:{quote(u.get('email', name))}?secret={secret}&issuer=Kairox"
                    if secret else "(e-mailed code)")
            lines.append(f"| {name} | {u.get('role', '')} | {u.get('email', '')} | `{u.get('password', '')}` | `{link}` |")
        out = LOCAL / "postman_logins.md"
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"written {out}")
    else:
        print(USAGE)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv[1:])
