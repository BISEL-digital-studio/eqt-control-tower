"""Runtime settings read from the environment, with safe defaults."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def dotenv_values(path: Path) -> dict[str, str]:
    """Read project settings without exporting credentials to child processes."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError):
        raise RuntimeError("Cannot read the project .env file as UTF-8.") from None
    values = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        if value.strip():
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _load_dotenv(path: Path = ROOT / ".env") -> None:
    for key, value in dotenv_values(path).items():
        # Zendesk reads its own settings on demand, even after server startup.
        if not key.startswith("EQT_ZENDESK_"):
            os.environ.setdefault(key, value)


_load_dotenv()


def dataset_dir() -> Path:
    raw = os.environ.get("EQT_DATASET_DIR", "dataset")
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


def contact_cost_usd() -> float:
    return float(os.environ.get("EQT_CONTACT_COST_USD", "4.50"))


def approval_threshold_usd() -> float:
    """Actions on exposure above this need a human."""
    return float(os.environ.get("EQT_APPROVAL_THRESHOLD_USD", "1000"))


def state_dir() -> Path:
    """Memory, outbox and case state: everything `eqt.case reset` deletes."""
    raw = Path(os.environ.get("EQT_STATE_DIR", "data"))
    return raw if raw.is_absolute() else ROOT / raw


def budget_usd() -> float | None:
    """List-price ceiling for live model calls in one process. Unset = no ceiling."""
    raw = os.environ.get("EQT_BUDGET_USD", "").strip()
    return float(raw) if raw else None
