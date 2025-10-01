import json
import os
from typing import Dict, Optional


def _normalize_space(text: str) -> str:
    return " ".join(text.split())


def write_summary_from_text(
    src_pdf: str,
    text_path: str,
    dst_json: str,
    text_provider: str,
    text_override: Optional[str] = None,
) -> str:
    os.makedirs(os.path.dirname(dst_json), exist_ok=True)
    if text_override is not None:
        raw = text_override
    else:
        try:
            with open(text_path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
        except FileNotFoundError:
            raw = ""

    # Estimate page count using form feed separators if present
    page_count = raw.count("\f") + 1 if raw else 0

    # Deterministic short preview
    preview = _normalize_space(raw[:1200])[:300] if raw else ""

    payload: Dict[str, object] = {
        "source": os.path.basename(src_pdf),
        "pages": page_count,
        "preview": preview,
        "facts": [],
        "provenance": {
            "type": "summary_stub_from_text",
            "version": 1,
            "text_provider": text_provider,
            "text_path": text_path,
        },
    }
    with open(dst_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return dst_json


def write_summary_stub(src_pdf: str, dst_json: str) -> str:
    # Backward-compatible no-text variant
    return write_summary_from_text(src_pdf, text_path="", dst_json=dst_json, text_provider="stub")

