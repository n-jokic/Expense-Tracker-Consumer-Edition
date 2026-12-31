"""The local model answers planner calls with JSON of a fixed form and without
chance, and its context size is a setting (NJO-144). The model is a fake."""

import inspect
import json
import re
import sys
import types
from datetime import date

import pytest

import llm
from ai import orchestrator, prompts
from ai.providers.base import GenerationRequest, GenerationResult
from ai.providers.llama_cpp import LlamaCppProvider
from ai.router import parse_local_tool_json
from ai.tool_registry import TOOLS


class FakeLlama:
    """One token per word; answers with ``reply`` and records every call."""

    trained = 32768
    reply = "Fine."
    loads: list = []
    calls: list = []

    def __init__(self, **kwargs):
        self.loads.append(kwargs)
        self.context = kwargs["n_ctx"]
        self.metadata = {"general.architecture": "gemma3",
                         "gemma3.context_length": str(self.trained)}

    def n_ctx(self):
        return self.context

    def tokenize(self, text):
        return text.split()

    def create_chat_completion(self, **kwargs):
        self.calls.append(kwargs)
        return {"choices": [{"message": {"content": self.reply}}]}


@pytest.fixture()
def settings(tmp_path, monkeypatch):
    class Model(FakeLlama):
        loads, calls = [], []

    monkeypatch.setitem(sys.modules, "llama_cpp", types.SimpleNamespace(
        Llama=Model, LlamaGrammar=types.SimpleNamespace(from_string=lambda text: ("grammar", text))))
    monkeypatch.setattr(llm, "_local_cache", ())
    monkeypatch.setattr(llm, "_last_result", None)
    path = tmp_path / "model.gguf"
    path.write_bytes(b"GGUF")
    return {"ai_provider": "local", "ai_local_model": str(path)}


def _model():
    return sys.modules["llama_cpp"].Llama


# ── JSON answers ─────────────────────────────────────────────────────────────

def test_a_json_call_has_no_chance_and_follows_the_grammar(settings):
    provider = LlamaCppProvider(settings)
    provider.generate(GenerationRequest("s", "u", wants_json=True, json_grammar="root ::= x"))
    provider.generate(GenerationRequest("s", "u", wants_json=True))
    provider.generate(GenerationRequest("s", "u"))
    planner, any_json, prose = _model().calls
    assert planner["temperature"] == any_json["temperature"] == 0
    assert planner["grammar"] == ("grammar", "root ::= x")
    assert any_json["response_format"] == {"type": "json_object"}
    assert prose["temperature"] == 0.7
    assert "grammar" not in prose and "response_format" not in prose
    assert provider.capabilities.json_schema is False


@pytest.mark.parametrize("answers", [
    ["not json", "still not json"],                                    # repair of the format
    ['{"tool": "loan_scenario", "arguments": {}}', "not json"],        # repair of the arguments
])
def test_every_planner_call_of_ask_sends_the_grammar(monkeypatch, answers):
    seen, left = [], iter(answers)

    class Provider:
        def generate(self, request):
            seen.append(request)
            return GenerationResult(next(left))

    monkeypatch.setattr(orchestrator, "_get_provider", lambda settings: Provider())
    orchestrator.orchestrate(1, "Tell me about my loan plans", {}, offer_changes=True)
    assert len(seen) == 2
    assert all(request.wants_json for request in seen)
    assert all(request.json_grammar == prompts.planner_grammar(True) for request in seen)


def _pattern(grammar: str) -> re.Pattern:
    """The grammar as a regular expression. It has no recursion, and its
    character classes and repetitions are written the same way."""
    rules = dict(line.split(" ::= ", 1) for line in grammar.strip().splitlines())
    token = re.compile(r'"(?:\\.|[^"\\])*"|\[(?:\\.|[^\]\\])*\]|\{\d+(?:,\d+)?\}|[a-z][a-z-]*|[()|?]|\s+')

    def expand(rule: str) -> str:
        parts, position = [], 0
        while position < len(rule):
            text = token.match(rule, position).group()
            position += len(text)
            if text[0] == '"':
                parts.append(re.escape(json.loads(text)))
            elif text[0].isalpha():
                parts.append(f"(?:{expand(rules[text])})")
            elif not text.isspace():
                parts.append("(?:" if text == "(" else text)
        return "".join(parts)

    return re.compile(expand(rules["root"]))


def _call(tool, **arguments):
    return json.dumps({"tool": tool, "arguments": arguments}, ensure_ascii=False)


