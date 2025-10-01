import os
import sys
from typing import Any, Dict, Iterable, List

from .config import load_config
from .constants import EVENTS_FILENAME, INDEX_FILENAME
from .change_detection import build_file_index, load_index, save_index, diff_indices
from .logger import JsonlEventLogger
from .ocr import OcrProvider
from .extract import extract_text
from .summary import write_summary_from_text
from .summaries_llm import build_summary, write_summary_json
from .profiles import write_folder_profile_stub, write_identity_profile_stub
from .exclusions import load_exclusion_rules, match_rule
from .sensitive import SafeError, ensure_safe, load_safe, load_suppressors, redact


def iter_pdfs(root: str) -> Iterable[str]:
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.lower().endswith(".pdf"):
                yield os.path.join(dirpath, name)


def relative_to(path: str, root: str) -> str:
    return os.path.relpath(path, root)


ALLOWED_UPDATE_FLAGS = {"--all", "-a", "--reprocess-all", "--privacy"}


def _parse_update_flags(options: List[str] | None) -> Dict[str, bool]:
    flags = {"reprocess_all": False, "privacy": True}
    env_force = os.environ.get("PAPERWORK_FORCE_ALL", "").lower()
    if env_force in {"1", "true", "yes"}:
        flags["reprocess_all"] = True
    env_privacy = os.environ.get("PAPERWORK_PRIVACY", "on").lower()
    if env_privacy in {"off", "0", "false"}:
        flags["privacy"] = False
    if not options:
        return flags

    it = iter(options)
    for opt in it:
        if opt in {"--help", "-h"}:
            print("Usage: paperwork update [--all] [--privacy on|off]")
            raise SystemExit(0)
        if opt in {"--all", "-a", "--reprocess-all"}:
            flags["reprocess_all"] = True
            continue
        if opt == "--privacy":
            try:
                value = next(it)
            except StopIteration:
                print("paperwork update: --privacy requires 'on' or 'off'", file=sys.stderr)
                raise SystemExit(2)
            if value.lower() not in {"on", "off"}:
                print("paperwork update: --privacy value must be 'on' or 'off'", file=sys.stderr)
                raise SystemExit(2)
            flags["privacy"] = value.lower() == "on"
            continue
        print(f"paperwork update: unknown option '{opt}'. Supported: --all, --privacy", file=sys.stderr)
        raise SystemExit(2)
    return flags


