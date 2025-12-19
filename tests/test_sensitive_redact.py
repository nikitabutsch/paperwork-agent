import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from paperwork.security import SafeError, redact


def _safe_payload(facts):
    return {"meta": {}, "facts": facts}


def _suppressor_payload(**mask_types):
    defaults = {"emails": True, "phones": True, "ibans": True, "tax_ids": True, "addresses": False}
    defaults.update(mask_types)
    return {"mask_types": defaults, "mask_names": [], "domains_to_mask": [], "custom_regex": []}


def test_redact_replaces_safe_values_and_reports_details():
    safe = _safe_payload(
        [
            {
                "key": "iban_home",
                "canonical_value": "DE99123456789000000000",
                "variants": ["DE99 1234 5678 9000 0000 0000"],
                "valid_from": "2024-01-01",
                "valid_to": None,
                "sources": [],
            }
        ]
    )
    suppressors = _suppressor_payload(emails=False, phones=False)
    text = "Payment IBAN: DE99 1234 5678 9000 0000 0000"

    redacted, applied, details = redact(text, safe, suppressors)

    assert "[IBAN_HOME]" in redacted
    assert "DE99 1234" not in redacted
    assert "safe:iban_home" in applied
    assert any(d["tag"] == "safe:iban_home" and d["placeholder"] == "[IBAN_HOME]" for d in details)


def test_redact_applies_generic_masks_and_optional_name():
    safe = _safe_payload([])
    suppressors = {
        "mask_types": {"emails": True, "phones": False, "ibans": True, "tax_ids": True, "addresses": False},
        "mask_names": ["John Doe"],
        "domains_to_mask": ["example.org"],
        "custom_regex": [r"\bSECRET-\d+\b"],
    }
    text = "Contact John Doe via user@example.com from example.org. REF SECRET-1234. Call +49 123 4567."
    
    redacted, applied, details = redact(text, safe, suppressors)
    
    # Names, emails, phones should be masked
    assert "John Doe" not in redacted

    redacted, applied, details = redact(text, safe, suppressors)

    assert "[EMAIL_PLACEHOLDER]" in redacted
    assert "user@example.com" not in redacted
    assert "Max Mustermann" not in redacted
    assert "+49 123 4567" in redacted  # phones disabled
    assert "SECRET-1234" not in redacted
    assert any(tag.startswith("generic:") for tag in applied if tag.startswith("generic"))
    assert "name" in applied
    assert any(detail["tag"] == "domain" for detail in details)


def test_redact_leak_detection_triggers_when_masking_restricted():
    safe = _safe_payload([])
    suppressors = _suppressor_payload()
    text = "Reach me at agent@example.com"

    with pytest.raises(SafeError) as exc:
        redact(text, safe, suppressors, mask={"iban"})

    assert "generic:email" in str(exc.value)
