"""
ai/providers/base.py — provider interface + capabilities (Phase 3 A1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


# Address and model per API family (settings.ai_api_kind). Mirrored in
# desktop_ui/src/app/SettingsPage.tsx.
API_DEFAULTS = {
    "openai_compatible": ("https://openrouter.ai/api/v1",
                          "google/gemma-3-12b-it"),
    "anthropic": ("https://api.anthropic.com", "claude-haiku-5-5"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta",
               "gemini-3.5-flash-lite"),
}

# Current Claude and Gemini models think before they answer, and those tokens
# count toward the output cap. Added to the cap so the answer is not cut off.
THINKING_TOKENS = 2048


def resolve_endpoint(kind: str, base: str | None,
                     model: str | None) -> tuple[str, str]:
    """The (address, model) to use for an API family. A blank value, or a
    default of another family (older settings pages saved the OpenRouter values
    for every family), becomes this family's default."""
    base = (base or "").strip().rstrip("/")
    model = (model or "").strip()
    own_base, own_model = API_DEFAULTS[kind]
    foreign = [v for k, v in API_DEFAULTS.items() if k != kind]
    if not base or base in [b for b, _ in foreign]:
        base = own_base
    if not model or model in [m for _, m in foreign]:
        model = own_model
    return base, model


@dataclass(frozen=True)
class ProviderCapabilities:
    native_tool_calls: bool = False
    json_schema: bool = False
    vision: bool = False
    max_context: int | None = None


@dataclass
class GenerationRequest:
    system: str
    user: str
    max_tokens: int = 256
    # AI-04: True when the caller expects STRICT JSON back (planner / repair
    # turns). Providers may map this to their native structured-output mode;
    # it is never set for prose composition requests.
    wants_json: bool = False
    # The exact form of that JSON as a llama.cpp grammar, for the local model.
    json_grammar: str | None = None


@dataclass
class GenerationResult:
    text: str | None
    diagnostic: str = ""
    too_long: bool = False  # the prompt does not fit into max_context
    load_failed: bool = False  # the local model could not be loaded


@runtime_checkable
class AIProvider(Protocol):
    capabilities: ProviderCapabilities

    def generate(self, request: GenerationRequest) -> GenerationResult:  # pragma: no cover
        ...
