"""Open EQT on a new, empty demo workspace.

    python scripts/demo_workspace.py                  a fresh workspace every time
    python scripts/demo_workspace.py --reopen DIR     carry on in an earlier one
    python scripts/demo_workspace.py --port 8011

Each run makes a new folder under ~/.eqt-demo/ (or EQT_DEMO_DIR). Earlier ones are
kept, and the operational records in data/ are not read or written by this server.

Keep demo folders out of Desktop and Documents. macOS file syncing there has moved
walkthrough folders back after the server replaced them, which empties the demo.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = dict(EQT_STATE_DIR="ops", EQT_WEB_STATE_DIR="web",
               EQT_ACTION_DIR="actions", EQT_HEALTH_DIR="health", EQT_INTEGRATION_DIR="integrations")


def prepare(reopen: Path | None = None, base: Path | None = None) -> Path:
    """Point every writable folder at one demo workspace and return it."""
    if reopen:
        workspace = reopen.resolve()
        older = {"integrations"}  # added later: an earlier workspace gets an empty one
        if not all((workspace / name).is_dir() for name in FOLDERS.values() if name not in older):
            raise SystemExit(f"Not a demo workspace: {workspace}")
        for name in older:
            (workspace / name).mkdir(exist_ok=True)
    else:
        base = base or Path(os.environ.get("EQT_DEMO_DIR") or Path.home() / ".eqt-demo")
        workspace = base / f"{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:4]}"
        workspace.mkdir(parents=True, exist_ok=False)
        for name in FOLDERS.values():
            (workspace / name).mkdir()
    for variable, name in FOLDERS.items():
        os.environ[variable] = str(workspace / name)
    return workspace


def main() -> None:
    ap = argparse.ArgumentParser(prog="demo_workspace")
    ap.add_argument("--reopen", type=Path)
    ap.add_argument("--port", type=int, default=8010)
    a = ap.parse_args()
    workspace = prepare(a.reopen)
    print(f"Demo workspace: {workspace}\nOpen http://127.0.0.1:{a.port}  ·  Ctrl-C to stop\n", flush=True)
    sys.path.insert(0, str(ROOT))
    import uvicorn
    uvicorn.run("eqt.api.main:app", host="127.0.0.1", port=a.port, app_dir=str(ROOT))


if __name__ == "__main__":
    main()
