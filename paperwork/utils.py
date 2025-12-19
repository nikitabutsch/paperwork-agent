import json
import os
from datetime import datetime
from typing import Any, Dict, Iterable, Iterable

# Constants
DEFAULT_DATA_DIR = "data"
DEFAULT_DERIVED_DIR = "derived"
INDEX_FILENAME = "index.json"
EVENTS_FILENAME = "events.jsonl"

# Config
def load_config(repo_root: str) -> Dict[str, Any]:
    config_path = os.path.join(repo_root, "config.json")
    if os.path.isfile(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    else:
        cfg = {}

    data_dir = cfg.get("data_dir", DEFAULT_DATA_DIR)
    derived_dir = cfg.get("derived_dir", DEFAULT_DERIVED_DIR)
    return {
        "data_dir": os.path.join(repo_root, data_dir),
        "derived_dir": os.path.join(repo_root, derived_dir),
        # Providers are optional; defaults keep everything stubbed
        "ocr_provider": cfg.get("ocr_provider", "stub"),
        "text_provider": cfg.get("text_provider", "stub"),
    }

# Env
def load_env_file(repo_root: str) -> Dict[str, str]:
    """Load KEY=VALUE pairs from a repo-local .env file without overriding existing vars."""
    dotenv_path = os.path.join(repo_root, ".env")
    if not os.path.isfile(dotenv_path):
        return {}

    loaded: Dict[str, str] = {}
    try:
        with open(dotenv_path, "r", encoding="utf-8") as env_file:
            for line in env_file:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                key, value = stripped.split("=", 1)
                key = key.strip()
                value = value.strip()
                if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                    value = value[1:-1]
                if key and key not in os.environ:
                    os.environ[key] = value
                    loaded[key] = value
    except Exception:
        return loaded
    return loaded

# Logger
class JsonlEventLogger:
    def __init__(self, events_path: str):
        self.events_path = events_path
        os.makedirs(os.path.dirname(events_path), exist_ok=True)

    def append(self, event: Dict[str, Any]) -> None:
        payload = {"timestamp": datetime.utcnow().isoformat() + "Z", **event}
        with open(self.events_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")

# --- Root Discovery ---

ANCHOR_FILES: tuple[str, ...] = ("config.json",)
ANCHOR_DIRS: tuple[str, ...] = ("data",)


def _has_anchor(path: str) -> bool:
    for filename in ANCHOR_FILES:
        if os.path.isfile(os.path.join(path, filename)):
            return True
    for dirname in ANCHOR_DIRS:
        if os.path.isdir(os.path.join(path, dirname)):
            return True
    return False


def candidate_root(start_paths: Iterable[str]) -> str:
    for start in start_paths:
        if not start:
            continue
        current = os.path.abspath(start)
        while True:
            if _has_anchor(current):
                return current
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
    # Fall back to package location (editable installs)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
