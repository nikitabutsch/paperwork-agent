import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from paperwork.cli import update


def _raise_build_summary(*_args, **_kwargs):
    raise RuntimeError("no llm")


def test_update_pipeline_stub_fallback(tmp_path, monkeypatch):
    repo_root = tmp_path
    data_dir = repo_root / "data" / "letters"
    data_dir.mkdir(parents=True)
    pdf_path = data_dir / "welcome.pdf"
    pdf_path.write_bytes(b"fake-pdf-content")

    (repo_root / "config.json").write_text(
        json.dumps(
            {
                "data_dir": "data",
                "derived_dir": "derived",
                "ocr_provider": "stub",
                "text_provider": "stub",
            }
        ),
        encoding="utf-8",
    )

    derived_dir = repo_root / "derived"

    monkeypatch.setattr("paperwork.update_pipeline.build_summary", _raise_build_summary)
    monkeypatch.setenv("PAPERWORK_FORCE_ALL", "1")
    monkeypatch.setenv("PAPERWORK_PRIVACY", "off")

    update(str(repo_root), None)

    summary_path = derived_dir / "summaries" / "letters" / "welcome.json"
    text_path = derived_dir / "text" / "letters" / "welcome.txt"
    profile_path = derived_dir / "profiles" / "letters.json"
    identity_path = derived_dir / "profiles" / "identity.json"
    events_path = derived_dir / "events.jsonl"
    index_path = derived_dir / "index.json"

    assert summary_path.is_file()
    assert text_path.is_file()
    assert profile_path.is_file()
    assert identity_path.is_file()
    assert events_path.is_file()
    assert index_path.is_file()

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["provenance"]["type"] == "summary_stub_from_text"
    assert summary["source"] == "welcome.pdf"

    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(evt["event"] == "summary_error" for evt in events)
    assert any(evt["event"] == "processed" for evt in events)

    # Second run without changes should short-circuit, keeping existing outputs intact
    monkeypatch.setattr("paperwork.update_pipeline.build_summary", _raise_build_summary)
    update(str(repo_root), None)
    post_events = events_path.read_text(encoding="utf-8").splitlines()
    assert post_events

    # No new summaries created; stub remains unchanged
    summary_after = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary_after == summary