@pytest.mark.parametrize("answer", [
    '{"tool": "__answer__"}', '{"tool":"debt_summary","arguments":{}}',
    '{\n  "tool": "budget_status",\n  "arguments": {\n    "year": 2026,\n    "month": 12\n  }\n}',
    # Any order, and every part can be missing: the app asks or fills it.
    _call("compare_periods", category="Dining Out", start_a="2025-04-01", end_a="2025-07-01",
          start_b="2024-04-01", end_b="2024-07-01"),
    _call("add_expense", amount=500, currency="RSD", description="hleb \"beli\"", date="2026-12-29",
          category="Groceries", subcategory="Bakery", notes=""),
    _call("aggregate_spending", year=2026, month=12, category=None),
    _call("update_expense", ref="E2", date="2026-12-29", category="Намирнице"),
    _call("loan_scenario", principal_eur=10000.5), _call("aggregate_spending"),
    _call("add_expense", notes="x" * 500),
])
def test_the_grammar_accepts_each_good_answer(answer):
    assert _pattern(prompts.planner_grammar(True)).fullmatch(answer)
    assert "__answer__" in answer or parse_local_tool_json(answer)


@pytest.mark.parametrize("answer", [
    "I would use budget_status.", '{"tool": "budget_status"}', '{"tool": "drop_table", "arguments": {}}',
    _call("budget_status", year="2026"), _call("budget_status", year=None), _call("budget_status", months=2),
    _call("budget_status", year=2026, month=1, day=1), '{"tool": "budget_status", "arguments": {"year": 007}}',
    _call("budget_runway", period_start="December"), _call("search_transactions", query="x" * 201),
    '{"tool": "search_transactions", "arguments": {"query": "two\nlines"}}',  # not valid JSON
    _call("delete_expense", ref="E1", confirm=True), _call("delete_expense", expense_id="1"),
])
def test_the_grammar_refuses_each_bad_answer(answer):
    assert not _pattern(prompts.planner_grammar(True)).fullmatch(answer)


@pytest.mark.parametrize("offer_changes", [False, True])
def test_the_grammar_has_every_argument_of_the_prompt(offer_changes):
    pattern = _pattern(prompts.planner_grammar(offer_changes))
    values = ("text", 1, "2026-12-30", True, {"amount": 1.5})
    for line in prompts.planner_tool_reference(offer_changes).splitlines():
        name, arguments = line.rstrip(")").split("(")
        assert pattern.fullmatch(_call(name))
        for argument in filter(None, arguments.replace("optional: ", "").split(", ")):
            accepted = [value for value in values if pattern.fullmatch(_call(name, **{argument: value}))]
            assert accepted, (name, argument)
            if not offer_changes:  # the functions say which type they take
                annotation = inspect.signature(TOOLS[name]).parameters[argument].annotation
                assert {"int": 1, "float": 1, "bool": True, "dict": {"amount": 1.5}}.get(
                    str(annotation).split(" | ")[0], accepted[0]) in accepted, (name, argument)


# ── Context size ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("stored, used", [
    (None, 4096), (8192, 8192), (2048, 2048), (5000, 4096), ("x", 4096)])
def test_the_context_size_is_a_setting(settings, stored, used):
    settings["ai_local_context"] = stored
    provider = LlamaCppProvider(settings)
    assert provider.capabilities.max_context == used
    assert provider.generate(GenerationRequest("s", "u")).text == "Fine."
    assert [load["n_ctx"] for load in _model().loads] == [used]
    assert provider.capabilities.max_context == used


def test_a_new_context_size_loads_the_model_again(settings):
    for size in (4096, 4096, 8192):
        settings["ai_local_context"] = size
        assert LlamaCppProvider(settings).generate(GenerationRequest("s", "u")).text
    assert [load["n_ctx"] for load in _model().loads] == [4096, 8192]


def test_the_old_model_is_released_before_the_new_one_is_loaded(settings, monkeypatch):
    held = []
    load = _model().__init__
    monkeypatch.setattr(_model(), "__init__", lambda self, **kwargs: (
        held.append(llm._local_cache), load(self, **kwargs))[1])
    for size in (4096, 8192):
        LlamaCppProvider({**settings, "ai_local_context": size}).generate(GenerationRequest("s", "u"))
    assert held == [(), ()]


def test_after_a_failed_gpu_start_the_model_is_loaded_once(settings, monkeypatch):
    class NoGpu(_model()):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            if kwargs["n_gpu_layers"]:
                raise RuntimeError("no Vulkan")

    monkeypatch.setattr(sys.modules["llama_cpp"], "Llama", NoGpu)
    provider = LlamaCppProvider(settings)
    for _ in range(4):
        assert provider.generate(GenerationRequest("s", "u")).text == "Fine."
    assert [load["n_gpu_layers"] for load in NoGpu.loads] == [-1, 0]

    settings["ai_local_context"] = 8192
    provider.generate(GenerationRequest("s", "u"))
    settings["ai_local_gpu_layers"] = 20  # the user asks for the GPU again
    provider.generate(GenerationRequest("s", "u"))
    other = llm.Path(settings["ai_local_model"]).with_name("other.gguf")
    other.write_bytes(b"GGUF")
    settings["ai_local_model"] = str(other)
    provider.generate(GenerationRequest("s", "u"))
    provider.generate(GenerationRequest("s", "u"))
    assert [(load["n_gpu_layers"], load["n_ctx"], load["model_path"][-10:]) for load in NoGpu.loads[2:]] == [
        (-1, 8192, "model.gguf"), (0, 8192, "model.gguf"), (20, 8192, "model.gguf"),
        (0, 8192, "model.gguf"), (20, 8192, "other.gguf"), (0, 8192, "other.gguf")]


