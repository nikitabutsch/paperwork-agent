import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

# --- Constants & Regex ---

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

class SafeError(RuntimeError):
    """Raised when safe operations fail."""

# --- Helper Functions ---

def _placeholder_for_key(key: str) -> str:
    upper = re.sub(r"[^A-Z0-9]", "_", key.upper())
    upper = re.sub(r"__+", "_", upper).strip("_")
    return f"[{upper}]" if upper else "[UNKNOWN]"

def _canonical_placeholder(key: str) -> str:
    return _placeholder_for_key(key)

def _today_str() -> str:
    return date.today().isoformat()

def _expand_value_forms(value: str) -> List[str]:
    forms = {value}
    stripped = value.strip()
    if stripped:
        forms.add(stripped)
    collapsed = re.sub(r"\s+", "", value)
    if collapsed:
        forms.add(collapsed)
    upper = value.upper()
    if upper:
        forms.add(upper)
    if stripped:
        forms.add(stripped.upper())
    if collapsed:
        forms.add(collapsed.upper())
    return [f for f in forms if f]

def _build_pattern(value: str) -> Optional[re.Pattern[str]]:
    collapsed = re.sub(r"[^A-Za-z0-9]", "", value)
    if len(collapsed) < 3:
        return None
    parts = [re.escape(char) for char in collapsed]
    pattern_text = r"[\s\-_]*".join(parts)
    return re.compile(pattern_text, re.IGNORECASE)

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

# --- File Operations ---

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

def load_suppressors(repo_root: str) -> Dict[str, Any]:
    import yaml
    defaults = {
        "mask_types": {"emails": True, "phones": True, "ibans": True, "tax_ids": True, "addresses": False},
        "mask_names": [],
        "domains_to_mask": [],
        "custom_regex": [],
    }
    path = os.path.join(repo_root, SUPPRESSORS_PATH)
    if not os.path.isfile(path):
        return defaults
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        # Merge with defaults
        merged = defaults.copy()
        if "mask_types" in data:
            merged["mask_types"].update(data["mask_types"])
        if "mask_names" in data:
            merged["mask_names"] = data["mask_names"]
        if "domains_to_mask" in data:
            merged["domains_to_mask"] = data["domains_to_mask"]
        if "custom_regex" in data:
            merged["custom_regex"] = data["custom_regex"]
        return merged
    except Exception:
        return defaults

# --- Fact Management ---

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
        raise SafeError(f"Key '{key}' not found (or already closed)")
    safe["facts"] = kept
    write_safe(path, safe)

def add_variants(path: str, key: str, new_variants: List[str]) -> None:
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    found = False
    for fact in reversed(facts):
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            current = fact.get("variants") or []
            if not isinstance(current, list):
                current = []
            for v in new_variants:
                if v and v not in current:
                    current.append(v)
            fact["variants"] = current
            found = True
            break
    if not found:
        raise SafeError(f"No current fact for key '{key}'")
    write_safe(path, safe)

def remove_variants(path: str, key: str, target_variants: List[str]) -> None:
    safe = load_safe(path)
    facts = safe.get("facts")
    if not isinstance(facts, list):
        raise SafeError("safe.json facts must be a list")
    found = False
    for fact in reversed(facts):
        if fact.get("key") == key and fact.get("valid_to") in (None, ""):
            current = fact.get("variants") or []
            if not isinstance(current, list):
                current = []
            fact["variants"] = [v for v in current if v not in target_variants]
            found = True
            break
    if not found:
        raise SafeError(f"No current fact for key '{key}'")
    write_safe(path, safe)

