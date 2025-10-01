import argparse
import os
import sys
from textwrap import indent
from typing import Dict, List

from .config import load_config
from .exclusion_agent import generate_rules_yaml
from .exclusions import (
    append_rules_to_file,
    compile_rules,
    ensure_exclusions_file,
    evaluate_rule_matches,
    iter_pdf_relpaths,
    load_exclusion_rules,
    log_exclusion_event,
    match_rule,
    parse_rules_yaml,
)
from .exclusions import write_rules_to_file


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
    parser = argparse.ArgumentParser(prog="paperwork exclude", add_help=False)
    subparsers = parser.add_subparsers(dest="command")

    suggest = subparsers.add_parser("suggest", help="Suggest exclusions from natural language")
    suggest.add_argument("request", help="Natural language exclusion prompt")

    apply_cmd = subparsers.add_parser("apply", help="Apply exclusions from YAML file")
    apply_cmd.add_argument("--from-file", dest="from_file", required=True, help="Path to YAML file containing rules")
    apply_cmd.add_argument("--force", action="store_true", help="Bypass guardrails if everything or nothing is excluded")

    subparsers.add_parser("list", help="List active exclusion rules")

    test_cmd = subparsers.add_parser("test", help="Test a single path against exclusion rules")
    test_cmd.add_argument("path", help="Path to test (relative to data dir)")

    remove_cmd = subparsers.add_parser("remove", help="Remove exclusion rules by index")
    remove_cmd.add_argument("indexes", nargs="+", help="Rule indexes to remove; use ranges like 1-3")

    parser.add_argument("--help", action="help")
    return parser


def _print_simulation(total: int, excluded: int, excluded_examples, included_examples) -> None:
    print(f"Impact: excludes {excluded} of {total} PDFs (recently changed)")
    if excluded_examples:
        print("  Example removals:")
        for rel_path, _rule in excluded_examples[:5]:
            print(f"    • {rel_path}")
        remaining = max(0, len(excluded_examples) - 5)
        if remaining:
            print(f"    • … {remaining} more")


def _collect_candidate_paths(all_paths: List[str], existing_rules) -> List[str]:
    remaining: List[str] = []
    for path in all_paths:
        if match_rule(path, existing_rules):
            continue
        remaining.append(path)
    return remaining


def _simulate_new_rules(candidate_paths: List[str], new_rules):
    excluded_examples = []
    included_examples = []
    excluded = 0
    for rel_path in candidate_paths:
        rule = match_rule(rel_path, new_rules)
        if rule:
            excluded += 1
            if len(excluded_examples) < 5:
                excluded_examples.append((rel_path, rule))
        else:
            if len(included_examples) < 5:
                included_examples.append(rel_path)
    return excluded, excluded_examples, included_examples


def _guardrail_check(total: int, excluded: int) -> tuple[bool, str]:
    if total == 0:
        return True, ""
    if excluded == 0:
        return False, "none"
    if excluded == total:
        return False, "all"
    return True, ""


GUARDRAIL_MESSAGES = {
    "none": "No PDFs would be affected.",
    "all": "All candidate PDFs would be excluded.",
}


def _render_review(
    summary: Dict[str, object],
    evaluations,
    warnings: List[str],
    apply_label: str,
) -> None:
    rule_count = summary.get("rules_count", 0)
    predicates = ", ".join(summary.get("predicates_used", [])) or "—"
    print("=== Exclusions Review ===\n")
    print("Summary")
    print(f"- {rule_count} rule{'s' if rule_count != 1 else ''} proposed")
    print(f"- Predicates used: {predicates}")

    print("\nRules")
    for idx, info in enumerate(evaluations, start=1):
        rule = info["rule"]
        count = info["match_count"]
        desc = rule.description or None
        predicate_line = f"{idx}. {rule.kind}: {rule.pattern}"
        print(predicate_line)
        if desc:
            print(f"   • {desc}")
        match_note = "⚠️ (no effect)" if count == 0 else ""
        print(f"   → Matches: {count} PDFs {match_note}".rstrip())
        samples = info.get("sample_matches", [])
        if samples:
            print("   Examples:")
            for rel in samples:
                print(f"     • {rel}")
            remaining = max(0, count - len(samples))
            if remaining > 0:
                print(f"     • ... {remaining} more")
        print()

    for warn in warnings:
        print(f"⚠️  {warn}")

    print("\nOptions")
    print(f"[a] {apply_label}")
    print("[e] Edit rules")
    print("[c] Cancel")


def _prompt_option(apply_label: str, *, allow_edit: bool = True) -> str:
    options = {
        "a": "apply",
        "apply": "apply",
        "apply anyway": "apply",
        "y": "apply",
        "yes": "apply",
        "e": "edit",
        "edit": "edit",
        "r": "edit",
        "reject": "edit",
        "c": "cancel",
        "cancel": "cancel",
        "q": "cancel",
        "quit": "cancel",
    }
    valid_keys = {"apply"}
    if allow_edit:
        valid_keys.add("edit")
    valid_keys.add("cancel")
    while True:
        choice = input("Select an option: ").strip().lower()
        action = options.get(choice)
        if action in valid_keys:
            return action
        print("Please choose one of the listed options.")