def update(repo_root: str, options: List[str] | None = None) -> None:
    flags = _parse_update_flags(options)
    cfg: Dict[str, Any] = load_config(repo_root)
    data_dir = cfg["data_dir"]
    derived_dir = cfg["derived_dir"]
    exclusion_rules = load_exclusion_rules(repo_root)

    os.makedirs(derived_dir, exist_ok=True)

    index_path = os.path.join(derived_dir, INDEX_FILENAME)
    events_path = os.path.join(derived_dir, EVENTS_FILENAME)

    logger = JsonlEventLogger(events_path)

    old_index = load_index(index_path)
    pdfs: List[str] = list(iter_pdfs(data_dir))
    new_index = build_file_index(pdfs)
    if flags["reprocess_all"]:
        changed = pdfs
        print(f"paperwork update: Reprocessing all {len(changed)} document(s).")
    else:
        changed, _unchanged = diff_indices(old_index, new_index)

    total = len(changed)
    if total == 0:
        print("paperwork update: No new or modified PDFs detected.")
        write_identity_profile_stub(os.path.join(derived_dir, "profiles", "identity.json"))
        save_index(index_path, new_index)
        return

    print(f"paperwork update: Processing {total} document(s)...")

    ocr = OcrProvider(cfg.get("ocr_provider", "stub"))
    privacy_enabled = flags.get("privacy", True)
    safe_data: Dict[str, Any] = {"meta": {}, "facts": []}
    suppressors: Dict[str, Any] = {}
    if privacy_enabled:
        safe_path = ensure_safe(derived_dir)
        safe_data = load_safe(safe_path)
        suppressors = load_suppressors(repo_root)

    # Load .env if present (simple KEY=VALUE, no quotes). Only sets vars not already set.
    dotenv_path = os.path.join(repo_root, ".env")
    if os.path.isfile(dotenv_path):
        try:
            with open(dotenv_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip()
                    # Strip optional surrounding single/double quotes
                    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                        val = val[1:-1]
                    if key and key not in os.environ:
                        os.environ[key] = val
        except Exception:
            pass

    # Optional limit for testing to avoid processing all documents
    limit_env = os.environ.get("PAPERWORK_LIMIT")
    try:
        limit = int(limit_env) if limit_env else None
    except ValueError:
        limit = None

    processed = 0
    for index, src in enumerate(changed, start=1):
        rel = relative_to(src, data_dir)
        print(f"[{index}/{total}] {rel}", flush=True)
        # Prepare derived paths
        ocr_pdf = os.path.join(derived_dir, "ocr", rel)
        text_txt = os.path.join(derived_dir, "text", os.path.splitext(rel)[0] + ".txt")
        summary_json = os.path.join(derived_dir, "summaries", os.path.splitext(rel)[0] + ".json")

        # Ensure category profile placeholder will exist
        top_category = rel.split(os.sep)[0]
        profile_json = os.path.join(derived_dir, "profiles", f"{top_category}.json")

        # Run pipeline
        ocr.make_searchable_pdf(src, ocr_pdf)
        extract_text(src, text_txt, provider=cfg.get("text_provider", "stub"))

        try:
            with open(text_txt, "r", encoding="utf-8", errors="replace") as tf:
                raw_text = tf.read()
        except FileNotFoundError:
            raw_text = ""
        page_count = raw_text.count("\f") + 1 if raw_text else 0
        if privacy_enabled:
            try:
                redacted_text, _applied, _details = redact(raw_text, safe_data, suppressors)
            except SafeError as leak_error:
                raise RuntimeError(f"Redaction failed for {rel}: {leak_error}") from leak_error
        else:
            redacted_text = raw_text

        matched_rule = match_rule(rel, exclusion_rules)
        if matched_rule:
            write_summary_from_text(
                src_pdf=src,
                text_path=text_txt,
                dst_json=summary_json,
                text_provider=cfg.get("text_provider", "stub"),
                text_override=redacted_text,
            )
            logger.append({
                "event": "summary_skipped",
                "source": rel,
                "rule": {
                    "source": matched_rule.source,
                    "kind": matched_rule.kind,
                    "pattern": matched_rule.pattern,
                    "description": matched_rule.description,
                },
            })
        else:
            # LLM-based summaries step
            model = os.environ.get("OPENAI_MODEL", os.environ.get("OPENAI_SUMMARY_MODEL", "gpt-4o-mini"))
            base_url = os.environ.get("OPENAI_BASE_URL")
            api_key = os.environ.get("OPENAI_API_KEY")
            prompt_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "prompts", "summaries_prompt.txt")
            try:
                payload, tokens_sent = build_summary(
                    doc_id=os.path.splitext(rel)[0],
                    category=top_category,
                    pages=page_count,
                    ocr_provider=cfg.get("ocr_provider"),
                    text_path=text_txt,
                    model=model,
                    base_url=base_url,
                    api_key=api_key,
                    prompt_path=prompt_path,
                    text_override=redacted_text,
                )
                write_summary_json(summary_json, payload)
                dynamic_count = len(payload.get("summary", {}).get("context", {}).get("dynamic", []))
                sensitive = payload.get("summary", {}).get("sensitive", {})
                sensitive_found = any((sensitive.get(k) or {}).get("value") for k in ["iban", "tax_id", "email", "phone"])  # type: ignore
                logger.append({
                    "event": "summary_generated",
                    "source": rel,
                    "provider": "openai",
                    "dynamic_count": int(dynamic_count),
                    "sensitive_found": bool(sensitive_found),
                    "tokens_sent": int(tokens_sent),
                })
            except Exception as e:
                # Fallback to minimal text-based summary shell if LLM step fails
                write_summary_from_text(
                    src_pdf=src,
                    text_path=text_txt,
                    dst_json=summary_json,
                    text_provider=cfg.get("text_provider", "stub"),
                    text_override=redacted_text,
                )
                logger.append({
                    "event": "summary_error",
                    "source": rel,
                    "provider": "openai",
                    "error": str(e),
                })
        write_folder_profile_stub(top_category, profile_json)

        logger.append({
            "event": "processed",
            "source": rel,
            "outputs": {
                "ocr_pdf": os.path.relpath(ocr_pdf, derived_dir),
                "text": os.path.relpath(text_txt, derived_dir),
                "summary": os.path.relpath(summary_json, derived_dir),
                "profile": os.path.relpath(profile_json, derived_dir),
            },
        })

        processed += 1
        if limit is not None and processed >= limit:
            break

    # Always ensure identity profile shell exists
    write_identity_profile_stub(os.path.join(derived_dir, "profiles", "identity.json"))

    # Save the new index
    save_index(index_path, new_index)
    print("paperwork update: Complete.")
