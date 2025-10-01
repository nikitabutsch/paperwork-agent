import argparse
import os
import sys
import tempfile
from typing import Dict, List, Optional

try:
    import readline  # noqa: F401
    readline.parse_and_bind("set editing-mode emacs")
except Exception:  # pragma: no cover
    pass

from .config import load_config
from .sensitive import (
    SafeError,
    add_sources,
    append_fact,
    ensure_safe,
    load_safe,
    current_facts,
    rename_fact,
    set_valid_to,
    remove_fact,
    add_variants,
    remove_variants,
    load_suppressors,
    redact,
)
from .extract import extract_text


def _load_dotenv(repo_root: str) -> None:
    dotenv_path = os.path.join(repo_root, ".env")
    if not os.path.isfile(dotenv_path):
        return
    try:
        with open(dotenv_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                    val = val[1:-1]
                if key and key not in os.environ:
                    os.environ[key] = val
    except Exception:
        return


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="paperwork safe", add_help=False)
    subparsers = parser.add_subparsers(dest="command")

    add_cmd = subparsers.add_parser("add", help="Add or update a sensitive fact")
    add_cmd.add_argument("--key", dest="key", help="Fact key (e.g. iban_main)")
    add_cmd.add_argument("--value", dest="value", help="Canonical value")
    add_cmd.add_argument("--variant", action="append", dest="variants", help="Additional variant (can be repeated)")
    add_cmd.add_argument("--source", action="append", dest="sources", help="Source spec DOC[:PAGE]")
    add_cmd.add_argument("--quote", dest="quote", help="Quote for the first source")
    add_cmd.add_argument("--valid-from", dest="valid_from", help="Start date (YYYY-MM-DD)")

    list_cmd = subparsers.add_parser("list", help="List facts in the safe")
    list_cmd.add_argument("--key", dest="filter_key", help="Filter by key")

    update_cmd = subparsers.add_parser("update", help="Update metadata for an existing fact")
    update_cmd.add_argument("key", nargs="?", help="Existing fact key")
    update_cmd.add_argument("--key", dest="key_flag", help="Existing fact key")
    update_cmd.add_argument("--rename", dest="rename", help="New key name")
    update_cmd.add_argument("--valid-to", dest="valid_to", help="Set valid_to (YYYY-MM-DD)")
    update_cmd.add_argument("--add-source", action="append", dest="add_sources", help="Append source DOC[:PAGE]")
    update_cmd.add_argument("--quote", dest="quote", help="Quote for --add-source entries")
    update_cmd.add_argument("--set-value", dest="set_value", help="Append a new canonical value (closes old one)")
    update_cmd.add_argument("--add-variant", action="append", dest="add_variants", help="Add variant value")
    update_cmd.add_argument("--remove-variant", action="append", dest="remove_variants", help="Remove variant value")

    remove_cmd = subparsers.add_parser("remove", help="Remove a sensitive fact")
    remove_cmd.add_argument("--key", dest="key", help="Fact key to remove")
    remove_cmd.add_argument("--all", dest="remove_all", action="store_true", help="Remove all versions of the fact")

    scan_cmd = subparsers.add_parser("scan", help="Test redaction on a text file")
    scan_cmd.add_argument("path", help="Path to a text file (use derived/text/**.txt for PDFs)")

    parser.add_argument("--help", action="help")
    return parser


def _parse_source_token(token: str, quote: Optional[str]) -> Dict[str, object]:
    doc = token
    page: Optional[int] = None
    if ":" in token:
        doc, page_str = token.split(":", 1)
        try:
            page = int(page_str)
        except ValueError:
            page = None
    entry: Dict[str, object] = {"doc_id": doc}
    if page is not None:
        entry["page"] = page
    if quote:
        entry["quote"] = quote
    return entry


