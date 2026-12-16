import os
from pathlib import Path

import pytest

from eqt.data import connect

FIXTURES = Path(__file__).parent / "fixtures"


def _ensure_fixtures():
    """The fixtures are a slice of the confidential dataset, so they are not committed.

    Build them from dataset/ on first run; without the dataset, stop with a clear message."""
    from eqt.data.db import TABLES
    if all((FIXTURES / f"{t}.csv").exists() for t in TABLES):
        return
    from eqt.config import dataset_dir
    if not all((dataset_dir() / f"{t}.csv").exists() for t in TABLES):
        pytest.exit("Tests need the case dataset: copy the six CSVs into dataset/ "
                    "(see dataset/README.md), then run pytest again.", returncode=4)
    import runpy
    runpy.run_path(str(Path(__file__).parents[1] / "scripts" / "make_fixtures.py"), run_name="__main__")


_ensure_fixtures()


@pytest.fixture(autouse=True, scope="module")
def without_sign_in(request, tmp_path_factory):
    """Earlier tests exercise the workflows themselves. test_cp11 covers the gate, unpatched.

    Module scope, so it is in place before any module's own shared setup."""

    async def open_gate(self, scope, receive, send):
        await self.app(scope, receive, send)

    with pytest.MonkeyPatch.context() as patch:
        if not request.module.__name__.endswith("test_cp11"):
            patch.setattr("eqt.auth.Gate.__call__", open_gate)
        yield


@pytest.fixture(autouse=True)
def separate_accounts(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("EQT_AUTH_DIR", str(tmp_path_factory.mktemp("auth")))


@pytest.fixture(autouse=True)
def no_real_helpdesk(monkeypatch, tmp_path_factory):
    """Tests never use this machine's Zendesk settings or its imported records."""
    monkeypatch.setattr("eqt.integrations.zendesk.ENV_FILE", tmp_path_factory.mktemp("env") / ".env")
    for name in [n for n in os.environ if n.startswith("EQT_ZENDESK_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("EQT_INTEGRATION_DIR", str(tmp_path_factory.mktemp("integrations")))


@pytest.fixture(scope="session")
def con():
    return connect(FIXTURES)
