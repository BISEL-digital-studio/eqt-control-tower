"""D6: replay, refresh, demo and reset may add to saved state, never remove or replace it."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import pytest
from fastapi.testclient import TestClient

from eqt import case as cli
from eqt import demo, run
from eqt.agents.llm import ReplayMiss
from eqt.api.main import app
from eqt.config import ROOT
from eqt.memory import store as memory
from eqt.quality import guard, store


@pytest.fixture
def state(tmp_path, monkeypatch):
    """Disposable state and run output. Nothing in the repository is written."""
    monkeypatch.setenv("EQT_STATE_DIR", str(tmp_path / "data"))
    for role in ("ORCHESTRATOR", "SPECIALIST"):
        monkeypatch.setenv(f"EQT_{role}_PROVIDER", "gemini")
        monkeypatch.setenv(f"EQT_{role}_MODEL", "")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "fixtures").symlink_to(run.ROOT / "tests" / "fixtures")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    return tmp_path / "data"


def files(folder):
    return {str(p.relative_to(folder)): p.read_bytes()
            for name in ("state", "outbox", "memory")
            for p in sorted((folder / name).rglob("*")) if p.is_file()}


def backups(state):
    return sorted((state / "backups").glob("*"))


def saved():
    return {c.case_id: c for c in store.load()}


def opened():
    run.main(["--replay"])


def approved():
    opened()
    cli.main(["approve", demo.CASE_ID, "--by", "Tester"])


def remediated(state, monkeypatch):
    """A partially remediated case, built by the real loop."""
    opened()
    cli.main(["approve", demo.CASE_ID, "--by", "Tester"])
    cli.main(["reply", demo.CASE_ID, "--file", str(demo.REPLY), "--replay"])
    assert saved()[demo.CASE_ID].status == "partially_remediated"


def narrowed(monkeypatch, keep=lambda case_id: case_id == demo.CASE_ID):
    """Make the next run produce only some of the cases."""
    build = run.build
    monkeypatch.setattr(run, "build", lambda *a: [c for c in build(*a) if keep(c.case_id)])


def refused(state, call):
    before = files(state)
    runs = sorted((state.parent / "runs").glob("*"))
    with pytest.raises((RuntimeError, SystemExit)) as stopped:
        call()
    assert files(state) == before and sorted((state.parent / "runs").glob("*")) == runs
    return str(stopped.value)


# Ordinary replay.

def test_an_identical_replay_changes_nothing(state):
    opened()
    before = files(state)
    opened()
    assert files(state) == before and not backups(state)


def test_a_smaller_population_never_replaces_undecided_cases(state, monkeypatch):
    opened()
    narrowed(monkeypatch)
    assert "--replace-state" in refused(state, opened)


@pytest.mark.parametrize("prepare", ["approved", "remediated", "rejected"])
def test_replay_refuses_acted_on_cases_before_any_work(state, monkeypatch, prepare):
    if prepare == "approved":
        approved()
    elif prepare == "remediated":
        remediated(state, monkeypatch)
    else:
        opened()
        cli.main(["reject", demo.CASE_ID, "--by", "Tester"])

    def work(*_, **__):
        raise AssertionError("work started before the refusal")

    monkeypatch.setattr(run, "connect", work)
    assert demo.CASE_ID in refused(state, opened)


def test_an_unreadable_case_file_is_left_alone(state):
    opened()
    store.path().write_text("{not json")
    refused(state, opened)
    refused(state, lambda: run.main(["--replay", "--replace-state"]))


def test_dry_run_and_fixtures_never_save(state):
    approved()
    before = files(state)
    run.main(["--dry-run"])
    run.main(["--fixtures", "--dry-run"])
    assert files(state) == before


# The authorised refresh is additive.

def test_refresh_with_a_smaller_population_keeps_every_case(state, monkeypatch):
    opened()
    cli.main(["reject", demo.CASE_ID, "--by", "Tester"])
    before = files(state)
    narrowed(monkeypatch)
    run.main(["--replay", "--replace-state"])
    assert files(state) == before
    assert saved()[demo.CASE_ID].approval.decision == "rejected"


def test_refresh_adds_new_cases_and_keeps_saved_ones(state, monkeypatch):
    with monkeypatch.context() as m:
        narrowed(m)
        opened()
    cli.main(["reject", demo.CASE_ID, "--by", "Tester"])
    before = files(state)
    kept = saved()[demo.CASE_ID]
    run.main(["--replay", "--replace-state"])
    after = saved()
    assert len(after) > 1 and after[demo.CASE_ID] == kept
    assert all(c.approval.decision != "approved" for c in after.values())
    [copy] = backups(state)
    assert files(copy) == before


@pytest.mark.parametrize("prepare", [approved, None], ids=["approved", "remediated"])
def test_refresh_keeps_decisions_and_progress(state, monkeypatch, prepare):
    prepare() if prepare else remediated(state, monkeypatch)
    before = files(state)
    incoming = [c.model_copy(deep=True) for c in store.load()]
    for case in incoming:  # what a fresh run would produce for the same evidence
        case.status, case.history = "awaiting_approval", case.history[:1]
        case.approval.decision, case.approval.deal_ids = "pending", []
    assert guard.publish(incoming[:1], True) == []
    assert guard.publish(incoming, True) == []
    assert files(state) == before


def test_refresh_refuses_conflicting_evidence(state, monkeypatch):
    approved()
    build = run.build

    def changed(*args):
        cases = build(*args)
        next(c for c in cases if c.case_id == demo.CASE_ID).breach.value += 1
        return cases

    monkeypatch.setattr(run, "build", changed)
    monkeypatch.setattr(run.guard, "refuse_early", lambda *_: None)
    monkeypatch.setattr(memory, "read", lambda _: "")  # keep the replay cache reachable
    why = refused(state, lambda: run.main(["--replay", "--replace-state"]))
    assert "evidence" in why and demo.CASE_ID in why
    assert saved()[demo.CASE_ID].approval.decision == "approved"


def test_replay_after_a_message_was_sent_fails_without_writing(state):
    """Merchant memory changes the prompts, so the replay misses the cache."""
    approved()
    before = files(state)
    with pytest.raises(ReplayMiss):
        run.main(["--replay", "--replace-state"])
    assert files(state) == before and not backups(state)


@pytest.mark.parametrize("target", ["shutil.copytree", "os.replace"], ids=["backup", "persistence"])
def test_a_failed_backup_or_write_changes_nothing(state, monkeypatch, target):
    with monkeypatch.context() as m:
        narrowed(m)
        opened()
    cli.main(["reject", demo.CASE_ID, "--by", "Tester"])
    before = files(state)

    def fail(*_, **__):
        raise OSError("disk full")

    module, name = target.split(".")
    monkeypatch.setattr({"shutil": shutil, "os": os}[module], name, fail)
    with pytest.raises(OSError, match="disk full"):
        run.main(["--replay", "--replace-state"])
    assert files(state) == before
    assert sorted(p.name for p in store.path().parent.iterdir()) == ["cases.json"]


# Nothing can write a stale or smaller list, whoever calls it.

def test_save_never_removes_a_case_or_rewrites_history(state):
    opened()
    stale = store.load()
    refused(state, lambda: store.save(stale[:1]))
    cli.main(["approve", demo.CASE_ID, "--by", "Tester"])
    refused(state, lambda: store.save(stale))


# Independent processes.

def process(state, code):
    env = os.environ | {"EQT_STATE_DIR": str(state), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("ANTHROPIC_API_KEY", None)
    return subprocess.Popen([sys.executable, "-B", "-c", code], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def wait_for(path):
    for _ in range(600):
        if path.exists():
            return
        time.sleep(0.05)
    raise AssertionError(f"{path.name} never appeared")


SLOW = """
import time, pathlib
from eqt import case as cli
from eqt.quality import store
real = store.load
def slow():
    cases = real()
    pathlib.Path({flag!r}).write_text("read")
    time.sleep(2)
    return cases
