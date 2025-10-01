import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from paperwork.summaries_llm import validate_summary_envelope


def test_validate_minimal_envelope():
    payload = {
        "doc_id": "bafoeg/2024-25/sample",
        "category": "bafoeg",
        "pages": 1,
        "ocr_provider": "ocrmypdf",
        "extracted_at": "2025-09-30T00:00:00Z",
        "summary": {
            "context": {"metadata": {}, "notes": "", "dynamic": []},
        },
    }
    ok, errs = validate_summary_envelope(payload)
    assert ok, errs


