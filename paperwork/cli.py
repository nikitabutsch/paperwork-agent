import os
import sys
from typing import Any, Dict, List

from .utils import load_config, load_env_file
from .update_pipeline import run_update
from .search import run_query


def _parse_update_flags(options: List[str] | None) -> Dict[str, Any]:
    flags = {"reprocess_all": False, "privacy": True, "file_filter": None}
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
            print("Usage: paperwork update [--all] [--privacy on|off] [--file <path>]")
            raise SystemExit(0)
        if opt in {"--all", "-a", "--reprocess-all"}:
            flags["reprocess_all"] = True
            continue
        if opt == "--file":
            try:
                value = next(it)
                flags["file_filter"] = value
            except StopIteration:
                print("paperwork update: --file requires a path argument", file=sys.stderr)
                raise SystemExit(2)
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
        print(f"paperwork update: unknown option '{opt}'. Supported: --all, --privacy, --file", file=sys.stderr)
        raise SystemExit(2)
    return flags


def update(repo_root: str, options: List[str] | None = None) -> None:
    flags = _parse_update_flags(options)
    cfg: Dict[str, Any] = load_config(repo_root)
    load_env_file(repo_root)
    run_update(repo_root, cfg, flags)


def query(repo_root: str, argv: List[str]) -> int:
    if not argv:
        print("Usage: paperwork query \"<question>\"", file=sys.stderr)
        return 1
        
    query_text = argv[0]
    load_env_file(repo_root)
    
    try:
        run_query(repo_root, query_text)
        return 0
    except Exception as e:
        print(f"Error during query: {e}", file=sys.stderr)
        return 1
