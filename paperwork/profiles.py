import json
import os
from typing import Dict


def write_folder_profile_stub(category: str, dst_json: str) -> str:
    os.makedirs(os.path.dirname(dst_json), exist_ok=True)
    payload: Dict[str, object] = {
        "category": category,
        "fields": {},
        "documents": [],
    }
    with open(dst_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return dst_json


def write_identity_profile_stub(dst_json: str) -> str:
    os.makedirs(os.path.dirname(dst_json), exist_ok=True)
    payload: Dict[str, object] = {
        "profile": "identity",
        "fields": {},
        "sources": [],
        "priority": "",
    }
    with open(dst_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return dst_json


