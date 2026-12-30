"""The local model answers planner calls with JSON of a fixed shape and without
chance, and its context size is a setting (NJO-144). The model is a fake; the
last test uses the real grammar converter of llama.cpp where it is installed."""

import inspect
import json
import sys
import types
from datetime import date

import pytest

import llm
from ai import orchestrator, prompts
from ai.providers.base import GenerationRequest, GenerationResult
from ai.providers.llama_cpp import LlamaCppProvider
from ai.tool_registry import TOOL_SCHEMAS, TOOLS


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

    monkeypatch.setitem(sys.modules, "llama_cpp", types.SimpleNamespace(Llama=Model))
    monkeypatch.setattr(llm, "_local_cache", ())
    monkeypatch.setattr(llm, "_last_result", None)
    path = tmp_path / "model.gguf"
    path.write_bytes(b"GGUF")
    return {"ai_provider": "local", "ai_local_model": str(path)}


def _model():
    return sys.modules["llama_cpp"].Llama


# ── JSON answers ─────────────────────────────────────────────────────────────

def test_a_json_call_has_no_chance_and_sends_the_schema(settings):
    schema = prompts.planner_json_schema(True)
    LlamaCppProvider(settings).generate(GenerationRequest(
        "s", "u", wants_json=True, json_schema=schema))
    LlamaCppProvider(settings).generate(GenerationRequest("s", "u", wants_json=True))
    LlamaCppProvider(settings).generate(GenerationRequest("s", "u"))
    planner, any_json, prose = _model().calls
    assert planner["temperature"] == any_json["temperature"] == 0
    assert planner["response_format"] == {"type": "json_object", "schema": schema}
    assert any_json["response_format"] == {"type": "json_object", "schema": {"type": "object"}}
    assert prose["temperature"] == 0.7 and "response_format" not in prose


@pytest.mark.parametrize("answers", [
    ["not json", "still not json"],                                    # repair of the format
    ['{"tool": "loan_scenario", "arguments": {}}', "not json"],        # repair of the arguments
])
def test_every_planner_call_of_ask_sends_the_schema(monkeypatch, answers):
    seen, left = [], iter(answers)

    class Provider:
        def generate(self, request):
            seen.append(request)
            return GenerationResult(next(left))

    monkeypatch.setattr(orchestrator, "_get_provider", lambda settings: Provider())
    orchestrator.orchestrate(1, "Tell me about my loan plans", {}, offer_changes=True)
    assert len(seen) == 2
    assert all(request.wants_json for request in seen)
    assert all(request.json_schema == prompts.planner_json_schema(True) for request in seen)


@pytest.mark.parametrize("offer_changes", [False, True])
def test_the_schema_offers_the_tools_and_arguments_of_the_prompt(offer_changes):
    calls = {call["properties"]["tool"]["const"]: call["properties"].get("arguments")
             for call in prompts.planner_json_schema(offer_changes)["anyOf"]}
    assert calls.pop("__answer__") is None
    shown = {name: arguments.rstrip(")").replace("optional: ", "")
             for name, arguments in (line.split("(") for line in
                                     prompts.planner_tool_reference(offer_changes).splitlines())}
    assert {name: ", ".join(arguments["properties"]) for name, arguments in calls.items()} == shown
    # A model that must write a month or an interest rate invents one.
    assert not any("required" in arguments for arguments in calls.values())


def test_the_argument_types_match_the_tools():
    expected = {"int": "integer", "float": "number", "str": "string", "bool": "boolean",
                "dict": "object"}
    schema = prompts.planner_json_schema(False)
    for call in schema["anyOf"][1:]:
        name = call["properties"]["tool"]["const"]
        parameters = inspect.signature(TOOLS[name]).parameters
        for argument, spec in call["properties"]["arguments"]["properties"].items():
            annotation = parameters[argument].annotation
            if annotation is not inspect.Parameter.empty:
                assert spec["type"] == expected[annotation.split(" | ")[0]], (name, argument)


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


def test_the_cpu_fallback_keeps_the_context_size(settings, monkeypatch):
    class NoGpu(_model()):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            if kwargs["n_gpu_layers"]:
                raise RuntimeError("no Vulkan")

    monkeypatch.setattr(sys.modules["llama_cpp"], "Llama", NoGpu)
    settings["ai_local_context"] = 8192
    assert LlamaCppProvider(settings).generate(GenerationRequest("s", "u")).text
    assert [(load["n_gpu_layers"], load["n_ctx"]) for load in NoGpu.loads] == [(-1, 8192), (0, 8192)]


def test_a_model_trained_for_less_gives_the_real_value(settings, monkeypatch):
    monkeypatch.setattr(_model(), "trained", 2048)
    provider = LlamaCppProvider(settings)
    result = provider.generate(GenerationRequest("s", "word " * 3000))
    assert provider.capabilities.max_context == 2048
    assert result.too_long and "holds 2048" in result.diagnostic
    assert "use a model with a larger context" in result.diagnostic


# ── Too long for the context ─────────────────────────────────────────────────

def test_a_prompt_that_leaves_no_room_for_the_answer_is_not_sent(settings):
    provider = LlamaCppProvider(settings)
    result = provider.generate(GenerationRequest("s", "word " * 3900, max_tokens=256))
    assert result.text is None and result.too_long
    assert "too long for the local model" in result.diagnostic
    assert "larger context size in Settings → AI assistant" in result.diagnostic
    assert llm.local_diagnostic() == result.diagnostic
    assert _model().calls == []
    assert provider.generate(GenerationRequest("s", "word " * 3700, max_tokens=256)).text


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


# ── The real converter ───────────────────────────────────────────────────────

@pytest.mark.parametrize("offer_changes", [False, True])
def test_llama_cpp_accepts_the_schema(offer_changes):
    """llama-cpp-python hides a schema that it cannot convert and then allows
    any JSON. CI does not install it."""
    grammar = pytest.importorskip("llama_cpp.llama_grammar")
    text = grammar.json_schema_to_gbnf(json.dumps(prompts.planner_json_schema(offer_changes)))
    assert all(f'\\"{name}\\"' in text for name in TOOL_SCHEMAS if offer_changes is False)
    assert '\\"__answer__\\"' in text
