import os
import sys
import json
from typing import List, Any, Dict

from .security import (
    ensure_safe,
    load_safe,
    append_fact,
    remove_fact,
    rename_fact,
    set_valid_to,
    add_variants,
    remove_variants,
    redact,
    load_suppressors,
    current_facts,
)
from .utils import load_config


def _print_help() -> None:
    print("Usage: paperwork safe <command> [options]")
    print("")
    print("Commands:")
    print("  add     Add a new sensitive fact")
    print("  list    List current sensitive facts")
    print("  remove  Remove a sensitive fact")
    print("  scan    Scan a file for sensitive information")
    print("  update  Update an existing fact (rename key, close validity, etc.)")
    print("")
    print("Run 'paperwork safe <command> --help' for more info.")


def _cmd_list(repo_root: str, argv: List[str]) -> int:
    derived_dir = load_config(repo_root)["derived_dir"]
    try:
        safe_path = ensure_safe(derived_dir)
        data = load_safe(safe_path)
    except Exception as e:
        print(f"Error loading safe store: {e}", file=sys.stderr)
        return 1

    facts = current_facts(data)
    if not facts:
        print("No active sensitive facts found.")
        return 0

    print(f"Found {len(facts)} active fact(s):")
    for f in facts:
        key = f.get("key", "?")
        val = f.get("canonical_value", "")
        variants = f.get("variants", [])
        print(f"  - {key}: {val}")
        if len(variants) > 1:
            print(f"    Variants: {', '.join(variants)}")
    return 0


def _cmd_add(repo_root: str, argv: List[str]) -> int:
    # Simple flag parsing
    key = None
    value = None
    
    args = iter(argv)
    for arg in args:
        if arg == "--key":
            try:
                key = next(args)
            except StopIteration:
                print("Error: --key requires an argument", file=sys.stderr)
                return 1
        elif arg == "--value":
            try:
                value = next(args)
            except StopIteration:
                print("Error: --value requires an argument", file=sys.stderr)
                return 1
        elif arg in ("-h", "--help"):
            print("Usage: paperwork safe add --key <key> --value <value>")
            return 0

    if not key:
        key = input("Key (e.g. iban_personal): ").strip()
    if not value:
        value = input("Canonical Value: ").strip()

    if not key or not value:
        print("Error: Key and Value are required.", file=sys.stderr)
        return 1

    derived_dir = load_config(repo_root)["derived_dir"]
    safe_path = ensure_safe(derived_dir)

    entry = {
        "key": key,
        "canonical_value": value,
        "variants": [value],
        "sources": [],  # TODO: support sources via CLI
    }

    try:
        append_fact(safe_path, entry)
        print(f"Added fact '{key}'.")
    except Exception as e:
        print(f"Error adding fact: {e}", file=sys.stderr)
        return 1
    return 0


def _cmd_remove(repo_root: str, argv: List[str]) -> int:
    key = None
    if argv and not argv[0].startswith("-"):
        key = argv[0]
    
    if not key:
        # Try to find --key
        args = iter(argv)
        for arg in args:
            if arg == "--key":
                try:
                    key = next(args)
                except StopIteration:
                    pass
    
    if not key:
        print("Usage: paperwork safe remove <key>")
        return 1

    derived_dir = load_config(repo_root)["derived_dir"]
    safe_path = ensure_safe(derived_dir)

    try:
        remove_fact(safe_path, key)
        print(f"Removed fact '{key}'.")
    except Exception as e:
        print(f"Error removing fact: {e}", file=sys.stderr)
        return 1
    return 0


def _cmd_scan(repo_root: str, argv: List[str]) -> int:
    if not argv:
        print("Usage: paperwork safe scan <file_path>")
        return 1
    
    target_file = argv[0]
    if not os.path.isfile(target_file):
        print(f"Error: File '{target_file}' not found.", file=sys.stderr)
        return 1

    derived_dir = load_config(repo_root)["derived_dir"]
    try:
        safe_path = ensure_safe(derived_dir)
        safe_data = load_safe(safe_path)
        suppressors = load_suppressors(repo_root)
    except Exception as e:
        print(f"Error loading configuration: {e}", file=sys.stderr)
        return 1

    try:
        with open(target_file, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception as e:
        print(f"Error reading file: {e}", file=sys.stderr)
        return 1

    redacted_text, applied, details = redact(text, safe_data, suppressors)

    print(f"Scanned '{target_file}'.")
    if not applied:
        print("No sensitive information detected.")
    else:
        print(f"Detected {len(details)} sensitive item(s):")
        for d in details:
            tag = d.get("tag", "unknown")
            match = d.get("match", "")
            placeholder = d.get("placeholder", "")
            print(f"  - [{tag}] '{match}' -> {placeholder}")
    
    return 0

def _cmd_update(repo_root: str, argv: List[str]) -> int:
    # Minimal update implementation
    print("Update functionality not fully implemented in CLI yet. Use 'add' to overwrite or edit safe.json manually.")
    return 0


def safe_main(repo_root: str, argv: List[str]) -> int:
    if not argv:
        _print_help()
        return 1

    command = argv[0]
    sub_args = argv[1:]

    if command == "list":
        return _cmd_list(repo_root, sub_args)
    elif command == "add":
        return _cmd_add(repo_root, sub_args)
    elif command == "remove":
        return _cmd_remove(repo_root, sub_args)
    elif command == "scan":
        return _cmd_scan(repo_root, sub_args)
    elif command == "update":
        return _cmd_update(repo_root, sub_args)
    elif command in ("-h", "--help", "help"):
        _print_help()
        return 0
    else:
        print(f"Unknown command: {command}")
        _print_help()
        return 1
