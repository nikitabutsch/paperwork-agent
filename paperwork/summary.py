import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .security import SafeAwareLLM, SafeStore

# --- Summary Stubs ---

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

# --- LLM Summaries ---

def validate_summary_envelope(payload: Dict[str, Any]) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    required_top = {"doc_id", "category", "pages", "ocr_provider", "extracted_at", "summary"}
    extra_top = set(payload.keys()) - required_top
    if extra_top:
        errors.append(f"unknown top-level keys: {sorted(extra_top)}")
    missing = required_top - set(payload.keys())
    if missing:
        errors.append(f"missing top-level keys: {sorted(missing)}")
    if not isinstance(payload.get("summary"), dict):
        errors.append("summary must be an object")
        return False, errors

    summary = payload["summary"]
    context = summary.get("context")
    if not isinstance(context, dict):
        errors.append("summary.context must be an object")
        return False, errors
    dynamic = context.get("dynamic", [])
    if not isinstance(dynamic, list):
        errors.append("summary.context.dynamic must be a list")
    notes = context.get("notes", "")
    if not isinstance(notes, str):
        errors.append("summary.context.notes must be a string")
    metadata = context.get("metadata", {})
    if not isinstance(metadata, dict):
        errors.append("summary.context.metadata must be an object")
    return len(errors) == 0, errors

def call_openai_for_context(
    text: str,
    model: str,
    base_url: Optional[str],
    api_key: Optional[str],
    prompt_path: str,
    safe_store: SafeStore,
) -> Dict[str, Any]:
    from openai import OpenAI

    with open(prompt_path, "r", encoding="utf-8") as f:
        prompt = f.read()

    # Support optional organization/project for project-scoped keys
    org = os.environ.get("OPENAI_ORG_ID") or os.environ.get("OPENAI_ORGANIZATION")
    project = os.environ.get("OPENAI_PROJECT")
    kwargs = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    if org:
        kwargs["organization"] = org
    if project:
        kwargs["project"] = project
    client = OpenAI(**kwargs)

    llm = SafeAwareLLM(safe_store, client.chat.completions.create, name="summaries")
    completion = llm.chat_completion(
        model=model,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": text},
        ],
    )
    content = completion.choices[0].message.content
    try:
        data = json.loads(content)
    except Exception:
        data = {"metadata": {}, "notes": "", "dynamic": []}
    # Ensure required keys
    metadata = data.get("metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
    notes = data.get("notes", "")
    dynamic = data.get("dynamic", [])
    if not isinstance(dynamic, list):
        dynamic = []
    # Trim to 12
    if len(dynamic) > 12:
        dynamic = dynamic[:12]
    return {"metadata": metadata, "notes": notes, "dynamic": dynamic, "_tokens_sent": getattr(completion, "usage", None)}

def build_summary(
    doc_id: str,
    category: str,
    pages: int,
    ocr_provider: Optional[str],
    text_path: str,
    model: str,
    base_url: Optional[str],
    api_key: Optional[str],
    prompt_path: str,
    safe_store: SafeStore,
    text_override: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    if text_override is not None:
        text = text_override
    else:
        try:
            with open(text_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except FileNotFoundError:
            text = ""

    ctx = call_openai_for_context(
        text=text,
        model=model,
        base_url=base_url,
        api_key=api_key,
        prompt_path=prompt_path,
        safe_store=safe_store,
    )
    tokens_sent = 0
    if isinstance(ctx.get("_tokens_sent"), dict):
        tokens_sent = int(ctx["_tokens_sent"].get("prompt_tokens", 0))

    # Envelope
    payload: Dict[str, Any] = {
        "doc_id": doc_id,
        "category": category,
        "pages": pages,
        "ocr_provider": ocr_provider,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "context": {
                "metadata": ctx.get("metadata", {}),
                "notes": ctx.get("notes", ""),
                "dynamic": ctx.get("dynamic", []),
            },
        },
    }

    ok, errs = validate_summary_envelope(payload)
    if not ok:
        raise ValueError("Invalid summary payload: " + "; ".join(errs))
    return payload, tokens_sent

def write_summary_json(path: str, payload: Dict[str, Any]) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path

# --- Profiles ---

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