def _interactive_add(repo_root: str, safe_path: str) -> None:
    print("=== Add sensitive fact ===")
    key = input("Key identifier (snake_case, e.g. iban_sparkasse): ").strip()
    if not key:
        print("Aborted: key required.")
        return
    value = input("Canonical value (exact formatting you want to preserve): ").strip()
    if not value:
        print("Aborted: value required.")
        return
    variants: List[str] = []
    while True:
        extra = input("Add variant? (enter blank to stop): ").strip()
        if not extra:
            break
        variants.append(extra)
    sources: List[Dict[str, object]] = []
    src = input("Source document (relative path, blank to skip): ").strip()
    if src:
        page_val = input("Page number (blank if unknown): ").strip()
        page = int(page_val) if page_val.isdigit() else None
        quote = input("Quote (optional): ").strip()
        entry: Dict[str, object] = {"doc_id": src}
        if page is not None:
            entry["page"] = page
        if quote:
            entry["quote"] = quote
        sources.append(entry)
    print("\nSummary:")
    print(f"  Key: {key}")
    print(f"  Value: {value}")
    if variants:
        print(f"  Variants: {variants}")
    if sources:
        print(f"  Sources: {sources}")
    confirm = input("Write entry? [y/N]: ").strip().lower()
    if confirm not in {"y", "yes"}:
        print("Aborted.")
        return
    entry = {
        "key": key,
        "canonical_value": value,
        "variants": variants,
        "sources": sources,
    }
    try:
        append_fact(safe_path, entry)
    except SafeError as exc:
        print(f"paperwork safe add: {exc}", file=sys.stderr)
        return
    print("Entry added.")


def command_add(repo_root: str, args) -> int:
    cfg = load_config(repo_root)
    derived_dir = cfg["derived_dir"]
    safe_path = ensure_safe(derived_dir)

    if args.key and args.value:
        entry = {
            "key": args.key,
            "canonical_value": args.value,
            "variants": args.variants or [],
            "valid_from": args.valid_from,
        }
        if args.sources:
            sources: List[Dict[str, object]] = []
            for token in args.sources:
                sources.append(_parse_source_token(token, args.quote))
            entry["sources"] = sources
        try:
            append_fact(safe_path, entry)
        except SafeError as exc:
            print(f"paperwork safe add: {exc}", file=sys.stderr)
            return 1
        print("Entry added.")
        return 0

    _interactive_add(repo_root, safe_path)
    return 0


def command_list(repo_root: str, args) -> int:
    cfg = load_config(repo_root)
    derived_dir = cfg["derived_dir"]
    safe_path = ensure_safe(derived_dir)
    safe = load_safe(safe_path)
    facts = safe.get("facts")
    if not isinstance(facts, list) or not facts:
        print("No sensitive facts stored.")
        return 0
    filter_key = args.filter_key
    rows: List[str] = []
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        key = fact.get("key")
        if filter_key and key != filter_key:
            continue
        value = fact.get("canonical_value", "")
        valid_from = fact.get("valid_from", "")
        valid_to = fact.get("valid_to") or "current"
        sources = fact.get("sources")
        sources_count = len(sources) if isinstance(sources, list) else 0
        rows.append(f"{key:25} {str(value)[:30]:30} {valid_from:12} {valid_to:12} {sources_count:3}")
    if not rows:
        print("No matching facts.")
        return 0
    print(f"{'KEY':25} {'VALUE':30} {'VALID_FROM':12} {'VALID_TO':12} SRC")
    for row in rows:
        print(row)
    return 0


