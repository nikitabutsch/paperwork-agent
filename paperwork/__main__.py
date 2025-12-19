import os
import sys
from typing import Iterable

from .cli import update, query
from .agent import main as research_main
from .safe_cli import safe_main

from .utils import candidate_root


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if len(args) < 2:
        sys.stderr.write("Usage: paperwork <command> [options]\n")
        sys.stderr.write("Commands: update, query, research, safe\n")
        return 2

    repo_root = candidate_root({os.getcwd(), os.path.dirname(__file__)})
    command = args[1]

    if command in {"--help", "-h", "help"}:
        print("Usage: paperwork <command> [options]")
        print("")
        print("Commands:")
        print("  update    Process documents (OCR, extract, summarize)")
        print("  query     Ask questions about your documents")
        print("  research  Ask questions using both documents and the internet")
        print("  safe      Manage sensitive facts and redaction")
        print("")
        print("Run 'paperwork <command> --help' for more information on a command.")
        return 0

    if command == "update":
        update(repo_root, args[2:])
        return 0
    if command == "query":
        return query(repo_root, args[2:])
    if command == "research":
        return research_main(repo_root, args[2:])
    if command == "safe":
        return safe_main(repo_root, args[2:])
    
    sys.stderr.write("Unknown command. Use: paperwork update | paperwork query | paperwork research | paperwork safe\n")
    return 2


def cli() -> None:
    raise SystemExit(main())


if __name__ == "__main__":
    cli()
