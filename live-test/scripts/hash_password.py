"""TEST STACKS: turn a password into the hash the CRM stores in staff_credentials.password_hash.

It uses the product's own hasher (kx.core.passwords.hash_password, Argon2id, PHC string), so a hash made here
signs in exactly like one the CRM made itself.

    uv run python live-test/scripts/hash_password.py                  # asks for the password (not echoed)
    uv run python live-test/scripts/hash_password.py "My-Password-1"  # from the argument (in shell history)
    uv run python live-test/scripts/hash_password.py --verify '<hash>'  # checks a password on the hash

Inside the local stack (the script comes in on stdin, so give the password as an argument):

    docker exec -i kxlocal-api-1 python - "My-Password-1" < live-test/scripts/hash_password.py

Then, for example:

    UPDATE staff_credentials SET password_hash = '<hash>', must_change_password = false,
           failed_attempts = 0, locked_until = NULL
     WHERE user_id = (SELECT id FROM users WHERE email = 'someone@example.com');

The hash is printed on stdout only; the password is never printed or written anywhere.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from kx.core.passwords import hash_password, password_problem, verify_password


def _ask(confirm: bool) -> str:
    """Read the password without echo; ask twice when making a hash so a typo is not stored."""
    first = getpass.getpass("Password: ")
    if confirm and getpass.getpass("Again: ") != first:
        sys.exit("the two passwords differ")
    return first


def main() -> None:
    parser = argparse.ArgumentParser(description="Hash a staff password the way the CRM does (Argon2id).")
    parser.add_argument("password", nargs="?", help="the password; leave out to be asked without echo")
    parser.add_argument("--verify", metavar="HASH", help="check a password against this hash instead")
    args = parser.parse_args()

    if args.verify:
        password = args.password if args.password is not None else _ask(confirm=False)
        ok = verify_password(password, args.verify)
        print("match" if ok else "NO match")
        sys.exit(0 if ok else 1)

    password = args.password if args.password is not None else _ask(confirm=True)
    problem = password_problem(password)
    if problem:
        # The CRM refuses such a password when a user sets it; warn so the test account matches the real rule.
        print(f"warning: the CRM would refuse this password: {problem}", file=sys.stderr)
    print(hash_password(password))


if __name__ == "__main__":
    main()
