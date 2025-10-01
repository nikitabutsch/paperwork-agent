import json
import os
import re
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import yaml

GENERIC_PLACEHOLDERS: Dict[str, str] = {
    "iban": "[IBAN_PLACEHOLDER]",
    "tax_id": "[TAX_ID_PLACEHOLDER]",
    "email": "[EMAIL_PLACEHOLDER]",
    "phone": "[PHONE_PLACEHOLDER]",
    "address": "[ADDRESS_PLACEHOLDER]",
    "name": "[NAME_PLACEHOLDER]",
    "custom": "[CUSTOM_PLACEHOLDER]",
}

SAFE_RELATIVE_PATH = os.path.join("sensitive", "safe.json")
DEFAULT_SAFE_META = {"owner": "", "version": 1}

SUPPRESSORS_PATH = os.path.join("config", "suppressors.yaml")

IBAN_CANONICAL_RE = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")
IBAN_FLEX_RE = re.compile(r"\b[A-Z]{2}[0-9]{2}(?:[ \t\-]?[A-Z0-9]{2,4}){3,7}\b", re.IGNORECASE)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?[0-9][0-9\s\-/()]{6,}")
TAXID_RE = re.compile(r"\b([0-9]{10,11})\b")
ADDRESS_RE = re.compile(
    r"\b\d{1,4}\s+[A-Za-zÀ-ÖØ-öø-ÿ0-9.,\-\s]{2,}?\s(?:Street|St\.?|Strasse|Straße|Str\.?|Road|Rd\.?|Lane|Ln\.?|Way|Weg|Gasse|Ave\.?|Avenue|Boulevard|Blvd\.?|Drive|Dr\.?|Court|Ct\.?|Place|Pl\.?|Allee)\b",
    re.IGNORECASE,
)

GENERIC_PATTERNS = {
    "iban": IBAN_FLEX_RE,
    "email": EMAIL_RE,
    "phone": PHONE_RE,
    "tax_id": TAXID_RE,
    "address": ADDRESS_RE,
}


