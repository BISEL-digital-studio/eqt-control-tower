"""Local accounts, server-side sessions and one gate every request passes through.

The gate denies by default: without a session only the sign-in page is served, and a
write needs a route listed in `allowed`. The actor on a write is taken from the session;
whatever name the browser sends is replaced.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from eqt.config import ROOT

ROLES = dict(analyst="Quality Analyst", manager="Operations Manager", operator="Quality Operator",
             reviewer="Independent Reviewer", admin="Administrator")
IDLE, LIFETIME, ATTEMPTS, LOCKED = 30 * 60, 8 * 3600, 5, 15 * 60
PUBLIC = {"/login.html", "/login.js", "/app.css", "/api/auth/login"}
_user: ContextVar[dict | None] = ContextVar("eqt_user", default=None)

DDL = (
    "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, "
    "name TEXT UNIQUE NOT NULL, role TEXT NOT NULL, password TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, "
    "failures INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, "
    "expires REAL NOT NULL, seen REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, at REAL NOT NULL, user_id INTEGER, "
    "action TEXT NOT NULL, detail TEXT NOT NULL)",
)


def path() -> Path:
    return ROOT / Path(os.getenv("EQT_AUTH_DIR", "data/auth")) / "auth.sqlite3"


@contextmanager
def database():
    db = path()
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        os.chmod(db, 0o600)
        with con:
            for statement in DDL:
                con.execute(statement)
            yield con
    finally:
        con.close()


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def _matches(password: str, stored: str) -> bool:
    salt, digest = stored.split(":")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)


_DUMMY = hash_password(secrets.token_hex(8))  # unknown users cost the same time as known ones


def add_user(username: str, name: str, role: str, password: str) -> None:
    if role not in ROLES:
        raise ValueError(f"Unknown role. Use one of: {', '.join(ROLES)}")
    if len(password) < 10:
        raise ValueError("Use a password of at least 10 characters.")
    with database() as con:
        con.execute("INSERT INTO users(username, name, role, password) VALUES (?,?,?,?)",
                    (username.strip().lower(), name.strip(), role, hash_password(password)))


def _public(row) -> dict:
    return dict(id=row["id"], username=row["username"], name=row["name"], role=row["role"],
                title=ROLES[row["role"]], actor=f"{row['name']} ({ROLES[row['role']]})")


def login(username: str, password: str) -> tuple[str, dict] | None:
    now = time.time()
    with database() as con:
        row = con.execute("SELECT * FROM users WHERE username=?", (username.strip().lower(),)).fetchone()
        good = _matches(password, row["password"] if row else _DUMMY)
        if not row or not row["active"] or row["locked_until"] > now or not good:
            if row:
                failures = row["failures"] + 1
                con.execute("UPDATE users SET failures=?, locked_until=? WHERE id=?",
                            (failures % ATTEMPTS, now + LOCKED if failures >= ATTEMPTS else row["locked_until"],
                             row["id"]))
            con.execute("INSERT INTO events(at, user_id, action, detail) VALUES (?,?,?,?)",
                        (now, row["id"] if row else None, "sign-in refused", ""))
            return None
        token = secrets.token_urlsafe(32)
        con.execute("UPDATE users SET failures=0, locked_until=0 WHERE id=?", (row["id"],))
        con.execute("INSERT INTO sessions(token, user_id, expires, seen) VALUES (?,?,?,?)",
                    (_digest(token), row["id"], now + LIFETIME, now))
        con.execute("INSERT INTO events(at, user_id, action, detail) VALUES (?,?,?,?)",
                    (now, row["id"], "signed in", ""))
        return token, _public(row)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def session(token: str) -> dict | None:
    if not token:
        return None
    now = time.time()
    with database() as con:
        row = con.execute("SELECT u.*, s.seen, s.expires FROM sessions s JOIN users u ON u.id=s.user_id "
                          "WHERE s.token=? AND s.revoked=0 AND u.active=1", (_digest(token),)).fetchone()
        if not row or row["expires"] < now or row["seen"] + IDLE < now:
            return None
        con.execute("UPDATE sessions SET seen=? WHERE token=?", (now, _digest(token)))
        return _public(row)


def logout(token: str) -> None:
    with database() as con:
        con.execute("UPDATE sessions SET revoked=1 WHERE token=?", (_digest(token),))


def current() -> dict | None:
    return _user.get()


def current_id() -> int | None:
    user = _user.get()
    return user["id"] if user else None


# --- permissions

PLAN = dict(edit_plan=("analyst",), add=("analyst",), edit=("analyst",), submit=("analyst",),
            reopen=("analyst",), approve=("manager",), reject=("manager",),
            start=("analyst", "operator"), block=("analyst", "operator"), resume=("analyst", "operator"),
            report=("analyst", "operator"), evidence=("analyst", "operator"),
            review=("reviewer",), verify=("reviewer",), fail=("reviewer",),
            escalate=("analyst", "manager"), cancel=("manager",))
TALK = dict(approve=("manager",), reject=("manager",), review=("manager",), verify=("reviewer",),
            deliver=("analyst", "operator"))
# (method, path, field that carries the actor, roles or a table keyed by the body's action)
ROUTES = [
    ("POST", r"/api/walkthrough", None, ("analyst", "manager")),
    ("DELETE", r"/api/walkthrough", None, ("manager", "admin")),
    ("POST", r"/api/cases/[^/]+/decision", "by", ("manager",)),
    ("POST", r"/api/cases/[^/]+/reply", "by", ("analyst",)),
    ("POST", r"/api/cases/[^/]+/notes", "by", ("analyst", "manager", "operator", "reviewer")),
    ("POST", r"/api/health/[^/]+/case", None, ("analyst",)),
    ("POST", r"/api/plans", "actor", ("analyst",)),
    ("POST", r"/api/plans/[^/]+/commands", "actor", PLAN),
    ("POST", r"/api/operations", "actor", TALK),
    ("POST", r"/api/outcomes/specs", "actor", ("analyst",)),
    ("POST", r"/api/outcomes/[^/]+/(evaluate|followup)", "actor", ("analyst",)),
    ("POST", r"/api/integrations/zendesk/(test|sync)", "by", ("analyst", "manager", "admin")),
    ("POST", r"/api/integrations/zendesk/followup", "by", ("analyst",)),
]


def allowed(role: str, roles, action: str = "") -> bool:
    if isinstance(roles, dict):
        roles = roles.get(action, ("analyst",) if roles is TALK else ())
    return role in roles


# --- the gate

def cookie_name(host: str) -> str:
    """Cookies ignore ports, so two local servers would overwrite each other's."""
    return "eqt_session_" + (re.sub(r"\D", "", host.rpartition(":")[2]) if ":" in host else "web")