def test_the_cpu_fallback_keeps_the_context_size(settings, monkeypatch):
    class NoGpu(_model()):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            if kwargs["n_gpu_layers"]:
                raise RuntimeError("no Vulkan")

    monkeypatch.setattr(sys.modules["llama_cpp"], "Llama", NoGpu)
    settings["ai_local_context"] = 8192
    provider = LlamaCppProvider(settings)
    assert provider.generate(GenerationRequest("s", "u")).text
    assert provider.capabilities.max_context == llm._local_cache[2] == 8192
    assert [(load["n_gpu_layers"], load["n_ctx"]) for load in NoGpu.loads] == [(-1, 8192), (0, 8192)]


def test_a_model_trained_for_less_gives_the_real_value(settings, monkeypatch):
    monkeypatch.setattr(_model(), "trained", 2048)
    provider = LlamaCppProvider(settings)
    result = provider.generate(GenerationRequest("s", "word " * 3000))
    assert provider.capabilities.max_context == 2048
    assert result.too_long and "holds 2048" in result.diagnostic
    assert result.diagnostic.endswith("Ask a shorter question.")  # a larger setting does not help


# ── Too long for the context ─────────────────────────────────────────────────

def test_a_prompt_that_leaves_no_room_for_the_answer_is_not_sent(settings):
    provider = LlamaCppProvider(settings)
    result = provider.generate(GenerationRequest("s", "word " * 3900, max_tokens=256))
    assert result.text is None and result.too_long
    assert "too long for the local model" in result.diagnostic
    assert "larger context size in Settings → AI assistant" in result.diagnostic
    assert llm.local_diagnostic() == result.diagnostic
    assert _model().calls == []
    # 256 for the answer, 64 for the chat template, 1 for the system prompt
    assert provider.generate(GenerationRequest("s", "word " * 3775, max_tokens=256)).text
    assert provider.generate(GenerationRequest("s", "word " * 3776, max_tokens=256)).too_long


def test_the_largest_context_is_not_followed_by_the_advice_to_enlarge_it(settings, monkeypatch):
    monkeypatch.setattr(_model(), "trained", 131072)
    settings["ai_local_context"] = 32768
    result = LlamaCppProvider(settings).generate(GenerationRequest("s", "word " * 33000))
    assert result.too_long and result.diagnostic.endswith("Ask a shorter question.")


class _Provider:
    """Too long above ``limit`` characters, else the next answer."""

    def __init__(self, limit, *answers):
        self.limit, self.answers, self.seen = limit, iter(answers), []

    def generate(self, request):
        self.seen.append(request.user)
        if len(request.system + request.user) > self.limit:
            return GenerationResult(None, "This is too long for the local model.", too_long=True)
        return GenerationResult(next(self.answers))


QUESTION = "Which of my habits cost the most?"
HISTORY = [{"role": "user", "content": "old words " * 20}] * 4


def _ask(monkeypatch, provider):
    monkeypatch.setattr(orchestrator, "_get_provider", lambda settings: provider)
    return orchestrator.orchestrate(1, QUESTION, {}, history=HISTORY, offer_changes=True)


def _prompt_length():
    from ai.changes import CHANGE_INSTRUCTIONS
    return len(prompts.PLANNER_SYSTEM + CHANGE_INSTRUCTIONS
               + prompts.planner_user_prompt(QUESTION, date.today(), offer_changes=True))


def test_ask_leaves_out_the_chat_history_before_it_gives_up(monkeypatch):
    provider = _Provider(_prompt_length(), "no json", "no json")
    _ask(monkeypatch, provider)
    assert "CHAT HISTORY" in provider.seen[0]
    assert "CHAT HISTORY" not in provider.seen[1] and QUESTION in provider.seen[1]


def test_ask_says_that_a_question_is_too_long(monkeypatch):
    result = _ask(monkeypatch, _Provider(10))
    assert result["error"] == "This is too long for the local model."
    assert result["answer"] is None and result["tool_calls"] == []


def test_ask_answers_from_the_results_that_it_has(monkeypatch):
    monkeypatch.setitem(TOOLS, "debt_summary", lambda user_id: {
        "total_debt_eur": 1200.0, "monthly_payments_eur": 100.0, "filler": "x" * 1500})
    result = _ask(monkeypatch, _Provider(
        _prompt_length() + 100, '{"tool": "debt_summary", "arguments": {}}', ""))
    assert result["error"] is None
    assert result["answer"] == "Debt: €1200.00 total, €100.00/month [debt_summary]"
