import json
import os
from datetime import datetime
from typing import Any, Dict


class JsonlEventLogger:
    def __init__(self, events_path: str):
        self.events_path = events_path
        os.makedirs(os.path.dirname(events_path), exist_ok=True)

    def append(self, event: Dict[str, Any]) -> None:
        payload = {"timestamp": datetime.utcnow().isoformat() + "Z", **event}
        with open(self.events_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")


