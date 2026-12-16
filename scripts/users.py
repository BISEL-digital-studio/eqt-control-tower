"""Create local EQT accounts. Passwords are generated here and printed once.

    python scripts/users.py demo                         alex, dana and rita
    python scripts/users.py add USERNAME ROLE "Name"     one account
"""
import secrets
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eqt import auth  # noqa: E402

DEMO = [("alex", "Alex", "analyst"), ("dana", "Dana", "manager"), ("rita", "Rita", "reviewer")]


def create(username: str, name: str, role: str) -> None:
    password = secrets.token_urlsafe(12)
    try:
        auth.add_user(username, name, role, password)
    except sqlite3.IntegrityError:
        print(f"{username}: already exists, unchanged")
        return
    print(f"{username:8} {auth.ROLES[role]:22} password: {password}")


def main() -> None:
    args = sys.argv[1:]
    if args == ["demo"]:
        for row in DEMO:
            create(*row)
    elif len(args) == 4 and args[0] == "add" and args[2] in auth.ROLES:
        create(args[1], args[3], args[2])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
