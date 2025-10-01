import os
import sys
from typing import Iterable

from .cli import update
from .exclude_cli import main as exclude_main
from .safe_cli import main as safe_main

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


def _candidate_root(start_paths: Iterable[str]) -> str:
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


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if len(args) < 2:
        sys.stderr.write("Usage: paperwork <command> [options]\n")
        sys.stderr.write("Commands: update, exclude\n")
        return 2

    repo_root = _candidate_root({os.getcwd(), os.path.dirname(__file__)})
    command = args[1]
    if command == "update":
        update(repo_root, args[2:])
        return 0
    if command == "exclude":
        return exclude_main(repo_root, args[2:])
    if command == "safe":
        return safe_main(repo_root, args[2:])
    sys.stderr.write("Unknown command. Use: paperwork update | paperwork exclude ...\n")
    return 2


def cli() -> None:
    raise SystemExit(main())


if __name__ == "__main__":
    cli()