store.load = slow
cli.main(["approve", {case!r}, "--by", "First"])
"""


def test_two_processes_approving_keep_both_approvals(state):
    opened()
    first, second = [c.case_id for c in store.load() if c.approval.decision == "pending"][:2]
    flag = state.parent / "read"
    slow = process(state, SLOW.format(flag=str(flag), case=first))
    wait_for(flag)
    fast = process(state, "from eqt import case\n"
                          f"case.main(['approve', {second!r}, '--by', 'Second'])")
    for p in (slow, fast):
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
    after = saved()
    assert after[first].approval.by == "First" and after[second].approval.by == "Second"


def test_an_approval_made_while_a_run_works_is_kept(state, monkeypatch):
    opened()
    build = run.build

    def approve_elsewhere(*args):
        p = process(state, "from eqt import case\n"
                           f"case.main(['approve', {demo.CASE_ID!r}, '--by', 'Elsewhere'])")
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
        return build(*args)

    monkeypatch.setattr(run, "build", approve_elsewhere)
    with pytest.raises((RuntimeError, SystemExit)):
        opened()
    assert saved()[demo.CASE_ID].approval.by == "Elsewhere"


INITIALISE = """
import json, pathlib, time
from eqt.quality import guard
from eqt.quality.case import QualityCase
rows = json.loads(pathlib.Path({source!r}).read_text())
while not pathlib.Path({go!r}).exists():
    time.sleep(0.01)