def _interactive_update(repo_root: str, safe_path: str, preset_key: Optional[str]) -> int:
    safe = load_safe(safe_path)
    current = current_facts(safe)
    if not current:
        print("No active facts to update.")
        return 0

    key_lookup = {fact.get("key"): fact for fact in current if isinstance(fact.get("key"), str)}
    key = preset_key if preset_key in key_lookup else None

    if not key:
        print("Select a fact to update:")
        keys = sorted(k for k in key_lookup if k)
        for idx, k in enumerate(keys, start=1):
            print(f"  {idx}. {k}")
        choice = input("Enter number (or key name): ").strip()
        if choice in key_lookup:
            key = choice
        else:
            try:
                selected = keys[int(choice) - 1]
                key = selected
            except Exception:
                print("Aborted: invalid selection.")
                return 1

    fact = key_lookup.get(key)
    if not fact:
        print(f"Key '{key}' not found.")
        return 1

    print("\nCurrent fact:")
    print(f"  Key: {key}")
    print(f"  Value: {fact.get('canonical_value')}")
    variants = fact.get("variants") or []
    if variants:
        print(f"  Variants: {variants}")
    sources = fact.get("sources") or []
    if sources:
        print(f"  Sources: {sources}")

    rename = input("Rename key (blank to keep): ").strip()
    variants_to_add: List[str] = []
    while True:
        extra_variant = input("Add variant (blank to stop): ").strip()
        if not extra_variant:
            break
        variants_to_add.append(extra_variant)
    variants_to_remove_input = input("Remove variant (comma separated, blank to skip): ").strip()
    variants_to_remove: List[str] = []
    if variants_to_remove_input:
        variants_to_remove = [v.strip() for v in variants_to_remove_input.split(",") if v.strip()]
    valid_to = input("Set valid_to (YYYY-MM-DD, blank to skip): ").strip()

    collected_sources: List[Dict[str, Any]] = []
    while True:
        doc = input("Add source doc (blank to finish): ").strip()
        if not doc:
            break
        page_val = input("  Page number (blank if unknown): ").strip()
        page = int(page_val) if page_val.isdigit() else None
        quote = input("  Quote (optional): ").strip()
        entry: Dict[str, Any] = {"doc_id": doc}
        if page is not None:
            entry["page"] = page
        if quote:
            entry["quote"] = quote
        collected_sources.append(entry)

    confirm = input("Apply these changes? [y/N]: ").strip().lower()
    if confirm not in {"y", "yes"}:
        print("Aborted.")
        return 0

    try:
        if rename and rename != key:
            rename_fact(safe_path, key, rename)
            key = rename
        if valid_to:
            set_valid_to(safe_path, key, valid_to)
        if collected_sources:
            add_sources(safe_path, key, collected_sources)
        if variants_to_add:
            add_variants(safe_path, key, variants_to_add)
        if variants_to_remove:
            remove_variants(safe_path, key, variants_to_remove)
    except SafeError as exc:
        print(f"paperwork safe update: {exc}", file=sys.stderr)
        return 1

    print("Update complete.")
    return 0


def _interactive_remove(repo_root: str, safe_path: str) -> int:
    safe = load_safe(safe_path)
    facts = safe.get("facts")
    if not isinstance(facts, list) or not facts:
        print("No facts stored.")
        return 0
    keys = sorted({fact.get("key") for fact in facts if isinstance(fact.get("key"), str)})
    if not keys:
        print("No facts stored.")
        return 0
    print("Select a fact to remove:")
    for idx, key in enumerate(keys, start=1):
        print(f"  {idx}. {key}")
    choice = input("Enter number or key: ").strip()
    if choice in keys:
        key = choice
    else:
        try:
            key = keys[int(choice) - 1]
        except Exception:
            print("Aborted: invalid selection.")
            return 1
    scope = input("Remove all versions? [y/N]: ").strip().lower()
    remove_all = scope in {"y", "yes"}
    confirm = input(f"Confirm removal of '{key}' ({'all versions' if remove_all else 'current only'})? [y/N]: ").strip().lower()
    if confirm not in {"y", "yes"}:
        print("Aborted.")
        return 0
    try:
        remove_fact(safe_path, key, all_versions=remove_all)
    except SafeError as exc:
        print(f"paperwork safe remove: {exc}", file=sys.stderr)
        return 1
    print("Fact removed.")
    return 0