def _append_and_log(repo_root: str, yaml_text: str, *, preview, source_note: str, source: str) -> None:
    append_rules_to_file(repo_root, yaml_text, source_note=source_note)
    log_exclusion_event(repo_root, rules_count=len(parse_rules_yaml(yaml_text)), source=source, preview=preview)
    print("Rules appended to config/exclusions.yaml")


def _sample_paths(paths: List[str], limit: int = 30) -> List[str]:
    return paths[:limit]


def _folder_overview(paths: List[str], *, max_categories: int = 6, max_entries: int = 20) -> str:
    from collections import defaultdict

    category_counts: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for rel in paths:
        parts = rel.split("/")
        if not parts:
            continue
        category = parts[0]
        if len(parts) > 1:
            entry = parts[1]
            if entry.lower().endswith(".pdf"):
                entry = parts[1]
            category_counts[category][entry] += 1

    lines: List[str] = []
    for category in sorted(category_counts.keys())[:max_categories]:
        lines.append(f"- {category}/")
        entries = category_counts[category]
        sorted_entries = sorted(entries.items(), key=lambda kv: (-kv[1], kv[0]))
        for entry, count in sorted_entries[:max_entries]:
            suffix = "" if count <= 1 else f" ({count})"
            lines.append(f"  • {entry}{suffix}")
        remaining = max(0, len(entries) - max_entries)
        if remaining:
            lines.append(f"  • … {remaining} more")
    return "\n".join(lines) or "(no additional folders)"


def _print_rule_evaluations(evaluations) -> None:
    print("Rules:")
    for info in evaluations:
        rule = info["rule"]
        count = info["match_count"]
        desc = rule.description or "(no description)"
        suffix = f" — {desc}" if desc and desc != "(no description)" else ""
        print(f"  {rule.kind} {rule.pattern}{suffix} (matches {count})")


def command_suggest(repo_root: str, args) -> int:
    _load_dotenv(repo_root)
    cfg = load_config(repo_root)
    data_dir = cfg["data_dir"]
    existing_rules = load_exclusion_rules(repo_root)
    all_paths = iter_pdf_relpaths(data_dir)
    candidate_paths = _collect_candidate_paths(all_paths, existing_rules)

    sample_paths = _sample_paths(all_paths)
    folder_overview = _folder_overview(all_paths)

    result = generate_rules_yaml(
        repo_root,
        args.request,
        sample_paths=sample_paths,
        existing_rule_count=len(existing_rules),
        folder_overview=folder_overview,
    )

    attempts = 0
    max_attempts = 5

    while True:
        attempts += 1
        yaml_text = result.yaml
        summary = result.summary

        specs = result.rules

        try:
            new_rules = compile_rules(specs, existing_count=len(existing_rules), source="yaml")
        except ValueError as exc:
            print(f"Invalid rule specification: {exc}", file=sys.stderr)
            return 1

        excluded, excluded_examples, included_examples = _simulate_new_rules(candidate_paths, new_rules)
        total_remaining = len(candidate_paths)
        total_all = len(all_paths)
        evaluations = evaluate_rule_matches(new_rules, all_paths)
        zero_match_rules = [info for info in evaluations if info["match_count"] == 0]

        ok, reason = _guardrail_check(total_remaining, excluded)
        warnings: List[str] = []
        if not ok:
            warnings.append(GUARDRAIL_MESSAGES.get(reason, "Guardrail triggered."))
        elif zero_match_rules:
            warnings.append("At least one rule currently matches no documents.")

        _render_review(
            summary,
            evaluations,
            warnings,
            "Apply anyway" if not ok else "Apply",
        )

        action = _prompt_option("Apply anyway" if not ok else "Apply")

        if action == "apply":
            preview = {"total": total_all, "excluded": excluded}
            source_note = f"nl request: {args.request.strip()}"
            _append_and_log(repo_root, yaml_text, preview=preview, source_note=source_note, source="nl")
            return 0

        if action == "cancel":
            print("No changes made.")
            return 0

        # action == "edit"
        if attempts >= max_attempts:
            print("Maximum refinement attempts reached. No changes made.")
            return 0

        feedback = input("Provide feedback for the agent (leave blank to repeat request): ")
        result = generate_rules_yaml(
            repo_root,
            args.request,
            sample_paths=sample_paths,
            existing_rule_count=len(existing_rules),
            decision="reject",
            feedback=feedback,
            folder_overview=folder_overview,
            previous_yaml=yaml_text,
        )


