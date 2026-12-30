"""
ai/providers/llama_cpp.py — local Gemma provider (wraps llm.py).
"""

from __future__ import annotations

from ai.providers.base import AIProvider, GenerationRequest, GenerationResult, ProviderCapabilities


class LlamaCppProvider:
    """Adapter over llm.py's local (llama-cpp) engine."""

    def __init__(self, settings: dict):
        self.settings = settings

    @property
    def capabilities(self) -> ProviderCapabilities:
        from llm import local_context_size

        return ProviderCapabilities(native_tool_calls=False, json_schema=True, vision=False,
                                    max_context=local_context_size(self.settings))

    def generate(self, request: GenerationRequest) -> GenerationResult:
        from llm import _local_chat  # reuse llm.py's local chat helper

        schema = (request.json_schema or {"type": "object"}) if request.wants_json else None
        res = _local_chat(self.settings, request.system, request.user, request.max_tokens,
                          json_schema=schema)
        return GenerationResult(text=res.text, diagnostic=res.diagnostic, too_long=res.too_long)
