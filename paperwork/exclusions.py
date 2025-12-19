import fnmatch
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Pattern

import yaml

# --- Constants ---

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

# --- Rule Logic ---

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

def parse_rules_yaml(yaml_text: str) -> List[Dict[str, Any]]:
    try:
        data = yaml.safe_load(yaml_text)
    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML: {e}")
    
    if not isinstance(data, dict):
        # It might be just a list of rules if the user didn't put it under "rules:" key?
        # But the test expects "rules:" key.
        # Let's check if it has "rules" key.
        raise ValueError("YAML must be a dictionary")
    
    rules = data.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("'rules' key must be a list")
    
    return rules

def compile_rules(specs: List[Dict[str, Any]]) -> List[ExclusionRule]:
    rules: List[ExclusionRule] = []
    for spec in specs:
        rule = _rule_from_spec(spec, index=len(rules), source="yaml")
        if rule:
            rules.append(rule)
    return rules

def evaluate_rule_matches(rules: List[ExclusionRule], paths: List[str]) -> List[Dict[str, Any]]:
    results = []
    for rule in rules:
        matches = []
        for path in paths:
            if rule.matches(path):
                matches.append(path)
        results.append({
            "rule_index": rule.index,
            "description": rule.description,
            "match_count": len(matches),
            "sample_matches": matches[:5]
        })
    return results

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


