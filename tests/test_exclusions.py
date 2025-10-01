import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from paperwork.exclusions import compile_rules, evaluate_rule_matches, match_rule, parse_rules_yaml


def test_compile_and_match_glob():
    yaml_text = """
rules:
  - description: Exclude January documents in BAföG
    path_glob: "bafoeg/*/jan/**"
"""
    specs = parse_rules_yaml(yaml_text)
    rules = compile_rules(specs)
    assert match_rule("bafoeg/2024-25/jan/doc.pdf", rules) is not None
    assert match_rule("bafoeg/2024-25/feb/doc.pdf", rules) is None


def test_compile_and_match_regex():
    yaml_text = """
rules:
  - description: drop drafts
    filename_regex: '^draft_.*\\.pdf$'
    case_sensitive: false
"""
    specs = parse_rules_yaml(yaml_text)
    rules = compile_rules(specs)
    assert match_rule("staat/2024/draft_plan.pdf", rules) is not None
    assert match_rule("staat/2024/plan.pdf", rules) is None


def test_parse_invalid_yaml():
    with pytest.raises(ValueError):
        parse_rules_yaml("rules: 123")


def test_evaluate_rule_matches(tmp_path):
    yaml_text = """
rules:
  - description: include drafts
    filename_regex: '^draft_.*\\.pdf$'
  - description: jan folders
    path_glob: 'bafoeg/*/jan/**'
"""
    specs = parse_rules_yaml(yaml_text)
    rules = compile_rules(specs)
    paths = [
        "staat/2024/draft_plan.pdf",
        "staat/2024/final.pdf",
        "bafoeg/2024-25/jan/doc.pdf",
        "bafoeg/2024-25/feb/doc.pdf",
    ]
    evaluations = evaluate_rule_matches(rules, paths)
    assert evaluations[0]["match_count"] == 1
    assert "staat/2024/draft_plan.pdf" in evaluations[0]["sample_matches"]
    assert evaluations[1]["match_count"] == 1
