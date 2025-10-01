import fnmatch
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Pattern, Tuple

import yaml

from .logger import JsonlEventLogger


EXCLUSIONS_REL_PATH = os.path.join("config", "exclusions.yaml")


ALLOWED_PREDICATE_KEYS = {
    "path_glob",
    "path_regex",
    "filename_glob",
    "filename_regex",
    "file_name_regex",
    "folder_name_is",
    "category_is",
    "older_than_days",
    "newer_than_days",
}
OPTIONAL_RULE_KEYS = {"description", "case_sensitive"}


@dataclass
class ExclusionRule:
    index: int
    source: str  # "yaml" or "config"
    kind: str  # path_glob, path_regex, filename_glob, filename_regex, etc.
    pattern: str
    case_sensitive: bool
    description: str
    raw: Dict[str, Any]
    compiled: Optional[Pattern[str]] = None

    def matches(self, rel_path: str) -> bool:
        target = _normalize_rel_path(rel_path)
        comparison_target = target if self.case_sensitive else target.lower()

        if self.kind == "path_glob":
            candidate = self.pattern if self.case_sensitive else self.pattern.lower()
            return fnmatch.fnmatch(comparison_target, candidate)
        if self.kind == "filename_glob":
            filename = os.path.basename(comparison_target)
            candidate = self.pattern if self.case_sensitive else self.pattern.lower()
            return fnmatch.fnmatch(filename, candidate)
        if self.kind == "path_regex" and self.compiled:
            return bool(self.compiled.search(target))
        if self.kind == "filename_regex" and self.compiled:
            return bool(self.compiled.search(os.path.basename(target)))
        if self.kind == "folder_name_is":
            folder = os.path.basename(os.path.dirname(target))
            if not folder:
                return False
            if not self.case_sensitive:
                folder = folder.lower()
                pattern = self.pattern.lower()
            else:
                pattern = self.pattern
            return folder == pattern
        if self.kind == "category_is":
            category = target.split("/", 1)[0] if target else ""
            if not self.case_sensitive:
                category = category.lower()
                pattern = self.pattern.lower()
            else:
                pattern = self.pattern
            return bool(category) and category == pattern
        return False


def _normalize_rel_path(path: str) -> str:
    path = path.replace("\\", "/")
    path = path.replace(os.sep, "/")
    return path


def _coerce_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no"}:
            return False
    return default


def _rule_from_spec(spec: Dict[str, Any], *, index: int, source: str) -> Optional[ExclusionRule]:
    description = str(spec.get("description", "")).strip()
    case_sensitive = _coerce_bool(spec.get("case_sensitive"), True)

    pattern: Optional[str] = None
    kind: Optional[str] = None
    compiled: Optional[Pattern[str]] = None

    if isinstance(spec.get("path_glob"), str):
        pattern = spec["path_glob"].strip()
        kind = "path_glob"
    elif isinstance(spec.get("path_regex"), str):
        pattern = spec["path_regex"].strip()
        kind = "path_regex"
        flags = 0
        if not case_sensitive:
            flags |= re.IGNORECASE
        try:
            compiled = re.compile(pattern, flags)
        except re.error:
            return None
    elif isinstance(spec.get("filename_glob"), str):
        pattern = spec["filename_glob"].strip()
        kind = "filename_glob"
    elif isinstance(spec.get("filename_regex"), str):
        pattern = spec["filename_regex"].strip()
        kind = "filename_regex"
        flags = 0
        if not case_sensitive:
            flags |= re.IGNORECASE
        try:
            compiled = re.compile(pattern, flags)
        except re.error:
            return None
    elif isinstance(spec.get("file_name_regex"), str):
        pattern = spec["file_name_regex"].strip()
        kind = "filename_regex"
        flags = 0
        if not case_sensitive:
            flags |= re.IGNORECASE
        try:
            compiled = re.compile(pattern, flags)
        except re.error:
            return None
    elif isinstance(spec.get("folder_name_is"), str):
        pattern = spec["folder_name_is"].strip()
        kind = "folder_name_is"
    elif isinstance(spec.get("category_is"), str):
        pattern = spec["category_is"].strip()
        kind = "category_is"
    elif spec.get("older_than_days") is not None or spec.get("newer_than_days") is not None:
        raise ValueError("older_than_days/newer_than_days predicates are not supported yet")

    if not pattern or not kind:
        return None

    return ExclusionRule(
        index=index,
        source=source,
        kind=kind,
        pattern=pattern,
        case_sensitive=case_sensitive,
        description=description,
        raw=spec,
        compiled=compiled,
    )


def load_exclusion_rules(repo_root: str) -> List[ExclusionRule]:
    rules: List[ExclusionRule] = []
    yaml_path = os.path.join(repo_root, EXCLUSIONS_REL_PATH)
    if not os.path.isfile(yaml_path):
        return rules
    try:
        with open(yaml_path, "r", encoding="utf-8") as f:
            yaml_text = f.read()
    except OSError:
        return rules
    try:
        yaml_specs = parse_rules_yaml(yaml_text)
    except ValueError:
        return rules
    for spec in yaml_specs:
        rule = _rule_from_spec(spec, index=len(rules), source="yaml")
        if rule:
            rules.append(rule)
    return rules


def match_rule(rel_path: str, rules: Iterable[ExclusionRule]) -> Optional[ExclusionRule]:
    normalized = _normalize_rel_path(rel_path)
    for rule in rules:
        if rule.matches(normalized):
            return rule
    return None