class Gate:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        url, method, host = scope["path"], scope["method"], request.headers.get("host", "")
        writing = method not in ("GET", "HEAD", "OPTIONS")
        origin = request.headers.get("origin")
        if writing and origin and urlsplit(origin).netloc != host:
            return await _refuse(403, "Cross-site request refused.")(scope, receive, send)
        if url in PUBLIC:
            return await self.app(scope, receive, send)
        user = session(request.cookies.get(cookie_name(host), ""))
        if not user:
            page = not writing and not url.startswith("/api/")
            response = RedirectResponse("/login.html", 303) if page else _refuse(401, "Sign in first.")
            return await response(scope, receive, send)
        if writing and url != "/api/auth/logout":
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if not message.get("more_body") or len(body) > 200_000:
                    break
            try:
                data = json.loads(body) if body else {}
            except ValueError:
                data = None
            if not isinstance(data, dict) or len(body) > 200_000:
                return await _refuse(422, "The request body is not a JSON object.")(scope, receive, send)
            rule = next((r for r in ROUTES if r[0] == method and re.fullmatch(r[1], url)), None)
            action = data.get("action") if isinstance(data.get("action"), str) else ""
            if not rule or not allowed(user["role"], rule[3], action):
                with database() as con:
                    con.execute("INSERT INTO events(at, user_id, action, detail) VALUES (?,?,?,?)",
                                (time.time(), user["id"], "refused", f"{method} {url} {action}"[:200]))
                return await _refuse(403, f"A {user['title']} is not permitted to do this.")(scope, receive, send)
            if rule[2]:
                data[rule[2]] = user["actor"]
            raw = json.dumps(data).encode()
            headers = [(k, v) for k, v in scope["headers"] if k not in (b"content-length", b"transfer-encoding")]
            scope = dict(scope, headers=headers + [(b"content-length", str(len(raw)).encode())])
            sent = False

            async def receive_again(original=receive):
                nonlocal sent
                if sent:
                    return await original()
                sent = True
                return {"type": "http.request", "body": raw, "more_body": False}

            receive = receive_again
        token = _user.set(user)
        try:
            await self.app(scope, receive, send)
        finally:
            _user.reset(token)


def _refuse(code: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=code, headers={"Cache-Control": "no-store"})


router = APIRouter(prefix="/api/auth")


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)


@router.post("/login")
def sign_in(body: Credentials, request: Request, response: Response):
    result = login(body.username, body.password)
    if not result:
        return _refuse(401, "Wrong username or password, or the account is locked for 15 minutes.")
    token, user = result
    response.set_cookie(cookie_name(request.headers.get("host", "")), token, max_age=LIFETIME,
                        httponly=True, samesite="strict", secure=request.url.scheme == "https", path="/")
    return user


@router.post("/logout")
def sign_out(request: Request, response: Response):
    name = cookie_name(request.headers.get("host", ""))
    logout(request.cookies.get(name, ""))
    response.delete_cookie(name, path="/")
    return {"signed_out": True}


@router.get("/me")
def me():
    return current()
