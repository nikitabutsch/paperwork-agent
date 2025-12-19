import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from paperwork.security import SafeAwareLLM, SafeLLMError, SafeStore, Unmasker


SAFE_DATA = {
    "meta": {},
    "facts": [
        {
            "key": "iban_home",
            "canonical_value": "DE12 3456 7890 1234 5678 90",
            "variants": ["DE12345678901234567890", "de12 3456 7890"],
            "valid_from": "2024-01-01",
            "valid_to": None,
        },
        {
            "key": "tax_id_primary",
            "canonical_value": "12345678901",
            "variants": ["123 456 789 01"],
            "valid_from": "2023-01-01",
            "valid_to": None,
        },
    ],
}


def test_masking_idempotent_and_longest_match():
    store = SafeStore.from_data(SAFE_DATA)
    text = "IBAN: DE12 3456 7890 1234 5678 90 and trimmed DE12345678901234567890"
    masked_once, placeholders_once, _ = store.mask_text(text)
    masked_twice, placeholders_twice, _ = store.mask_text(masked_once)

    assert masked_once == masked_twice
    assert placeholders_once == ["[IBAN_HOME]"]
    assert placeholders_twice == []
    assert masked_once.count("[IBAN_HOME]") == 2
    assert "DE12 3456 7890 1234 5678 90" not in masked_once
    assert "DE12345678901234567890" not in masked_once
    assert "DE12" not in masked_once


def test_safe_aware_llm_masks_prompts_and_blocks_unmasked():
    store = SafeStore.from_data(SAFE_DATA)

    captured = {}

    def responder(**kwargs):
        captured.update(kwargs)
        return {
            "choices": [
                {"message": {"content": "All good [IBAN_HOME]"}},
            ]
        }

    llm = SafeAwareLLM(store, responder, name="test")
    messages = [{"role": "user", "content": "Pay to DE12 3456 7890 1234 5678 90"}]
    llm.chat_completion(messages=messages)

    sent_messages = captured["messages"]
    assert sent_messages[0]["content"] == "Pay to [IBAN_HOME]"

    def bad_responder(**kwargs):
        return {
            "choices": [
                {"message": {"content": "12345678901"}},
            ]
        }

    llm_bad = SafeAwareLLM(store, bad_responder, name="bad")
    with pytest.raises(SafeLLMError):
        llm_bad.chat_completion(messages=[{"role": "user", "content": "hello"}])


def test_safe_aware_llm_blocks_when_secrets_remain():
    class BrokenStore(SafeStore):
        def mask_text(self, text):  # type: ignore[override]
            return text, [], []

        def contains_secret(self, text):  # type: ignore[override]
            return True

    broken = BrokenStore([])

    def responder(**kwargs):
        return {"choices": []}

    llm = SafeAwareLLM(broken, responder)
    with pytest.raises(SafeLLMError):
        llm.chat_completion(messages=[{"role": "user", "content": "foo"}])


def test_unmasker_allows_only_whitelisted_components():
    store = SafeStore.from_data(SAFE_DATA)
    unmasker = Unmasker(store, ["mailer"])
    masked_text = "Please wire to [IBAN_HOME]"
    assert "DE12" in unmasker.unmask(masked_text, component="mailer")
    with pytest.raises(PermissionError):
        unmasker.unmask(masked_text, component="unknown")
