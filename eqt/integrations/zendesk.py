"""Zendesk Support over its public API, with the standard library only.

Authentication is the OAuth client credentials grant (API tokens are being retired).
This module reads tickets. It keeps nothing on disk and never logs a secret.

Official references:
  https://developer.zendesk.com/documentation/authentication/oauth-migration/
  https://developer.zendesk.com/api-reference/ticketing/ticket-management/incremental_exports/
"""
from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from eqt.config import ROOT, dotenv_values

ENV_FILE = ROOT / ".env"
SCOPE = "tickets:read"
SUBDOMAIN = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
REQUIRED = ("EQT_ZENDESK_SUBDOMAIN", "EQT_ZENDESK_CLIENT_ID", "EQT_ZENDESK_CLIENT_SECRET", "EQT_ZENDESK_MODE")
MODES = ("test", "live")
MAX_BYTES = 30_000_000
MAX_WAIT = 65  # the longest Retry-After worth waiting for inside one request


class ZendeskError(Exception):
    """`kind` is stable for code and tests; the message is safe to show to a person."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Config:
    subdomain: str = ""
    client_id: str = field(default="", repr=False)
    client_secret: str = field(default="", repr=False)
    mode: str = ""  # declared by whoever holds the credentials: test or live
    deal_field: str = ""  # optional Zendesk custom field IDs that carry EQT references
    order_field: str = ""
    lookback_days: int = 90

    @property
    def missing(self) -> list[str]:
        have = dict(zip(REQUIRED, (self.subdomain, self.client_id, self.client_secret, self.mode)))
        return [name for name, value in have.items() if not value]

    @property
    def problems(self) -> list[str]:
        out = []
        if self.subdomain and not SUBDOMAIN.fullmatch(self.subdomain):
            out.append("EQT_ZENDESK_SUBDOMAIN must be the name before .zendesk.com, not a URL.")
        if self.mode and self.mode not in MODES:
            out.append("EQT_ZENDESK_MODE must be test or live.")
        return out

    @property
    def configured(self) -> bool:
        return not self.missing and not self.problems

    @property
    def account(self) -> str:
        """Records of one account and mode are never shown as another's."""
        return f"{self.subdomain}:{self.mode}" if self.configured else ""


