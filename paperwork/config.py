import json
import os
from typing import Any, Dict

from .constants import DEFAULT_DATA_DIR, DEFAULT_DERIVED_DIR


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