def _normalize_detection_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n")
    text = re.sub(r"-\s*\n", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.upper()


def _unique(values: Iterable[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _expand_value_forms(value: str) -> List[str]:
    forms = {value}
    collapsed = re.sub(r"\s+", "", value)
    if collapsed:
        forms.add(collapsed)
    upper = value.upper()
    if upper:
        forms.add(upper)
    return [f for f in forms if f]


def _build_loose_pattern(value: str) -> Optional[re.Pattern[str]]:
    stripped = value.strip()
    if len(stripped) < 3:
        return None
    parts: List[str] = []
    for ch in stripped:
        if ch.isspace():
            parts.append(r"[\s\-]+")
        else:
            parts.append(re.escape(ch))
    pattern = r"[\s\-]*".join(parts)
    return re.compile(pattern, re.IGNORECASE)


def _should_mask_phone(match_text: str) -> bool:
    digits = sum(ch.isdigit() for ch in match_text)
    if digits < 7:
        return False
    if any(ch in "+()/" for ch in match_text):
        return True
    if "-" in match_text and digits >= 7:
        return True
    return False


def _should_mask_iban(match_text: str) -> bool:
    stripped = re.sub(r"[\s\-]", "", match_text).upper()
    return bool(IBAN_CANONICAL_RE.fullmatch(stripped))


def _replace_generic_matches(
    text: str,
    key: str,
    pattern: re.Pattern[str],
    placeholder: str,
    details: List[Dict[str, str]],
) -> Tuple[str, bool]:
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal changed
        value = match.group(0)
        if key == "phone" and not _should_mask_phone(value):
            return value
        if key == "iban" and not _should_mask_iban(value):
            return value
        changed = True
        details.append({"tag": f"generic:{key}", "match": value, "placeholder": placeholder})
        return placeholder

    new_text = pattern.sub(repl, text)
    return new_text, changed


class SafeError(RuntimeError):
    """Raised when safe operations fail."""


def _today_str() -> str:
    return date.today().isoformat()


def ensure_safe(derived_dir: str) -> str:
    path = os.path.join(derived_dir, SAFE_RELATIVE_PATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"meta": DEFAULT_SAFE_META, "facts": []}, f, ensure_ascii=False, indent=2)
    return path


def load_safe(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"meta": DEFAULT_SAFE_META, "facts": []}
    except json.JSONDecodeError as exc:
        raise SafeError(f"Invalid safe.json: {exc}") from exc
    if not isinstance(data, dict):
        raise SafeError("safe.json must be an object")
    meta = data.get("meta") or {}
    if not isinstance(meta, dict):
        meta = DEFAULT_SAFE_META
    facts = data.get("facts") or []
    if not isinstance(facts, list):
        facts = []
    return {"meta": meta, "facts": facts}


def write_safe(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def append_fact(path: str, entry: Dict[str, Any]) -> None:
    safe = load_safe(path)
    facts = safe.setdefault("facts", [])
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    key = entry.get("key")
    if not isinstance(key, str) or not key:
        raise SafeError("fact key must be a non-empty string")

    canonical_value = entry.get("canonical_value")
    if not isinstance(canonical_value, str) or not canonical_value:
        raise SafeError("canonical_value must be a non-empty string")

    canonical_value = canonical_value.strip()

    variants = entry.get("variants") or []
    if not isinstance(variants, list):
        raise SafeError("variants must be a list")
    variants = [v for v in variants if isinstance(v, str) and v]
    if canonical_value not in variants:
        variants.append(canonical_value)

    sources = entry.get("sources") or []
    if not isinstance(sources, list):
        raise SafeError("sources must be a list")
    normalized_sources: List[Dict[str, Any]] = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        doc_id = src.get("doc_id")
        if not isinstance(doc_id, str) or not doc_id:
            continue
        page = src.get("page")
        quote = src.get("quote") if isinstance(src.get("quote"), str) else ""
        normalized_sources.append({"doc_id": doc_id, "page": page, "quote": quote})

    valid_from = entry.get("valid_from")
    if not isinstance(valid_from, str) or not valid_from:
        valid_from = _today_str()
    valid_to = entry.get("valid_to") if isinstance(entry.get("valid_to"), str) else None

    # Close previous facts with same key
    for fact in facts:
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            fact["valid_to"] = valid_from

    record = {
        "key": key,
        "canonical_value": canonical_value,
        "variants": variants,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "sources": normalized_sources,
    }
    facts.append(record)
    write_safe(path, safe)


def add_sources(path: str, key: str, sources: List[Dict[str, Any]]) -> None:
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    found = False
    for fact in facts[::-1]:
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            fact_sources = fact.setdefault("sources", [])
            if isinstance(fact_sources, list):
                fact_sources.extend(sources)
            found = True
            break
    if not found:
        raise SafeError(f"No current fact for key '{key}'")
    write_safe(path, safe)


def rename_fact(path: str, old_key: str, new_key: str) -> None:
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    modified = False
    for fact in facts:
        if fact.get("key") == old_key:
            fact["key"] = new_key
            modified = True
    if not modified:
        raise SafeError(f"Key '{old_key}' not found")
    write_safe(path, safe)


def set_valid_to(path: str, key: str, valid_to: str) -> None:
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    updated = False
    for fact in reversed(facts):
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            fact["valid_to"] = valid_to
            updated = True
            break
    if not updated:
        raise SafeError(f"No current fact for key '{key}'")
    write_safe(path, safe)


def remove_fact(path: str, key: str, *, all_versions: bool = False) -> None:
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    kept: List[Dict[str, Any]] = []
    removed = False
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        if fact.get("key") == key:
            if all_versions:
                removed = True
                continue
            if fact.get("valid_to") in (None, ""):
                removed = True
                continue
        kept.append(fact)
    if not removed:
        raise SafeError(f"Key '{key}' not found")
    safe["facts"] = kept
    write_safe(path, safe)


def add_variants(path: str, key: str, variants: List[str]) -> None:
    variants = [v for v in variants if isinstance(v, str) and v]
    if not variants:
        return
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    for fact in reversed(facts):
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            fact_variants = fact.setdefault("variants", [])
            if not isinstance(fact_variants, list):
                fact_variants = []
            for variant in variants:
                if variant not in fact_variants:
                    fact_variants.append(variant)
            fact["variants"] = fact_variants
            write_safe(path, safe)
            return
    raise SafeError(f"No current fact for key '{key}'")


def remove_variants(path: str, key: str, variants: List[str]) -> None:
    targets = {v for v in variants if isinstance(v, str) and v}
    if not targets:
        return
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    for fact in reversed(facts):
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            fact_variants = fact.get("variants")
            if not isinstance(fact_variants, list):
                fact_variants = []
            new_variants = [v for v in fact_variants if v not in targets]
            fact["variants"] = new_variants
            write_safe(path, safe)
            return
    raise SafeError(f"No current fact for key '{key}'")


def current_facts(safe: Dict[str, Any], key_filter: Optional[str] = None) -> List[Dict[str, Any]]:
    facts = safe.get("facts")
    if not isinstance(facts, list):
        return []
    result: List[Dict[str, Any]] = []
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        if key_filter and fact.get("key") != key_filter:
            continue
        if fact.get("valid_to") not in (None, ""):
            continue
        result.append(fact)
    return result


def get_current_value(safe: Dict[str, Any], key: str) -> Optional[str]:
    for fact in reversed(safe.get("facts", [])):
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            value = fact.get("canonical_value")
            if isinstance(value, str):
                return value
    return None


def _load_suppressors(path: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {
            "mask_types": {
                "emails": True,
                "phones": True,
                "ibans": True,
                "tax_ids": True,
                "addresses": False,
            },
            "mask_names": [],
            "domains_to_mask": [],
            "custom_regex": [],
        }
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        return {}
    return data


def load_suppressors(repo_root: str) -> Dict[str, Any]:
    path = os.path.join(repo_root, SUPPRESSORS_PATH)
    return _load_suppressors(path)


def _variants_for_key(fact: Dict[str, Any]) -> List[str]:
    variants = fact.get("variants") or []
    if not isinstance(variants, list):
        return []
    return [v for v in variants if isinstance(v, str) and v]


def _safe_value_map(safe: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    mapping: Dict[str, Dict[str, Any]] = {}
    facts = safe.get("facts")
    if not isinstance(facts, list):
        return mapping
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        key = fact.get("key", "")
        if not isinstance(key, str):
            continue
        canonical_value = fact.get("canonical_value")
        if not isinstance(canonical_value, str) or not canonical_value:
            continue
        placeholder = f"[{key.upper()}_PLACEHOLDER]"
        entry = mapping.setdefault(key, {"placeholder": placeholder, "values": []})
        values = entry["values"]
        expanded = []
        for val in [canonical_value, * _variants_for_key(fact)]:
            expanded.extend(_expand_value_forms(val))
        values.extend(expanded)
        entry["values"] = _unique(values)
    return mapping




def _replace_literals(text: str, value: str, placeholder: str) -> Tuple[str, bool, List[str]]:
    if not value:
        return text, False, []
    literal = re.compile(re.escape(value), re.IGNORECASE)
    matches = list(literal.finditer(text))
    new_text = literal.sub(placeholder, text)
    if matches:
        return new_text, True, [m.group(0) for m in matches]
    loose = _build_loose_pattern(value)
    if not loose:
        return text, False, []
    matches = list(loose.finditer(text))
    new_text = loose.sub(placeholder, text)
    return new_text, bool(matches), [m.group(0) for m in matches]


def redact(
    text: str,
    safe: Dict[str, Any],
    suppressors: Dict[str, Any],
    mask: Optional[Set[str]] = None,
) -> Tuple[str, List[str], List[Dict[str, str]]]:
    if not text:
        return text, [], []
    generic_keys = set(GENERIC_PLACEHOLDERS.keys())
    enabled_generic = generic_keys if mask is None else set(mask) & generic_keys
    result = text
    applied: List[str] = []
    details: List[Dict[str, str]] = []

    safe_values = _safe_value_map(safe)
    for key, entry in safe_values.items():
        placeholder = entry["placeholder"]
        values = entry.get("values", [])
        for value in sorted(set(values), key=len, reverse=True):
            if not value:
                continue
            result, changed, matches = _replace_literals(result, value, placeholder)
            if changed:
                applied.append(f"safe:{key}")
                for m in matches:
                    details.append({"tag": f"safe:{key}", "match": m, "placeholder": placeholder})

    mask_cfg = suppressors.get("mask_types") if isinstance(suppressors, dict) else {}
    mask_types = {
        "emails": mask_cfg.get("emails", True) if isinstance(mask_cfg, dict) else True,
        "phones": mask_cfg.get("phones", True) if isinstance(mask_cfg, dict) else True,
        "ibans": mask_cfg.get("ibans", True) if isinstance(mask_cfg, dict) else True,
        "tax_ids": mask_cfg.get("tax_ids", True) if isinstance(mask_cfg, dict) else True,
        "addresses": mask_cfg.get("addresses", False) if isinstance(mask_cfg, dict) else False,
    }

    generic_targets = {
        "iban": mask_types["ibans"],
        "email": mask_types["emails"],
        "phone": mask_types["phones"],
        "tax_id": mask_types["tax_ids"],
        "address": mask_types["addresses"],
    }

    for key, enabled in generic_targets.items():
        if not enabled or key not in enabled_generic:
            continue
        pattern = GENERIC_PATTERNS[key]
        placeholder = GENERIC_PLACEHOLDERS.get(key, GENERIC_PLACEHOLDERS["custom"])
        result, changed = _replace_generic_matches(result, key, pattern, placeholder, details)
        if changed:
            applied.append(f"generic:{key}")

    # Mask literal names
    for name in suppressors.get("mask_names", []) if isinstance(suppressors, dict) else []:
        if isinstance(name, str) and name:
            placeholder = GENERIC_PLACEHOLDERS.get("name", GENERIC_PLACEHOLDERS["custom"])
            result, changed, matches = _replace_literals(result, name, placeholder)
            if changed:
                applied.append("name")
                for m in matches:
                    details.append({"tag": "name", "match": m, "placeholder": placeholder})

    # Mask domains within emails
    for domain in suppressors.get("domains_to_mask", []) if isinstance(suppressors, dict) else []:
        if isinstance(domain, str) and domain:
            placeholder = GENERIC_PLACEHOLDERS.get("email", GENERIC_PLACEHOLDERS["email"])
            pattern = re.escape(domain)
            matches = list(re.finditer(pattern, result, flags=re.IGNORECASE))
            if matches:
                result = re.sub(pattern, placeholder, result, flags=re.IGNORECASE)
                applied.append("domain")
                for m in matches:
                    details.append({"tag": "domain", "match": m.group(0), "placeholder": placeholder})

    # Custom regex replacements
    for pattern_text in suppressors.get("custom_regex", []) if isinstance(suppressors, dict) else []:
        if isinstance(pattern_text, str) and pattern_text:
            try:
                pattern = re.compile(pattern_text)
            except re.error:
                continue
            placeholder = GENERIC_PLACEHOLDERS.get("custom")
            matches = list(pattern.finditer(result))
            if matches:
                result = pattern.sub(placeholder, result)
                applied.append("custom")
                for m in matches:
                    details.append({"tag": "custom", "match": m.group(0), "placeholder": placeholder})

    normalized_safe = {
        key: [_normalize_detection_text(val) for val in entry.get("values", []) if isinstance(val, str) and val]
        for key, entry in safe_values.items()
    }
    norm_result = _normalize_detection_text(result)
    _leak_check(result, norm_result, safe_values, normalized_safe, generic_targets)
    return result, applied, details


def _leak_check(
    raw_text: str,
    normalized_text: str,
    safe_map: Dict[str, Dict[str, Any]],
    normalized_safe: Dict[str, List[str]],
    generic_targets: Dict[str, bool],
) -> None:
    leak_details: List[str] = []
    for key, normalized_values in normalized_safe.items():
        for value in normalized_values:
            if value and value in normalized_text:
                entry = safe_map.get(key) or {}
                candidates = entry.get("values", []) if isinstance(entry, dict) else []
                snippet = None
                for candidate in candidates:
                    pattern = _build_loose_pattern(candidate) or re.compile(re.escape(candidate), re.IGNORECASE)
                    match = pattern.search(raw_text)
                    if match:
                        snippet = match.group(0)
                        break
                leak_details.append(f"safe:{key} -> '{snippet or value}'")
                break
    for key, enabled in generic_targets.items():
        if not enabled:
            continue
        pattern = GENERIC_PATTERNS[key]
        match = pattern.search(raw_text)
        if match:
            snippet = match.group(0)
            if key == "iban" and not _should_mask_iban(snippet):
                continue
            if key == "phone" and not _should_mask_phone(snippet):
                continue
            leak_details.append(f"generic:{key} -> '{snippet}'")
    if leak_details:
        raise SafeError("redaction leak detected:\n  " + "\n  ".join(leak_details))
