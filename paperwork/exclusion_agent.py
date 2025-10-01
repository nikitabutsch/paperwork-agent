import json
import os
import time
from dataclasses import dataclass
from string import Template
from typing import Dict, List, Set, TypedDict

from langgraph.graph import END, StateGraph

from .exclusions import ALLOWED_PREDICATE_KEYS, parse_rules_yaml


PROMPT_FILENAME = "exclusions_nl_to_yaml.txt"


@dataclass
class AgentResult:
    yaml: str
    review_message: str
    rules: List[Dict[str, object]]
    summary: Dict[str, object]


class AgentState(TypedDict, total=False):
    prompt: str
    base_prompt: str
    yaml: str
    review_message: str
    rules: List[Dict[str, object]]
    decision: str
    feedback: str
    iteration: int


def _load_prompt(repo_root: str) -> str:
    prompts_dir = os.path.join(repo_root, "prompts")
    path = os.path.join(prompts_dir, PROMPT_FILENAME)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _guard_yaml_size(text: str, *, max_bytes: int = 20_000, max_lines: int = 500) -> None:
    if len(text.encode("utf-8")) > max_bytes:
        raise RuntimeError("Generated YAML exceeds maximum size")
    if text.count("\n") + 1 > max_lines:
        raise RuntimeError("Generated YAML has too many lines")


def _call_openai(prompt: str, *, max_attempts: int = 3, timeout: float = 20.0) -> str:
    from openai import OpenAI

    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    base_url = os.environ.get("OPENAI_BASE_URL")
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY must be set for exclusion suggestions")

    kwargs: Dict[str, str] = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url

    client = OpenAI(**kwargs)
    seed_env = os.getenv("OPENAI_SEED", "0")
    try:
        seed = int(seed_env) if seed_env else 0
    except ValueError:
        seed = 0

    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        for response_format in (
            {
                "type": "json_schema",
                "json_schema": {
                    "name": "yaml_text_wrapper",
                    "schema": {
                        "type": "object",
                        "properties": {"yaml": {"type": "string"}},
                        "required": ["yaml"],
                        "additionalProperties": False,
                    },
                },
            },
            {"type": "json_object"},
        ):
            try:
                completion = client.chat.completions.create(
                    model=model,
                    temperature=0,
                    response_format=response_format,
                    messages=[
                        {
                            "role": "system",
                            "content": "You are a planner converting natural language requests into YAML exclusion rules.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=800,
                    timeout=timeout,
                    seed=seed if seed else None,
                )
                content = completion.choices[0].message.content
                if not content:
                    raise RuntimeError("Empty response from model")
                data = content if isinstance(content, dict) else json.loads(content)
                yaml_text = data.get("yaml", "")
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                yaml_text = ""
                continue
        else:
            last_error = last_error or RuntimeError("OpenAI response parsing failed")
            if attempt == max_attempts:
                raise RuntimeError("OpenAI request failed") from last_error
            backoff = min(4.0, 0.5 * (2 ** (attempt - 1)))
            time.sleep(backoff)
            continue
        if yaml_text:
            break
    else:
        raise RuntimeError("OpenAI request failed") from last_error

    if not isinstance(yaml_text, str):
        raise RuntimeError("Model response missing YAML text")
    cleaned = yaml_text.lstrip("\ufeff").strip()
    if cleaned.startswith("```"):
        fenced = cleaned.splitlines()
        if fenced and fenced[0].lower().startswith("```yaml"):
            fenced = fenced[1:]
        elif fenced and fenced[0].lower().startswith("```yml"):
            fenced = fenced[1:]
        if fenced and fenced[-1].strip() == "```":
            fenced = fenced[:-1]
        cleaned = "\n".join(fenced).strip()
    _guard_yaml_size(cleaned)
    return cleaned


def _llm_node(state: AgentState) -> AgentState:
    yaml_text = _call_openai(state["prompt"])
    try:
        rules = parse_rules_yaml(yaml_text)
    except ValueError as exc:
        raise RuntimeError(f"Generated YAML failed validation: {exc}") from exc
    next_state: AgentState = dict(state)
    next_state["yaml"] = yaml_text
    next_state["rules"] = rules
    next_state["iteration"] = state.get("iteration", 0) + 1
    return next_state


def _review_node(state: AgentState) -> AgentState:
    next_state: AgentState = dict(state)
    decision = state.get("decision", "pending")
    iteration = state.get("iteration", 0)
    feedback = state.get("feedback")
    base_prompt = state.get("base_prompt", state.get("prompt", ""))

    if decision == "reject" and iteration == 1:
        augmented = base_prompt
        if feedback:
            augmented = f"{base_prompt}\n\nExisting reviewer feedback to consider:\n{feedback.strip()}"
        next_state["prompt"] = augmented
        next_state["decision"] = "retry"
    elif decision == "retry":
        next_state["decision"] = "pending"
    else:
        next_state["decision"] = decision

    next_state["review_message"] = "Review required before applying generated exclusions."
    return next_state


_graph = StateGraph(AgentState)
_graph.add_node("llm", _llm_node)
_graph.add_node("review", _review_node)
_graph.set_entry_point("llm")
_graph.add_edge("llm", "review")
_graph.add_conditional_edges(
    "review",
    lambda s: s.get("decision", "pending"),
    {
        "approve": END,
        "reject": "llm",
        "retry": "llm",
        "pending": END,
    },
)
_compiled_graph = _graph.compile()


def _summarize_rules(rules: List[Dict[str, object]]) -> Dict[str, object]:
    predicates: Set[str] = set()
    for rule in rules:
        for key in ALLOWED_PREDICATE_KEYS:
            if key in rule:
                predicates.add(key)
                break
    return {
        "rules_count": len(rules),
        "predicates_used": sorted(predicates),
    }


def generate_rules_yaml(
    repo_root: str,
    nl_request: str,
    *,
    sample_paths: List[str],
    existing_rule_count: int,
    decision: str | None = None,
    feedback: str | None = None,
    folder_overview: str | None = None,
    previous_yaml: str | None = None,
) -> AgentResult:
    prompt_template = _load_prompt(repo_root)
    capped_samples = sample_paths[:30]
    sample_lines = "\n".join(f"- {path}" for path in capped_samples)
    template = Template(prompt_template)
    base_prompt = template.safe_substitute(
        request=nl_request.strip(),
        sample_paths=sample_lines,
        existing_rules=str(existing_rule_count),
        feedback="",
        folder_overview=folder_overview or "(no folder overview)",
        previous_rules=previous_yaml.strip() if previous_yaml else "(none)",
    )

    prompt = base_prompt

    initial_state: AgentState = {
        "prompt": prompt,
        "base_prompt": base_prompt,
        "decision": decision or "pending",
        "feedback": feedback or "",
        "iteration": 0,
    }

    result_state = _compiled_graph.invoke(initial_state)
    yaml_text = result_state.get("yaml", "")
    review_message = result_state.get("review_message", "")
    rules = result_state.get("rules", [])
    if not yaml_text:
        raise RuntimeError("Model did not return YAML text")
    summary = _summarize_rules(rules)
    return AgentResult(yaml=yaml_text, review_message=review_message, rules=rules, summary=summary)