try:
    guard.publish([QualityCase.model_validate(r) for r in rows], False)
    print("saved")
except RuntimeError:
    print("refused")
"""


def test_simultaneous_initialisation_has_one_winner(state):
    opened()
    rows = json.loads(store.path().read_text())
    empty, go = state.parent / "empty", state.parent / "go"
    workers, sources = [], []
    for n in range(4):
        source = state.parent / f"in{n}.json"
        source.write_text(json.dumps(rows[n:n + 2]))
        sources.append(rows[n:n + 2])
        workers.append(process(empty, INITIALISE.format(source=str(source), go=str(go))))
    time.sleep(3)
    go.write_text("go")
    said = [p.communicate(timeout=60)[0].strip() for p in workers]
    assert sorted(said) == ["refused"] * 3 + ["saved"]
    assert json.loads((empty / "state" / "cases.json").read_text()) == sources[said.index("saved")]


# Demo and reset.

def test_demo_never_touches_operational_state(state, monkeypatch):
    remediated(state, monkeypatch)
    before = files(state)
    result = demo.main(["--replay"])
    assert result["status"] == "partially_remediated"
    assert files(state) == before and os.environ["EQT_STATE_DIR"] == str(state)


@pytest.mark.parametrize("prepare", [opened, approved], ids=["undecided", "approved"])
def test_reset_refuses_every_saved_case(state, prepare):
    prepare()
    assert demo.CASE_ID in refused(state, lambda: cli.main(["reset"]))


def test_reset_has_no_override(state):
    opened()
    refused(state, lambda: cli.main(["reset", "--replace-state"]))


def test_reset_refuses_sent_mail_without_a_case_file(state):
    approved()
    store.path().unlink()
    refused(state, lambda: cli.main(["reset"]))


def test_reset_of_empty_state_is_allowed(state):
    cli.main(["reset"])
    assert not (state / "state").exists()


# The web walkthrough can never reach operational state.

SHARED = ["same", "symlink", "dot-dot", "relative", "case-variant", "holds-operational",
          "inside-state", "state-linked-into-demo"]


def configure(layout, tmp_path, monkeypatch):
    """Point the walkthrough at, around or into the operational state. Returns that state."""
    ops = tmp_path / "data"
    monkeypatch.setenv("EQT_STATE_DIR", str(ops))
    web = ops
    if layout == "symlink":
        web = tmp_path / "alias" / "data"
        (tmp_path / "alias").symlink_to(tmp_path)
    elif layout == "dot-dot":
        web = tmp_path / "tmp" / ".." / "data"
    elif layout == "relative":
        web = os.path.relpath(ops, ROOT)
    elif layout == "case-variant":
        web = tmp_path / "DATA"
    elif layout == "holds-operational":
        web = tmp_path / "box"
        ops = web / "ops"
        monkeypatch.setenv("EQT_STATE_DIR", str(ops))
    elif layout == "inside-state":
        web = ops / "state" / "web"
    elif layout == "state-linked-into-demo":
        web = tmp_path / "box"
    monkeypatch.setenv("EQT_WEB_STATE_DIR", str(web))
    return ops


@pytest.fixture
def api(tmp_path, monkeypatch, state):
    for name in ("ACTION", "HEALTH"):
        monkeypatch.setenv(f"EQT_{name}_DIR", str(tmp_path / name.lower()))
    return state


def everything(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("layout", SHARED)
def test_shared_directories_are_refused_and_left_untouched(api, tmp_path, monkeypatch, layout):
    ops = configure(layout, tmp_path, monkeypatch)
    if layout == "case-variant" and not (tmp_path / "TESTS").exists():
        pytest.skip("case-sensitive file system")
    if layout == "state-linked-into-demo":
        (tmp_path / "box" / "state").mkdir(parents=True)
        ops.mkdir()
        (ops / "state").symlink_to(tmp_path / "box" / "state")
    approved()
    before = everything(ops)
    with pytest.raises(RuntimeError, match="separate"):
        with TestClient(app):
            pass
    client = TestClient(app)  # a server that was already running
    for call in (lambda: client.post("/api/walkthrough", json={"simulated": True}),
                 lambda: client.delete("/api/walkthrough")):
        response = call()
        assert response.status_code == 409, response.text
    assert everything(ops) == before
    assert saved()[demo.CASE_ID].approval.decision == "approved"


def test_operational_state_of_another_process_is_not_taken_over(api, tmp_path, monkeypatch):
    """The server cannot know which directory a command line used, so it checks what is in it."""
    monkeypatch.setenv("EQT_STATE_DIR", str(tmp_path / "elsewhere"))
    approved()
    monkeypatch.setenv("EQT_WEB_STATE_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("EQT_STATE_DIR", str(tmp_path / "data"))
    before = everything(tmp_path / "elsewhere")
    with TestClient(app) as client:
        for response in (client.post("/api/walkthrough", json={"simulated": True}),
                         client.delete("/api/walkthrough"),
                         client.post(f"/api/cases/{demo.CASE_ID}/reply", json={"simulated": True})):
            assert response.status_code == 409, response.text
    assert everything(tmp_path / "elsewhere") == before


def test_commands_do_not_write_into_a_walkthrough(api, tmp_path, monkeypatch):
    monkeypatch.setenv("EQT_WEB_STATE_DIR", str(tmp_path / "web"))
    with TestClient(app) as client:
        assert client.post("/api/walkthrough", json={"simulated": True}).is_success
    monkeypatch.setenv("EQT_STATE_DIR", str(tmp_path / "web"))
    before = everything(tmp_path / "web")
    for call in (opened, lambda: cli.main(["approve", demo.CASE_ID, "--by", "T"]),
                 lambda: cli.main(["reset"])):
        assert "walkthrough" in refused(tmp_path / "web", call)
    assert everything(tmp_path / "web") == before


def test_the_isolated_walkthrough_still_resets(api, tmp_path, monkeypatch):
    approved()
    before = everything(api)
    web = api / "web"  # the default layout: inside data/, beside the operational folders
    monkeypatch.setenv("EQT_WEB_STATE_DIR", str(web))
    body = {"simulated": True}
    decision = lambda: next(c for c in json.loads((web / "state" / "cases.json").read_text())
                            if c["case_id"] == demo.CASE_ID)["approval"]["decision"]
    with TestClient(app) as client:
        assert client.post("/api/walkthrough", json=body).is_success
        assert client.post(f"/api/cases/{demo.CASE_ID}/decision",
                           json={"approve": True, "by": "T"}).is_success
        assert decision() == "approved"
        assert client.post("/api/walkthrough", json=body).is_success
        assert decision() == "pending"
        assert client.delete("/api/walkthrough").is_success
    assert not web.exists()
    assert {k: v for k, v in everything(api).items() if not k.startswith("web/")} == before