def command_apply(repo_root: str, args) -> int:
    _load_dotenv(repo_root)
    cfg = load_config(repo_root)
    data_dir = cfg["data_dir"]
    existing_rules = load_exclusion_rules(repo_root)
    all_paths = iter_pdf_relpaths(data_dir)
    candidate_paths = _collect_candidate_paths(all_paths, existing_rules)

    yaml_path = os.path.abspath(args.from_file)
    if not os.path.isfile(yaml_path):
        print(f"File not found: {yaml_path}", file=sys.stderr)
        return 1
    with open(yaml_path, "r", encoding="utf-8") as f:
        yaml_text = f.read()

    try:
        specs = parse_rules_yaml(yaml_text)
    except ValueError as exc:
        print(f"Invalid YAML: {exc}", file=sys.stderr)
        return 1

    try:
        new_rules = compile_rules(specs, existing_count=len(existing_rules), source="yaml")
    except ValueError as exc:
        print(f"Invalid rule specification: {exc}", file=sys.stderr)
        return 1

    excluded, excluded_examples, included_examples = _simulate_new_rules(candidate_paths, new_rules)
    total_remaining = len(candidate_paths)
    total_all = len(all_paths)
    evaluations = evaluate_rule_matches(new_rules, all_paths)
    _print_rule_evaluations(evaluations)
    _print_simulation(total_all, excluded, excluded_examples, included_examples)

    ok, reason = _guardrail_check(total_remaining, excluded)
    if not ok and not args.force:
        if reason == "none":
            print("Refusing to apply: generated rules would exclude 0 files (use --force to override).", file=sys.stderr)
        elif reason == "all":
            print("Refusing to apply: generated rules would exclude all remaining files (use --force to override).", file=sys.stderr)
        return 2

    preview = {"total": total_all, "excluded": excluded}
    source_note = f"from file: {os.path.basename(yaml_path)}"
    _append_and_log(repo_root, yaml_text, preview=preview, source_note=source_note, source="file")
    return 0


def command_list(repo_root: str, args) -> int:
    cfg = load_config(repo_root)
    rules = load_exclusion_rules(repo_root)
    if not rules:
        ensure_exclusions_file(repo_root)
        print("No exclusion rules defined.")
        return 0
    for rule in rules:
        desc = rule.description or "(no description)"
        print(f"[{rule.index}] {rule.source} {rule.kind}: {rule.pattern} :: {desc}")
    return 0


def command_test(repo_root: str, args) -> int:
    cfg = load_config(repo_root)
    data_dir = cfg["data_dir"]
    rules = load_exclusion_rules(repo_root)
    if not rules:
        print("No exclusion rules defined.")
        return 0

    rel = args.path
    if os.path.isabs(rel):
        rel = os.path.relpath(rel, data_dir)
    rel = rel.replace(os.sep, "/")

    rule = match_rule(rel, rules)
    if rule:
        desc = rule.description or "(no description)"
        print(f"Matched rule #{rule.index} ({rule.source}) {rule.kind}: {rule.pattern} :: {desc}")
    else:
        print("No rule matched.")
    return 0


def _parse_indexes(raw_indexes: List[str], max_index: int) -> List[int]:
    selected: List[int] = []
    for token in raw_indexes:
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            try:
                start_text, end_text = token.split("-", 1)
                start = int(start_text)
                end = int(end_text)
            except ValueError:
                raise ValueError(f"Invalid range: {token}")
            if start > end or start < 0:
                raise ValueError(f"Invalid range: {token}")
            for idx in range(start, end + 1):
                if idx > max_index:
                    raise ValueError(f"Rule index out of range: {idx}")
                selected.append(idx)
        else:
            try:
                idx = int(token)
            except ValueError:
                raise ValueError(f"Invalid index: {token}")
            if idx > max_index or idx < 0:
                raise ValueError(f"Rule index out of range: {idx}")
            selected.append(idx)
    seen = set()
    unique = []
    for idx in selected:
        if idx not in seen:
            seen.add(idx)
            unique.append(idx)
    return sorted(unique)


def command_remove(repo_root: str, args) -> int:
    cfg = load_config(repo_root)
    rules = load_exclusion_rules(repo_root)
    if not rules:
        print("No exclusion rules defined.")
        return 0

    max_index = len(rules) - 1
    try:
        indexes = _parse_indexes(args.indexes, max_index)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if not indexes:
        print("No valid indexes provided.")
        return 1

    kept_rules = [rule for idx, rule in enumerate(rules) if idx not in indexes]
    removed = [rule for idx, rule in enumerate(rules) if idx in indexes]

    if not removed:
        print("No matching rules to remove.")
        return 1

    write_rules_to_file(repo_root, [rule.raw for rule in kept_rules], source_note=f"removed {len(removed)} rule(s)")
    print("Removed rules:")
    for rule in removed:
        desc = rule.description or "(no description)"
        print(f"  • #{rule.index} {rule.kind} {rule.pattern} — {desc}")
    return 0


def main(repo_root: str, argv: List[str]) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    command = args.command
    if command == "suggest":
        return command_suggest(repo_root, args)
    if command == "apply":
        return command_apply(repo_root, args)
    if command == "list":
        return command_list(repo_root, args)
    if command == "test":
        return command_test(repo_root, args)
    if command == "remove":
        return command_remove(repo_root, args)
    parser.print_help()
    return 1
