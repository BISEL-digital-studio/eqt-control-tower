"""CP10: the Zendesk connector, against a local stand-in that speaks the documented shapes.

The stand-in exists only here. The client under test makes real HTTP requests to it.
"""
import json
import sqlite3
import threading
import time
from dataclasses import replace
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from eqt.api import integrations
from eqt.integrations import mapping, store, sync, zendesk
from eqt.integrations.zendesk import Client, Config, ZendeskError

from tests.test_outcomes import CASE, HELD, client  # noqa: F401

CFG = Config("acme", "eqt", "s3cret-value", "test")
ORDER, ORDER_DEAL = "O-0A34B4B172", "D-333043E2"


def ticket(number, text="", **extra):
    return {"id": number, "created_at": "2026-12-01T10:00:00Z", "updated_at": "2026-12-01T10:00:00Z",
            "status": "open", "subject": text or f"About {HELD[0]}", "description": "", "tags": [],
            "custom_fields": [], "external_id": None, "via": {"channel": "email"}, **extra}


class Stub(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.tickets, self.page_size = [], 100
        self.script = []  # (path prefix, status, body, headers, delay) used once each, in order
        self.seen, self.tokens = [], 0
        self.url = f"http://127.0.0.1:{self.server_port}"

    def fail(self, path, status, body=b"", headers=None, delay=0, times=1):
        self.script += [(path, status, body, headers or {}, delay)] * times


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, headers=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass  # the client gave up, as in the timeout test

    def handle_any(self):
        stub, url = self.server, urlsplit(self.path)
        sent = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        stub.seen.append((self.command, url.path, parse_qs(url.query), sent, self.headers.get("Authorization")))
        for index, (path, status, body, headers, delay) in enumerate(stub.script):
            if url.path.startswith(path):
                del stub.script[index]
                time.sleep(delay)
                return self.reply(status, body, headers)
        if url.path == "/oauth/tokens":
            form = parse_qs(sent)
            if form.get("client_secret") != [CFG.client_secret]:
                return self.reply(401, {"error": "invalid_client"})
            stub.tokens += 1
            return self.reply(200, {"access_token": f"tok{stub.tokens}", "token_type": "bearer", "expires_in": 1800})
        if self.headers.get("Authorization") != f"Bearer tok{stub.tokens}":
            return self.reply(401, {"error": "invalid_token"})
        if url.path == "/api/v2/incremental/tickets/cursor":
            query = parse_qs(url.query)
            at = int(query["cursor"][0][1:]) if "cursor" in query else 0
            page = stub.tickets[at:at + stub.page_size]
            after = at + len(page)
            return self.reply(200, {"tickets": page, "end_of_stream": after >= len(stub.tickets),
                                    "after_cursor": f"c{after}"})
        if url.path == "/api/v2/tickets" and self.command == "GET":
            wanted = parse_qs(url.query).get("external_id", [""])[0]
            return self.reply(200, {"tickets": [t for t in stub.tickets if t["external_id"] == wanted]})
        if url.path == "/api/v2/tickets":
            new = json.loads(sent)["ticket"]
            made = ticket(len(stub.tickets) + 1, new["subject"], description=new["comment"]["body"],
                          tags=new["tags"], external_id=new["external_id"], status="new")
            stub.tickets.append(made)
            return self.reply(201, {"ticket": made})
        return self.reply(404, {})

    do_GET = do_POST = handle_any


@pytest.fixture
def stub():
    server = Stub()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def waits():
    return []


@pytest.fixture
def connect(stub, waits):
    return lambda cfg=CFG, **kw: Client(cfg, base=stub.url, sleep=waits.append, **kw)


@pytest.fixture(scope="module")
def known():
    return mapping.reference()


def records():
    with store.transaction() as con:
        return {r["ticket_id"]: r for r in store.current(con, CFG.account)}


# --- configuration and authentication

def test_project_dotenv_after_startup(client, tmp_path, monkeypatch, caplog, capsys):
    monkeypatch.chdir(tmp_path)
    url = "/api/integrations/zendesk"
    assert client.get(url).json()["state"] == "not_configured"
    secret = "dummy-private-marker"
    identifier = "dummy-id-marker"
    zendesk.ENV_FILE.write_text(
        f"EQT_ZENDESK_SUBDOMAIN=example\nEQT_ZENDESK_CLIENT_ID={identifier}\n"
        f"EQT_ZENDESK_CLIENT_SECRET={secret}\nEQT_ZENDESK_MODE=test\n")
    response = client.get(url)
    assert response.json()["configured"] and response.json()["missing"] == []
    assert response.json()["state"] == "not_tested"
    captured = capsys.readouterr()
    for marker in (secret, identifier):
        assert marker not in response.text + caplog.text + captured.out + captured.err + repr(zendesk.config())
    zendesk.ENV_FILE.write_text("")
    assert client.get(url).json()["missing"] == list(zendesk.REQUIRED)



def test_nothing_is_called_without_complete_settings(monkeypatch):
    assert zendesk.config().missing == list(zendesk.REQUIRED)
    monkeypatch.setenv("EQT_ZENDESK_SUBDOMAIN", "https://evil.example")
    monkeypatch.setenv("EQT_ZENDESK_CLIENT_ID", "a")
    monkeypatch.setenv("EQT_ZENDESK_CLIENT_SECRET", "topsecret")
    monkeypatch.setenv("EQT_ZENDESK_MODE", "demo")
    cfg = zendesk.config()
    assert not cfg.configured and len(cfg.problems) == 2 and not cfg.account
    assert "topsecret" not in repr(cfg)
    with pytest.raises(ZendeskError) as err:
        Client(cfg)
    assert err.value.kind == "unconfigured"
    assert Client(CFG).base == "https://acme.zendesk.com"


def test_signs_in_with_read_only_client_credentials(stub, connect):
    connect().export_page(start_time=1)
    (method, path, _, form, _), (_, _, query, _, authorization) = stub.seen
    assert (method, path) == ("POST", "/oauth/tokens")
    assert parse_qs(form) == dict(grant_type=["client_credentials"], client_id=["eqt"],
                                  client_secret=[CFG.client_secret], scope=["tickets:read"])
    assert authorization == "Bearer tok1" and query["start_time"] == ["1"]


@pytest.mark.parametrize("status,kind", [(401, "bad_credentials"), (400, "bad_credentials")])
def test_wrong_secret_is_reported_without_showing_it(connect, status, kind, stub):
    stub.fail("/oauth/tokens", status, {"error": "x", "echo": CFG.client_secret})
    with pytest.raises(ZendeskError) as err:
        connect().authenticate()
    assert err.value.kind == kind and CFG.client_secret not in str(err.value)
    assert len(stub.seen) == 1


def test_expired_token_is_renewed_once(stub, connect):
    api = connect()
    api.authenticate()
    stub.fail("/api/v2/incremental", 401)
    assert api.export_page(start_time=1)["end_of_stream"]
    assert stub.tokens == 2
    stub.fail("/api/v2/incremental", 401, times=2)
    with pytest.raises(ZendeskError) as err:
        api.export_page(start_time=1)
    assert err.value.kind == "unauthorized"


def test_no_admin_or_scope_is_not_retried(stub, connect, waits):
    stub.fail("/api/v2/incremental", 403)
    with pytest.raises(ZendeskError) as err:
        connect().export_page(start_time=1)
    assert err.value.kind == "forbidden" and not waits


def test_redirects_are_not_followed_with_the_token(stub, connect):
    stub.fail("/api/v2/incremental", 302, headers={"Location": f"{stub.url}/elsewhere"})
    with pytest.raises(ZendeskError):
        connect().export_page(start_time=1)
    assert not any(path == "/elsewhere" for _, path, *_ in stub.seen)


# --- rate limits, timeouts, unavailable and invalid answers

def test_rate_limit_waits_as_told_then_succeeds(stub, connect, waits):
    stub.fail("/api/v2/incremental", 429, headers={"Retry-After": "7"})
    api = connect()
    assert api.export_page(start_time=1)["end_of_stream"]
    assert waits == [7] and api.retries == 1


def test_long_or_persistent_rate_limit_gives_up(stub, connect, waits):
    stub.fail("/api/v2/incremental", 429, headers={"Retry-After": "600"})
    with pytest.raises(ZendeskError) as err:
        connect().export_page(start_time=1)
    assert err.value.kind == "rate_limited" and "600" in str(err.value) and not waits
    stub.fail("/api/v2/incremental", 429, headers={"Retry-After": "1"}, times=4)
    with pytest.raises(ZendeskError):
        connect().export_page(start_time=1)
    assert waits == [1, 1, 1]


def test_server_errors_back_off(stub, connect, waits):
    stub.fail("/api/v2/incremental", 503, times=2)
    assert connect().export_page(start_time=1)["end_of_stream"]
    assert waits == [1, 2]


def test_timeout_is_retried_then_reported(stub, connect, waits):
    connect_fast = connect(timeout=0.2, attempts=2)
    connect_fast.authenticate()
    stub.fail("/api/v2/incremental", 200, {}, delay=0.6, times=2)
    with pytest.raises(ZendeskError) as err:
        connect_fast.export_page(start_time=1)
    assert err.value.kind == "timeout" and waits == [1]


def test_a_create_is_never_repeated(stub, connect, waits):
    stub.fail("/api/v2/tickets", 503)
    with pytest.raises(ZendeskError):
        connect().request("POST", "/api/v2/tickets", body={"ticket": {}})
    assert not waits and sum(p == "/api/v2/tickets" for _, p, *_ in stub.seen) == 1


@pytest.mark.parametrize("body", [b"<html>", b"[]", {"tickets": {}}, {"tickets": [], "end_of_stream": "yes"},
                                  {"tickets": [], "end_of_stream": False, "after_cursor": None}])
def test_unexpected_answers_are_refused(stub, connect, body):
    stub.fail("/api/v2/incremental", 200, body)
    with pytest.raises(ZendeskError) as err:
        connect().export_page(start_time=1)
    assert err.value.kind == "invalid_response"


# --- validation and mapping

def outcome(known, value, cfg=CFG):
    return mapping.normalise(value, cfg, known)


def test_maps_deals_orders_tags_and_custom_fields(known):
    text = outcome(known, ticket(1, f"Refund for {HELD[0].lower()}"))
    assert (text["outcome"], text["deal_ids"], text["matched_by"]) == ("mapped", [HELD[0]], ["subject"])
    assert text["merchant_id"] == "M-928E726A" and text["mentions_refund"]
    assert text["url"] == "https://acme.zendesk.com/agent/tickets/1"
    tagged = outcome(known, ticket(2, "Help", tags=[f"deal_{HELD[1].lower()}", "eqt_synthetic"]))
    assert tagged["deal_ids"] == [HELD[1]] and tagged["matched_by"] == ["tag"] and tagged["synthetic"]
    order = outcome(known, ticket(3, f"Order {ORDER}"))
    assert order["deal_ids"] == [ORDER_DEAL] and order["order_ids"] == [ORDER]
    field = outcome(known, ticket(4, "Help", custom_fields=[{"id": 77, "value": HELD[2]}]), replace(CFG, deal_field="77"))
    assert field["deal_ids"] == [HELD[2]] and field["matched_by"] == ["custom field"]
    ignored = outcome(known, ticket(5, "Help", custom_fields=[{"id": 77, "value": HELD[2]}]))
    assert ignored["outcome"] == "unmatched"


@pytest.mark.parametrize("change,result,words", [
    (dict(subject="Hello"), "unmatched", "No EQT deal"),
    (dict(subject="About D-00000000"), "unmatched", "not in the EQT data"),
    (dict(subject=f"{ORDER} and {HELD[0]}"), "rejected", "Conflicting"),
    (dict(subject=f"{HELD[0]} and {ORDER_DEAL} of M-00000000"), "rejected", "Conflicting"),
    (dict(created_at=None), "rejected", "created_at"),
    (dict(updated_at="yesterday"), "rejected", "updated_at"),
    (dict(status=None), "rejected", "status"),
    (dict(status="weird"), "rejected", "Unknown ticket status"),
    (dict(status="deleted"), "removed", "Deleted"),
    (dict(id=None), "rejected", "no ticket ID"),
])
def test_says_why_a_ticket_is_not_used(known, change, result, words):
    out = outcome(known, {**ticket(1), **change})
    assert out["outcome"] == result and words in out["reason"]
    assert "subject" not in out  # nothing of the content is kept


def test_personal_details_are_not_kept(known):
    out = outcome(known, ticket(1, f"{HELD[0]} ana@example.com +34 612 345 678",
                                description="My card is 4111 1111 1111 1111", requester_id=5))
    assert out["subject"] == f"{HELD[0]} [email] [number]"
    assert not {"description", "requester_id"} & set(out)
    assert "4111" not in json.dumps(out)


# --- synchronisation, duplicates and history

def test_repeated_syncs_do_not_duplicate(stub, connect):
    stub.tickets = [ticket(1), ticket(2, "Hello"), ticket(3, created_at=None)]
    first = sync.run(connect(), "Alex")
    assert (first["status"], first["fetched"], first["new"], first["matched"], first["unmatched"],
            first["rejected"]) == ("ok", 3, 3, 1, 1, 1)
    again = sync.run(connect(), "Alex")
    assert again["fetched"] == 0  # the saved cursor is used
    assert stub.seen[-1][2]["cursor"] == ["c3"]
    stub.tickets += [ticket(1)]  # the same version sent twice
    stub.tickets += [ticket(1, status="solved", updated_at="2026-12-02T00:00:00Z")]
    stub.tickets += [ticket(1, updated_at="2026-11-01T00:00:00Z")]  # older than what is held
    third = sync.run(connect(), "Alex")
    assert (third["fetched"], third["new"], third["updated"], third["unchanged"]) == (3, 0, 1, 2)
    assert records()[1]["status"] == "solved" and len(records()) == 3
    with store.transaction() as con:
        assert con.execute("SELECT count(*) FROM tickets WHERE ticket_id=1").fetchone()[0] == 2
        assert len(store.runs(con, CFG.account)) == 3


def test_deleted_and_reassigned_tickets_leave_the_evidence(stub, connect):
    stub.tickets = [ticket(1), ticket(2)]
    sync.run(connect(), "Alex")
    stub.tickets += [ticket(1, status="deleted", updated_at="2026-12-02T00:00:00Z"),
                     ticket(2, "No reference now", updated_at="2026-12-02T00:00:00Z")]
    sync.run(connect(), "Alex")
    assert [r["outcome"] for r in records().values()] == ["unmatched", "removed"]


def test_history_cannot_be_rewritten(stub, connect):
    stub.tickets = [ticket(1)]
    sync.run(connect(), "Alex")
    for statement in ("UPDATE tickets SET record='{}'", "DELETE FROM audit", "DELETE FROM runs"):
        with pytest.raises(sqlite3.DatabaseError), store.transaction(write=True) as con:
            con.execute(statement)


def test_failure_midway_keeps_saved_pages_and_resumes(stub, connect):
    stub.tickets, stub.page_size = [ticket(1), ticket(2), ticket(3)], 2
    api = connect()
    original = api.export_page

    def second_fails(**kw):
        if kw.get("cursor"):
            raise ZendeskError("server_error", "Zendesk is unavailable (HTTP 500).")
        return original(**kw)

    api.export_page = second_fails
    broken = sync.run(api, "Alex")
    assert (broken["status"], broken["fetched"], broken["pages"]) == ("partial", 2, 1)
    assert "500" in broken["error"] and sorted(records()) == [1, 2]
    resumed = sync.run(connect(), "Alex")
    assert (resumed["status"], resumed["new"], resumed["unchanged"]) == ("ok", 1, 0)


def test_first_request_failing_is_recorded_as_failed(stub, connect):
    stub.fail("/oauth/tokens", 401)
    assert sync.run(connect(), "Alex")["status"] == "failed"
    with store.transaction() as con:
        assert store.trail(con, CFG.account)[0]["ok"] == 0 and not store.cursor(con, CFG.account)


def test_page_limit_stops_and_says_more_are_waiting(stub, connect, monkeypatch):
    monkeypatch.setattr(sync, "MAX_PAGES", 2)
    stub.tickets, stub.page_size = [ticket(n) for n in range(1, 8)], 2
    run = sync.run(connect(), "Alex")
    assert (run["status"], run["more"], run["new"]) == ("partial", True, 4)
    assert sync.run(connect(), "Alex")["new"] == 3


def test_one_sync_at_a_time(connect):
    with sync.LOCK, pytest.raises(sync.Busy):
        sync.run(connect(), "Alex")


def test_another_account_never_sees_these_records(stub, connect):
    stub.tickets = [ticket(1)]
    sync.run(connect(), "Alex")
    with store.transaction() as con:
        assert not store.current(con, replace(CFG, mode="live").account)


# --- through the application

@pytest.fixture
def connected(client, stub, monkeypatch, waits):
    for name, value in zip(zendesk.REQUIRED, ("acme", "eqt", CFG.client_secret, "test")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(integrations, "Client", partial(Client, base=stub.url, sleep=waits.append))
    return client


def case_file(api):
    return api.get(f"/api/cases/{CASE}/file").json()


def test_unconfigured_is_said_plainly_and_nothing_is_written(client, tmp_path):
    state = client.get("/api/integrations/zendesk").json()
    assert state["state"] == "not_configured" and state["mode"] == "" and state["tickets"] == []
    assert client.post("/api/integrations/zendesk/sync", json={"by": "Alex"}).status_code == 409
    assert case_file(client)["helpdesk"]["configured"] is False
    assert not store.path().exists()


def test_from_ticket_to_case_to_draft_task(connected, stub):
    assert connected.get("/api/integrations/zendesk").json()["state"] == "not_tested"
    checked = connected.post("/api/integrations/zendesk/test", json={"by": "Alex"}).json()
    assert checked["result"]["ok"] and checked["status"]["state"] == "connected"
    stub.tickets = [ticket(1, tags=["eqt_synthetic"]), ticket(2, f"{HELD[1]}", status="solved"), ticket(3, "Hello")]
    synced = connected.post("/api/integrations/zendesk/sync", json={"by": "Alex"}).json()
    assert synced["result"]["new"] == 3 and synced["status"]["synthetic"] == 1
    assert CFG.client_secret not in json.dumps(synced) and "tok" not in json.dumps(synced["status"]["audit"])

    assert connected.post("/api/walkthrough", json={"simulated": True}).is_success
    assert connected.post(f"/api/cases/{CASE}/decision", json={"approve": True, "by": "Dana"}).is_success
    assert connected.post(f"/api/cases/{CASE}/reply", json={"simulated": True}).is_success
    before = case_file(connected)
    found = before["helpdesk"]
    assert [(d["deal_id"], d["group"], d["tickets"], d["unsolved"]) for d in found["deals"]] == [
        (HELD[0], "held", 1, 1), (HELD[1], "held", 1, 0)]
    assert found["to_follow_up"] == [1]

    after = connected.post("/api/integrations/zendesk/followup",
                           json={"case_id": CASE, "by": "Alex (Quality Analyst)"}).json()
    assert after["helpdesk"]["to_follow_up"] == []
    assert after["helpdesk"]["tickets"][-1]["followup"] == "draft"
    plan = connected.get("/api/plans", params=dict(source="walkthrough", case_id=CASE)).json()["plans"][0]
    task = plan["plan"]["tasks"][0]
    assert task["status"] == "draft" and task["priority"] == "P2" and task["owner"] != before["case"]["action"]["owner"]
    assert "#1" in task["title"] and "test mode" in task["description"]
    # The follow-up is not mistaken for the correction, and the guided case is unchanged.
    for key in ("stages", "next", "steps", "record"):
        assert after["journey"][key] == before["journey"][key], key
    assert any("Submit: Check customer tickets" in item["title"]
               for item in connected.get("/api/team").json()["items"])
    # Pressing again, or syncing again, raises nothing new.
    again = connected.post("/api/integrations/zendesk/followup", json={"case_id": CASE, "by": "Alex"})
    assert again.status_code == 409
    connected.post("/api/integrations/zendesk/sync", json={"by": "Alex"})
    assert case_file(connected)["helpdesk"]["to_follow_up"] == []
    # A cancelled task releases its tickets.
    command = dict(action="cancel", actor="Dana", reason="Wrong tickets.", task_id=task["id"],
                   version=plan["plan"]["version"], request_id="cancel-1")
    assert connected.post(f"/api/plans/{plan['plan']['id']}/commands", json=command).is_success
    assert case_file(connected)["helpdesk"]["to_follow_up"] == [1]


def test_failed_sync_is_visible_and_keeps_earlier_evidence(connected, stub):
    stub.tickets = [ticket(1)]
    connected.post("/api/integrations/zendesk/sync", json={"by": "Alex"})
    stub.fail("/oauth/tokens", 401)
    result = connected.post("/api/integrations/zendesk/sync", json={"by": "Alex"}).json()
    assert result["result"]["status"] == "failed" and result["status"]["state"] == "failing"
    found = case_file(connected)["helpdesk"]
    assert found["sync_error"] and found["synced_at"] and len(found["tickets"]) == 1


def test_a_platform_case_has_no_helpdesk_block(client):
    other = next(c["case_id"] for c in client.get("/api/cases").json() if "-M-" not in c["case_id"])
    assert client.get(f"/api/cases/{other}/file").json()["helpdesk"] is None


# --- the optional seed script, the only code that writes to Zendesk

def test_seeding_needs_confirmation_a_test_account_and_is_repeatable(stub, monkeypatch, capsys):
    from scripts import seed_zendesk_test_tickets as seed

    for name, value in zip(zendesk.REQUIRED, ("acme", "eqt", CFG.client_secret, "live")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(seed, "Client", partial(Client, base=stub.url))
    monkeypatch.setattr("sys.argv", ["seed", "--confirm"])
    with pytest.raises(SystemExit, match="Refusing"):
        seed.main()
    monkeypatch.setenv("EQT_ZENDESK_MODE", "test")
    monkeypatch.setattr("sys.argv", ["seed"])
    seed.main()
    assert not stub.seen and "Nothing was sent" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["seed", "--confirm"])
    seed.main()
    seed.main()
    assert len(stub.tickets) == len(seed.TICKETS) == 5
    assert parse_qs(stub.seen[0][3])["scope"] == ["tickets:read tickets:write"]
    result = sync.run(Client(zendesk.config(), base=stub.url), "Alex")
    assert (result["matched"], result["unmatched"], result["rejected"]) == (4, 1, 0)
    assert all(r["synthetic"] for r in records().values() if r["outcome"] == "mapped")
