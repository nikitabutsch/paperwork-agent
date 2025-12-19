import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from paperwork.cli import _parse_update_flags
from paperwork.security import load_suppressors


def test_parse_update_flags_defaults(monkeypatch):
    monkeypatch.delenv("PAPERWORK_FORCE_ALL", raising=False)
    monkeypatch.delenv("PAPERWORK_PRIVACY", raising=False)
    flags = _parse_update_flags(None)
    assert flags == {"reprocess_all": False, "privacy": True, "file_filter": None}


def test_parse_update_flags_env_overrides(monkeypatch):
    monkeypatch.setenv("PAPERWORK_FORCE_ALL", "1")
    monkeypatch.setenv("PAPERWORK_PRIVACY", "off")
    flags = _parse_update_flags([])
    assert flags["reprocess_all"] is True
    assert flags["privacy"] is False


def test_parse_update_flags_cli_options(monkeypatch):
    monkeypatch.delenv("PAPERWORK_FORCE_ALL", raising=False)
    monkeypatch.delenv("PAPERWORK_PRIVACY", raising=False)
    flags = _parse_update_flags(["--privacy", "off", "--all"])
    assert flags == {"reprocess_all": True, "privacy": False, "file_filter": None}


def test_parse_update_flags_invalid_option():
    with pytest.raises(SystemExit) as exc:
        _parse_update_flags(["--unknown"])
    assert exc.value.code == 2


def test_load_suppressors_defaults(tmp_path):
    result = load_suppressors(str(tmp_path))
    assert result["mask_types"]["emails"] is True
    assert result["mask_types"]["ibans"] is True
    assert result["mask_types"]["addresses"] is False


def test_load_suppressors_reads_file(tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    payload = """mask_types:\n  emails: false\nmask_names:\n  - Alice Example\n"""
    (config_dir / "suppressors.yaml").write_text(payload, encoding="utf-8")

    result = load_suppressors(str(tmp_path))
    assert result["mask_types"]["emails"] is False
    assert result["mask_names"] == ["Alice Example"]
