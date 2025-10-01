import json
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from paperwork.sensitive import (
    SafeError,
    add_sources,
    add_variants,
    append_fact,
    ensure_safe,
    load_safe,
    remove_fact,
    remove_variants,
    rename_fact,
    set_valid_to,
)


def _prepare_safe(tmp_path):
    derived_dir = tmp_path / "derived"
    safe_path = ensure_safe(str(derived_dir))
    assert os.path.isfile(safe_path)
    return safe_path


def _facts(path):
    data = load_safe(path)
    return data["facts"]


EXPECTED_META = {"owner": "", "version": 1}


def test_ensure_safe_creates_minimal_file(tmp_path):
    safe_path = _prepare_safe(tmp_path)
    with open(safe_path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    assert payload["meta"] == EXPECTED_META
    assert payload["facts"] == []


def test_append_fact_closes_previous_versions(tmp_path):
    safe_path = _prepare_safe(tmp_path)
    first = {
        "key": "iban_home",
        "canonical_value": "DE991234",
        "variants": ["DE99 1234"],
        "valid_from": "2024-01-01",
    }
    append_fact(safe_path, first)

    second = {
        "key": "iban_home",
        "canonical_value": "DE991234NEW",
        "valid_from": "2024-02-01",
    }
    append_fact(safe_path, second)

    facts = _facts(safe_path)
    assert len(facts) == 2
    assert facts[0]["valid_to"] == "2024-02-01"
    assert facts[1]["valid_to"] in (None, "")
    assert facts[1]["canonical_value"] == "DE991234NEW"
    # canonical value is always included as variant
    assert "DE991234NEW" in facts[1]["variants"]


@pytest.mark.parametrize("rename_to", ["iban_main", "iban_main".upper()])
def test_variant_and_source_mutations(tmp_path, rename_to):
    safe_path = _prepare_safe(tmp_path)
    append_fact(
        safe_path,
        {
            "key": "iban_home",
            "canonical_value": "DE991234",
            "variants": ["DE99 1234"],
            "valid_from": "2024-01-01",
        },
    )

    add_variants(safe_path, "iban_home", ["DE99-1234", "DE99 1234"])  # duplicate ignored
    remove_variants(safe_path, "iban_home", ["DE99 1234"])
    add_sources(
        safe_path,
        "iban_home",
        [
            {"doc_id": "bafoeg/doc.pdf", "page": 2, "quote": "account number"},
            {"doc_id": "tax/doc.pdf"},
        ],
    )
    set_valid_to(safe_path, "iban_home", "2024-12-31")
    rename_fact(safe_path, "iban_home", rename_to)

    facts = _facts(safe_path)
    assert len(facts) == 1
    fact = facts[0]
    assert fact["key"] == rename_to
    # Variants keep canonical value and newly added form minus removed one
    assert sorted(fact["variants"]) == sorted({"DE991234", "DE99-1234"})
    assert fact["valid_to"] == "2024-12-31"
    assert fact["sources"] == [
        {"doc_id": "bafoeg/doc.pdf", "page": 2, "quote": "account number"},
        {"doc_id": "tax/doc.pdf"},
    ]


def test_remove_fact_scopes_versions(tmp_path):
    safe_path = _prepare_safe(tmp_path)
    append_fact(
        safe_path,
        {
            "key": "email_primary",
            "canonical_value": "primary@example.com",
            "valid_from": "2023-01-01",
        },
    )
    append_fact(
        safe_path,
        {
            "key": "email_primary",
            "canonical_value": "new@example.com",
            "valid_from": "2024-01-01",
        },
    )

    remove_fact(safe_path, "email_primary", all_versions=False)
    facts = _facts(safe_path)
    assert len(facts) == 1
    # historical entry remains with closed validity window
    assert facts[0]["canonical_value"] == "primary@example.com"
    assert facts[0]["valid_to"] == "2024-01-01"

    remove_fact(safe_path, "email_primary", all_versions=True)
    facts = _facts(safe_path)
    assert facts == []


def test_remove_fact_missing_key_raises(tmp_path):
    safe_path = _prepare_safe(tmp_path)
    with pytest.raises(SafeError):
        remove_fact(safe_path, "does_not_exist")