def config() -> Config:
    values = dotenv_values(ENV_FILE)

    def get(name: str) -> str:
        return os.environ.get(name, "").strip() or values.get(name, "").strip()

    days = get("EQT_ZENDESK_LOOKBACK_DAYS")
    return Config(get("EQT_ZENDESK_SUBDOMAIN").lower(), get("EQT_ZENDESK_CLIENT_ID"),
                  get("EQT_ZENDESK_CLIENT_SECRET"), get("EQT_ZENDESK_MODE").lower(),
                  get("EQT_ZENDESK_DEAL_FIELD"), get("EQT_ZENDESK_ORDER_FIELD"),
                  int(days) if days.isdigit() and int(days) else 90)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the Authorization header to wherever it points."""

    def redirect_request(self, *args):
        return None


class Client:
    def __init__(self, cfg: Config, *, base: str = "", scope: str = SCOPE, timeout: float = 15,
                 attempts: int = 4, sleep=time.sleep):
        if not cfg.configured:
            raise ZendeskError("unconfigured", "Zendesk is not configured.")
        # `base` exists for tests; settings cannot point the client at another host.
        self.cfg, self.base = cfg, base or f"https://{cfg.subdomain}.zendesk.com"
        self.scope, self.timeout, self.attempts, self.sleep = scope, timeout, attempts, sleep
        self.retries = 0
        self._token, self._expires = "", 0.0
        self._open = urllib.request.build_opener(_NoRedirect).open

    def authenticate(self) -> str:
        form = urllib.parse.urlencode(dict(
            grant_type="client_credentials", client_id=self.cfg.client_id,
            client_secret=self.cfg.client_secret, scope=self.scope)).encode()
        data = self._send("/oauth/tokens", form, {"Content-Type": "application/x-www-form-urlencoded"},
                          auth=True)
        token = data.get("access_token")
        if not isinstance(token, str) or not token or str(data.get("token_type", "")).lower() != "bearer":
            raise ZendeskError("invalid_response", "Zendesk answered the sign-in without a bearer token.")
        life = data.get("expires_in")
        self._token = token
        self._expires = time.monotonic() + (life - 30 if isinstance(life, int) and life > 60 else 300)
        return token

    def request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        data = json.dumps(body).encode() if body is not None else None
        for renewed in (False, True):
            if renewed or not self._token or time.monotonic() >= self._expires:
                self.authenticate()
            headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
            try:
                return self._send(path + query, data, headers, method=method)
            except ZendeskError as err:
                if err.kind != "unauthorized" or renewed:  # a token can be revoked early: renew once
                    raise
        raise AssertionError("unreachable")

    def export_page(self, *, cursor: str = "", start_time: int = 0, per_page: int = 500) -> dict:
        """One page of tickets changed since a time or a cursor."""
        params = {"cursor": cursor} if cursor else {"start_time": start_time}
        data = self.request("GET", "/api/v2/incremental/tickets/cursor", {**params, "per_page": per_page})
        tickets, end, after = data.get("tickets"), data.get("end_of_stream"), data.get("after_cursor")
        if (not isinstance(tickets, list) or not isinstance(end, bool)
                or not (after is None or isinstance(after, str)) or (not end and not after)):
            raise ZendeskError("invalid_response", "Zendesk returned a ticket page in an unexpected shape.")
        return dict(tickets=tickets, end_of_stream=end, after_cursor=after or "")

    def _send(self, path: str, data: bytes | None, headers: dict, *, method: str = "", auth=False) -> dict:
        request = urllib.request.Request(self.base + path, data=data, method=method or ("POST" if data else "GET"),
                                         headers={**headers, "Accept": "application/json",
                                                  "User-Agent": "eqt-control-tower"})
        # A create is not repeated: if the answer is lost, the record may already exist.
        attempts = self.attempts if auth or request.method == "GET" else 1
        for attempt in range(1, attempts + 1):
            wait = 2 ** (attempt - 1)
            try:
                with self._open(request, timeout=self.timeout) as response:
                    raw = response.read(MAX_BYTES + 1)
                break
            except urllib.error.HTTPError as err:
                code, after = err.code, (err.headers.get("Retry-After") or "").strip()
                err.close()
                if code == 429:
                    wait = int(after) if after.isdigit() else 60
                    failure = ZendeskError("rate_limited", f"Zendesk rate limit reached. Try again in {wait} seconds.")
                    if wait > MAX_WAIT:
                        raise failure from None
                elif code in (500, 502, 503, 504):
                    failure = ZendeskError("server_error", f"Zendesk is unavailable (HTTP {code}).")
                else:
                    raise self._refusal(code, auth) from None
            except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
                reason = getattr(err, "reason", err)
                if isinstance(reason, TimeoutError) or "timed out" in str(reason):
                    failure = ZendeskError("timeout", "Zendesk did not answer in time.")
                else:
                    failure = ZendeskError("unreachable", "Zendesk could not be reached. Check the subdomain "
                                                          "and the network.")
            if attempt == attempts:
                raise failure from None
            self.retries += 1
            self.sleep(wait)
        if len(raw) > MAX_BYTES:
            raise ZendeskError("invalid_response", "Zendesk returned more data than one page should hold.")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            raise ZendeskError("invalid_response", "Zendesk returned something that is not the expected JSON.")
        return parsed

    @staticmethod
    def _refusal(code: int, auth: bool) -> ZendeskError:
        if auth and code in (400, 401, 403):
            return ZendeskError("bad_credentials", "Zendesk rejected the client ID or secret, or the OAuth "
                                                   "client is not confidential.")
        if code == 401:
            return ZendeskError("unauthorized", "Zendesk no longer accepts the access token.")
        if code == 403:
            return ZendeskError("forbidden", "Zendesk refused access. The ticket export needs an admin's OAuth "
                                             "client and the tickets:read scope.")
        if code == 404:
            return ZendeskError("not_found", "No Zendesk account or endpoint was found for this subdomain.")
        return ZendeskError("request_failed", f"Zendesk refused the request (HTTP {code}).")