def command_update(repo_root: str, args) -> int:
    cfg = load_config(repo_root)
    derived_dir = cfg["derived_dir"]
    safe_path = ensure_safe(derived_dir)

    key_input = args.key_flag or args.key
    interactive = not any([args.rename, args.valid_to, args.add_sources, args.set_value])
    if interactive:
        return _interactive_update(repo_root, safe_path, key_input)

    key = key_input
    if not key:
        print("paperwork safe update: --key is required", file=sys.stderr)
        return 2

    if args.rename:
        try:
            rename_fact(safe_path, key, args.rename)
        except SafeError as exc:
            print(f"paperwork safe update: {exc}", file=sys.stderr)
            return 1
        key = args.rename

    if args.valid_to:
        try:
            set_valid_to(safe_path, key, args.valid_to)
        except SafeError as exc:
            print(f"paperwork safe update: {exc}", file=sys.stderr)
            return 1

    if args.add_sources:
        sources: List[Dict[str, Any]] = []
        for token in args.add_sources:
            sources.append(_parse_source_token(token, args.quote))
        try:
            add_sources(safe_path, key, sources)
        except SafeError as exc:
            print(f"paperwork safe update: {exc}", file=sys.stderr)
            return 1

    if args.set_value:
        entry = {
            "key": key,
            "canonical_value": args.set_value,
            "variants": [],
        }
        try:
            append_fact(safe_path, entry)
        except SafeError as exc:
            print(f"paperwork safe update: {exc}", file=sys.stderr)
            return 1

    if args.add_variants:
        try:
            add_variants(safe_path, key, args.add_variants)
        except SafeError as exc:
            print(f"paperwork safe update: {exc}", file=sys.stderr)
            return 1

    if args.remove_variants:
        try:
            remove_variants(safe_path, key, args.remove_variants)
        except SafeError as exc:
            print(f"paperwork safe update: {exc}", file=sys.stderr)
            return 1

    print("Update complete.")
    return 0


def command_scan(repo_root: str, args) -> int:
    target = args.path
    path = target if os.path.isabs(target) else os.path.join(repo_root, target)
    if not os.path.isfile(path):
        print(f"paperwork safe scan: file not found: {target}", file=sys.stderr)
        return 1

    cfg = load_config(repo_root)
    derived_dir = cfg["derived_dir"]
    text = ""
    text_source = path

    if path.lower().endswith(".pdf"):
        data_dir = cfg["data_dir"]
        rel = None
        try:
            rel = os.path.relpath(path, data_dir)
            if rel.startswith(".."):
                rel = None
        except ValueError:
            rel = None

        candidate_txt = None
        if rel:
            candidate_txt = os.path.join(derived_dir, "text", os.path.splitext(rel)[0] + ".txt")
            if not os.path.isfile(candidate_txt):
                candidate_txt = None

        if candidate_txt and os.path.isfile(candidate_txt):
            text_source = candidate_txt
            with open(candidate_txt, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        else:
            with tempfile.TemporaryDirectory(prefix="safe_scan_") as tmp_dir:
                tmp_txt = os.path.join(tmp_dir, "extracted.txt")
                extract_text(path, tmp_txt, provider=cfg.get("text_provider", "stub"))
                if os.path.isfile(tmp_txt):
                    text_source = tmp_txt
                    with open(tmp_txt, "r", encoding="utf-8", errors="replace") as f:
                        text = f.read()
    else:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()

    if not text:
        print("paperwork safe scan: no text content available (run paperwork update first).", file=sys.stderr)
        return 1

    safe_path = ensure_safe(derived_dir)
    safe_data = load_safe(safe_path)
    suppressors = load_suppressors(repo_root)
    try:
        _redacted, applied, details = redact(text, safe_data, suppressors)
    except SafeError as exc:
        print(f"Leak detected: {exc}", file=sys.stderr)
        return 1
    print(f"Text source: {text_source}")
    if applied:
        print("Masks applied:")
        for tag in sorted(set(applied)):
            print(f"  - {tag}")
            for detail in details:
                if detail.get("tag") == tag:
                    match = detail.get("match", "")
                    placeholder = detail.get("placeholder", "")
                    print(f"      → '{match}' => {placeholder}")
    else:
        print("No masks applied.")
    return 0


def command_remove(repo_root: str, args) -> int:
    cfg = load_config(repo_root)
    derived_dir = cfg["derived_dir"]
    safe_path = ensure_safe(derived_dir)
    if not args.key:
        return _interactive_remove(repo_root, safe_path)
    try:
        remove_fact(safe_path, args.key, all_versions=bool(args.remove_all))
    except SafeError as exc:
        print(f"paperwork safe remove: {exc}", file=sys.stderr)
        return 1
    print("Fact removed.")
    return 0


def main(repo_root: str, argv: List[str]) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    command = args.command
    _load_dotenv(repo_root)
    if command == "add":
        return command_add(repo_root, args)
    if command == "list":
        return command_list(repo_root, args)
    if command == "update":
        return command_update(repo_root, args)
    if command == "scan":
        return command_scan(repo_root, args)
    if command == "remove":
        return command_remove(repo_root, args)
    parser.print_help()
    return 1