def current_facts(safe_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    facts = safe_data.get("facts") or []
    return [f for f in facts if isinstance(f, dict) and f.get("valid_to") in (None, "")]

# --- Redaction Logic ---

def redact(
    text: str,
    safe_data: Dict[str, Any],
    suppressors: Dict[str, Any],
    mask: Optional[Set[str]] = None,
) -> Tuple[str, Set[str], List[Dict[str, str]]]:
    if not text:
        return text, set(), []
    
    applied: Set[str] = set()
    details: List[Dict[str, str]] = []
    
    # Build SafeStore for known secrets
    store = SafeStore.from_data(safe_data)
    masked_text, _placeholders, safe_details = store.mask_text(text)
    
    for d in safe_details:
        d["tag"] = f"safe:{d['key']}"
        applied.add(f"safe:{d['key']}")
        details.append(d)
        
    # Apply generic patterns
    mask_types = suppressors.get("mask_types", {})
    
    plural_map = {
        "email": "emails",
        "phone": "phones",
        "iban": "ibans",
        "tax_id": "tax_ids",
        "address": "addresses",
    }

    for key, pattern in GENERIC_PATTERNS.items():
        plural = plural_map.get(key, key + "s")
        if not mask_types.get(plural, True):
             continue
             
        placeholder = GENERIC_PLACEHOLDERS.get(key, f"[{key.upper()}_PLACEHOLDER]")
        
        def repl(match: re.Match[str]) -> str:
            value = match.group(0)
            if key == "phone" and not _should_mask_phone(value):
                return value
            if key == "iban" and not _should_mask_iban(value):
                return value
            
            if mask is not None and key not in mask:
                raise SafeError(f"generic:{key} detected but not masked")

            applied.add(f"generic:{key}")
            details.append({"tag": f"generic:{key}", "match": value, "placeholder": placeholder})
            return placeholder

        masked_text = pattern.sub(repl, masked_text)

    # Mask names
    for name in suppressors.get("mask_names", []):
        if name and name in masked_text:
             masked_text = masked_text.replace(name, "[NAME_PLACEHOLDER]")
             applied.add("name")
             details.append({"tag": "name", "match": name, "placeholder": "[NAME_PLACEHOLDER]"})
             
    # Mask domains
    for domain in suppressors.get("domains_to_mask", []):
        if domain and domain in masked_text:
             masked_text = masked_text.replace(domain, "[DOMAIN_PLACEHOLDER]")
             applied.add("domain")
             details.append({"tag": "domain", "match": domain, "placeholder": "[DOMAIN_PLACEHOLDER]"})

    # Custom regex
    for pattern_str in suppressors.get("custom_regex", []):
        try:
            pattern = re.compile(pattern_str)
            def repl(match: re.Match[str]) -> str:
                value = match.group(0)
                applied.add("custom")
                details.append({"tag": "custom", "match": value, "placeholder": "[CUSTOM_PLACEHOLDER]"})
                return "[CUSTOM_PLACEHOLDER]"
            masked_text = pattern.sub(repl, masked_text)
        except re.error:
            pass

    return masked_text, applied, details

# --- SafeStore Class ---

@dataclass(frozen=True)
class _SecretEntry:
    key: str
    placeholder: str
    canonical: str
    matcher: re.Pattern[str]
    weight: int

class SafeStore:
    """Representation of secrets and stable placeholders from safe.json."""

    def __init__(self, entries: Sequence[_SecretEntry]) -> None:
        self._entries: List[_SecretEntry] = sorted(entries, key=lambda e: e.weight, reverse=True)
        self._placeholder_to_value: Dict[str, str] = {}
        self._placeholder_to_key: Dict[str, str] = {}
        for entry in entries:
            self._placeholder_to_key.setdefault(entry.placeholder, entry.key)
            self._placeholder_to_value.setdefault(entry.placeholder, entry.canonical)
        self._patterns: List[re.Pattern[str]] = [entry.matcher for entry in self._entries]

    @classmethod
    def from_data(cls, data: Dict[str, Any]) -> "SafeStore":
        facts = data.get("facts") if isinstance(data, dict) else None
        if not isinstance(facts, list):
            return cls([])
        entries: List[_SecretEntry] = []
        seen: set[str] = set()
        for fact in facts:
            if not isinstance(fact, dict):
                continue
            key = fact.get("key")
            canonical_value = fact.get("canonical_value")
            if not isinstance(key, str) or not key:
                continue
            if not isinstance(canonical_value, str) or not canonical_value.strip():
                continue
            placeholder = _canonical_placeholder(key)
            variants = fact.get("variants") if isinstance(fact.get("variants"), list) else []
            candidate_values: List[str] = [canonical_value]
            for variant in variants:
                if isinstance(variant, str):
                    candidate_values.append(variant)
            value_forms: set[str] = set()
            for candidate in candidate_values:
                value_forms.update(_expand_value_forms(candidate))
            for form in value_forms:
                normalized = re.sub(r"\s+", "", form).lower()
                if not normalized or normalized in seen:
                    continue
                pattern = _build_pattern(form)
                if not pattern:
                    continue
                seen.add(normalized)
                entries.append(
                    _SecretEntry(
                        key=key,
                        placeholder=placeholder,
                        canonical=canonical_value.strip(),
                        matcher=pattern,
                        weight=len(normalized),
                    )
                )
        return cls(entries)

    @classmethod
    def from_repo(cls, repo_root: str) -> "SafeStore":
        derived_dir = os.path.join(repo_root, "derived")
        try:
            safe_path = ensure_safe(derived_dir)
        except Exception:
            safe_path = os.path.join(derived_dir, "sensitive", "safe.json")
        data = load_safe(safe_path)
        return cls.from_data(data)

    def mask_text(self, text: str) -> Tuple[str, List[str], List[Dict[str, str]]]:
        if not text or not self._entries:
            return text, [], []
        result = text
        placeholders: List[str] = []
        details: List[Dict[str, str]] = []

        for entry in self._entries:
            def _replacer(match: re.Match[str]) -> str:
                placeholders.append(entry.placeholder)
                details.append({
                    "key": entry.key,
                    "placeholder": entry.placeholder,
                    "match": match.group(0),
                })
                return entry.placeholder

            result, count = entry.matcher.subn(_replacer, result)
            if count:
                logger.debug("Masked %d occurrence(s) for key %s", count, entry.key)

        if placeholders:
            # de-duplicate while preserving order
            seen: set[str] = set()
            placeholders = [p for p in placeholders if not (p in seen or seen.add(p))]
        return result, placeholders, details

    def contains_secret(self, text: str) -> bool:
        if not text:
            return False
        for pattern in self._patterns:
            if pattern.search(text):
                return True
        return False

    def unmask_text(self, text: str) -> str:
        if not text:
            return text
        result = text
        for placeholder, value in self._placeholder_to_value.items():
            result = result.replace(placeholder, value)
        return result

    def placeholder_for(self, key: str) -> str:
        return _canonical_placeholder(key)

    @property
    def placeholders(self) -> Iterable[str]:
        return self._placeholder_to_value.keys()

class SafeLLMError(RuntimeError):
    """Raised when an unsafe LLM operation is attempted."""

class SafeAwareLLM:
    """Wrapper enforcing safe-store masking before LLM invocations."""

    def __init__(self, safe_store: SafeStore, call_fn: Callable[..., Any], *, name: str = "llm") -> None:
        self.safe_store = safe_store
        self._call_fn = call_fn
        self.name = name

    def chat_completion(self, *, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> Any:
        masked_messages: List[Dict[str, Any]] = []
        redacted: set[str] = set()

        for message in messages:
            masked_message, placeholders = self._mask_message(message)
            redacted.update(placeholders)
            masked_messages.append(masked_message)

        if redacted:
            logger.info("SafeAwareLLM(%s) redacted placeholders: %s", self.name, sorted(redacted))

        response = self._call_fn(messages=masked_messages, **kwargs)
        self._scrub_response(response)
        return response

    def _mask_message(self, message: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        content = message.get("content")
        placeholders: List[str] = []
        masked_content = content

        if isinstance(content, str):
            masked_content, placeholders, _details = self.safe_store.mask_text(content)
            if self.safe_store.contains_secret(masked_content):
                logger.error("Blocking LLM call; unresolved secret detected in message role=%s", message.get("role"))
                raise SafeLLMError("Secrets detected in LLM prompt after masking")
        elif isinstance(content, list):
            new_content = []
            for part in content:
                if isinstance(part, dict) and "text" in part:
                    text = part.get("text", "")
                    masked, part_placeholders, _details = self.safe_store.mask_text(str(text))
                    if self.safe_store.contains_secret(masked):
                        logger.error("Blocking LLM call; unresolved secret detected in structured message role=%s", message.get("role"))
                        raise SafeLLMError("Secrets detected in LLM prompt after masking")
                    placeholders.extend(part_placeholders)
                    new_part = dict(part)
                    new_part["text"] = masked
                    new_content.append(new_part)
                else:
                    new_content.append(part)
            masked_content = new_content
        else:
            masked_content = content

        original = message.copy()
        original["content"] = masked_content
        return original, placeholders

    def _scrub_response(self, response: Any) -> None:
        for fragment in self._iter_response_texts(response):
            if self.safe_store.contains_secret(fragment):
                logger.error("Blocking LLM response containing secret fragment")
                raise SafeLLMError("Secrets detected in LLM response")

    def _iter_response_texts(self, response: Any) -> Iterable[str]:
        if response is None:
            return []
        texts: List[str] = []
        choices = getattr(response, "choices", None)
        if choices is None and isinstance(response, dict):
            choices = response.get("choices")
        if choices is not None:
            for choice in choices:
                message = getattr(choice, "message", None)
                if message is None and isinstance(choice, dict):
                    message = choice.get("message")
                content = getattr(message, "content", None)
                if content is None and isinstance(message, dict):
                    content = message.get("content")
                if isinstance(content, str):
                    texts.append(content)
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict):
                            text = part.get("text")
                            if isinstance(text, str):
                                texts.append(text)
        elif isinstance(response, str):
            texts.append(response)
        return texts

class Unmasker:
    def __init__(self, store: SafeStore, allowed_components: Iterable[str]):
        self.store = store
        self.allowed_components = set(allowed_components)

    def unmask(self, text: str, component: str) -> str:
        if component not in self.allowed_components:
            raise PermissionError(f"Component '{component}' is not allowed to unmask secrets.")
        return self.store.unmask_text(text)