def iter_pdf_relpaths(data_root: str) -> List[str]:
    rels: List[str] = []
    for dirpath, _dirnames, filenames in os.walk(data_root):
        for name in filenames:
            if name.lower().endswith(".pdf"):
                abs_path = os.path.join(dirpath, name)
                rels.append(_normalize_rel_path(os.path.relpath(abs_path, data_root)))
    return sorted(rels)


def simulate_rules(paths: Iterable[str], rules: Iterable[ExclusionRule]) -> Dict[str, Any]:
    total = 0
    excluded = 0
    excluded_examples: List[Tuple[str, ExclusionRule]] = []
    included_examples: List[str] = []

    rule_list = list(rules)
    for rel_path in paths:
        total += 1
        rule = match_rule(rel_path, rule_list)
        if rule:
            excluded += 1
            if len(excluded_examples) < 5:
                excluded_examples.append((rel_path, rule))
        else:
            if len(included_examples) < 5:
                included_examples.append(rel_path)

    return {
        "total": total,
        "excluded": excluded,
        "excluded_examples": excluded_examples,
        "included_examples": included_examples,
    }


def evaluate_rule_matches(rules: Iterable[ExclusionRule], paths: Iterable[str]) -> List[Dict[str, Any]]:
    path_list = list(paths)
    evaluations: List[Dict[str, Any]] = []
    for rule in rules:
        samples: List[str] = []
        total = 0
        for rel_path in path_list:
            normalized = _normalize_rel_path(rel_path)
            if rule.matches(normalized):
                total += 1
                if len(samples) < 5:
                    samples.append(normalized)
        evaluations.append({
            "rule": rule,
            "match_count": total,
            "sample_matches": samples,
        })
    return evaluations


def parse_rules_yaml(yaml_text: str) -> List[Dict[str, Any]]:
    try:
        data = yaml.safe_load(yaml_text) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML: {exc}") from exc
    if not isinstance(data, dict) or "rules" not in data:
        raise ValueError("Expected YAML document with top-level 'rules' list")
    rules_node = data["rules"]
    if not isinstance(rules_node, list):
        raise ValueError("'rules' must be a list of rule objects")

    specs: List[Dict[str, Any]] = []
    for item in rules_node:
        if not isinstance(item, dict):
            raise ValueError("Each rule must be a mapping")
        keys = set(item.keys())
        unexpected = keys - (ALLOWED_PREDICATE_KEYS | OPTIONAL_RULE_KEYS)
        if unexpected:
            raise ValueError(f"Unsupported keys in rule: {sorted(unexpected)}")
        predicate_keys = keys & ALLOWED_PREDICATE_KEYS
        if not predicate_keys:
            raise ValueError("Rule must include at least one predicate key")
        if len(predicate_keys) > 1:
            raise ValueError("Rule must include exactly one predicate key")
        specs.append(item)
    return specs


def compile_rules(specs: List[Dict[str, Any]], *, existing_count: int = 0, source: str = "yaml") -> List[ExclusionRule]:
    rules: List[ExclusionRule] = []
    for spec in specs:
        rule = _rule_from_spec(spec, index=existing_count + len(rules), source=source)
        if not rule:
            raise ValueError(
                "Rule is missing a supported predicate (path_glob, path_regex, filename_glob, filename_regex, folder_name_is, category_is)"
            )
        rules.append(rule)
    return rules


def ensure_exclusions_file(repo_root: str) -> str:
    config_dir = os.path.join(repo_root, "config")
    os.makedirs(config_dir, exist_ok=True)
    path = os.path.join(config_dir, "exclusions.yaml")
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# paperwork exclusion rules\nrules: []\n")
    return path


def append_rules_to_file(repo_root: str, yaml_text: str, *, source_note: str) -> str:
    path = ensure_exclusions_file(repo_root)
    try:
        new_specs = parse_rules_yaml(yaml_text)
    except ValueError as exc:
        raise ValueError(f"Unable to append rules: {exc}") from exc

    existing_specs: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            existing_specs = parse_rules_yaml(f.read())
    except ValueError:
        existing_specs = []
    except OSError:
        existing_specs = []

    merged_specs = existing_specs + new_specs
    timestamp = datetime.now(timezone.utc).isoformat()
    header = f"# paperwork exclusion rules\n# Last update {timestamp} UTC - {source_note}\n"
    payload = {"rules": merged_specs}
    yaml_payload = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(header)
        f.write(yaml_payload)
    return path


def write_rules_to_file(repo_root: str, specs: List[Dict[str, Any]], *, source_note: str) -> str:
    path = ensure_exclusions_file(repo_root)
    timestamp = datetime.now(timezone.utc).isoformat()
    header = f"# paperwork exclusion rules\n# Last update {timestamp} UTC - {source_note}\n"
    payload = {"rules": specs}
    yaml_payload = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(header)
        f.write(yaml_payload)
    return path


def log_exclusion_event(repo_root: str, *, rules_count: int, source: str, preview: Dict[str, Any]) -> None:
    derived_dir = os.path.join(repo_root, "derived")
    os.makedirs(derived_dir, exist_ok=True)
    events_path = os.path.join(derived_dir, "events.jsonl")
    logger = JsonlEventLogger(events_path)
    logger.append({
        "event": "exclusions_applied",
        "rules_count": int(rules_count),
        "source": source,
        "preview": {
            "total": int(preview.get("total", 0)),
            "excluded": int(preview.get("excluded", 0)),
        },
    })
