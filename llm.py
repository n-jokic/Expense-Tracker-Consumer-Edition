"""
llm.py — optional lightweight LLM (Gemma family) for natural-language helpers.

Two providers, one engine:

  • "local" — llama-cpp-python with a GGUF model. Recommended: Gemma 3 1B
    Q4_K_M (~0.9 GB — fits < 4 GB VRAM with huge headroom, fast on CPU too);
    Gemma 2 2B Q4 (~1.6 GB) is the alternative. See the README for download
    links and install commands (llama-cpp-python is OPTIONAL — imported
    lazily, the rest of the app never needs it).
  • "api"   — the external API family saved in settings (OpenAI-compatible,
    Anthropic or Gemini), through its adapter in ai/providers.

Every public call returns None on ANY failure, so callers always fall back
to their existing rule-based text and email sending can never be blocked or
broken by the LLM. Model output is treated as untrusted: callers must
HTML-escape it before embedding.

AI-01 privacy boundary: a request leaves the machine only in ``_api_chat``
or in a native adapter, and each passes every outbound prompt through
``ai.safety.sanitize_outbound_text`` (credentials, home/workspace paths, and
emails redacted; counts logged at DEBUG, never values). The local path
(``_local_chat``) keeps the user's own context on-device but still strips
credential-shaped strings via ``ai.safety.strip_credentials``.
"""

import logging
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from ai.providers.base import resolve_endpoint
from ai.safety import sanitize_outbound_text, strip_credentials
from crypto import decrypt_str
from app_paths import model_dir

log = logging.getLogger("llm")

DEFAULT_LOCAL_MODEL_FILENAME = "google_gemma-3-1b-it-Q4_K_M.gguf"

# The exact command a source run needs to install the optional llama.cpp
# runtime (Vulkan wheel, pinned) — shown verbatim in UI diagnostics.
LOCAL_RUNTIME_INSTALL_HINT = (
    "The llama.cpp runtime is not installed. Run in the project folder: "
    "`.venv-clean\\Scripts\\python.exe -m pip install --extra-index-url "
    "https://abetlen.github.io/llama-cpp-python/whl/vulkan "
    "llama-cpp-python==0.3.34`"
)


@dataclass
class LocalResult:
    """Outcome of one generation attempt: the text (or None) plus an
    actionable diagnostic for the UI when it failed."""
    text: str | None
    diagnostic: str = ""
    too_long: bool = False  # the prompt does not fit into the local context
    load_failed: bool = False  # the local model could not be loaded


# Context sizes (tokens) that the settings offer for the local model. A step
# of the Ask assistant with two full tool results needs up to 3,000 tokens, so
# 2048 is too small for it. A larger context needs more memory.
LOCAL_CONTEXT_SIZES = (2048, 4096, 8192, 16384, 32768)
DEFAULT_LOCAL_CONTEXT = 4096
# Room for what the chat template of the model adds around the messages.
_TEMPLATE_TOKENS = 64

# One local generation at a time; the model is loaded once per
# (path, gpu_layers setting, context size), also if it then runs on the CPU.
_local_lock = threading.Lock()
_local_cache: tuple = ()  # (model_path, gpu_layers, context, llama instance) or ()
_last_result: LocalResult | None = None  # backing store for local_diagnostic()


# ── Provider resolution ───────────────────────────────────────────────────────

def find_bundled_model() -> str | None:
    """Return the app-local Gemma path when the optional GGUF is present."""
    path = model_dir() / DEFAULT_LOCAL_MODEL_FILENAME
    return str(path) if path.is_file() else None


def resolve_provider(settings: dict) -> str:
    """'none' | 'local' | 'api' based on the stored AI settings."""
    provider = str(settings.get("ai_provider") or "none").strip().lower()
    model_path = str(settings.get("ai_local_model") or "").strip()
    if provider == "local" and not model_path and not find_bundled_model():
        return "none"
    if provider == "api" and not decrypt_str(settings.get("ai_api_key_enc") or ""):
        return "none"
    return provider if provider in ("local", "api") else "none"


# ── Local (llama-cpp) ─────────────────────────────────────────────────────────

def _runtime_missing_diagnostic() -> str:
    """Environment-aware "runtime unavailable" message: a frozen (installed)
    build can only be fixed by reinstalling; a source run gets the exact
    pip command."""
    if getattr(sys, "frozen", False):
        return "The bundled llama.cpp runtime is unavailable. Reinstall Expense Tracker."
    return LOCAL_RUNTIME_INSTALL_HINT


def _context_setting(settings: dict) -> int:
    size = settings.get("ai_local_context")
    return size if size in LOCAL_CONTEXT_SIZES else DEFAULT_LOCAL_CONTEXT


def _trained_context(model) -> int:
    """Tokens that the model was trained for, up to the largest setting."""
    name = model.metadata.get("general.architecture")
    trained = str(model.metadata.get(f"{name}.context_length") or "")
    largest = LOCAL_CONTEXT_SIZES[-1]
    return min(int(trained), largest) if trained.isdecimal() else largest


def _context_limit(model) -> int:
    """Tokens that the loaded model can use: its context, or less if it was
    trained for less."""
    return min(model.n_ctx(), _trained_context(model))


def local_context_size(settings: dict) -> int:
    """The context of the local model in tokens. Before the model is loaded,
    this is the setting."""
    size = _context_setting(settings)
    path = (str(settings.get("ai_local_model") or "").strip()
            or find_bundled_model())
    cached = _local_cache  # another thread can load a model meanwhile
    if cached and cached[0] == path and cached[2] == size:
        return _context_limit(cached[3])
    return size


def _get_local_model(settings: dict):
    """Load (once) and return the llama-cpp model for the configured path."""
    global _local_cache, _last_result
    _last_result = LocalResult(None, "")  # clear stale diagnostics (A2.3)
    path = (str(settings.get("ai_local_model") or "").strip()
            or find_bundled_model())
    if not path:
        _last_result = LocalResult(None, "Choose a GGUF model file before testing Local AI.")
        return None
    if not Path(path).is_file():
        _last_result = LocalResult(None, f"GGUF model file does not exist: {path}")
        return None
    try:
        # Non-numeric garbage must not escape the try below as a NameError.
        gpu_layers = int(-1 if settings.get("ai_local_gpu_layers") is None
                         else settings["ai_local_gpu_layers"])
    except (TypeError, ValueError):
        gpu_layers = -1
    context = _context_setting(settings)
    if _local_cache and _local_cache[:3] == (path, gpu_layers, context):
        return _local_cache[3]
    try:
        # Optional dependency, imported lazily. Catch Exception (not just
        # ImportError): missing Vulkan/MSVC DLLs raise OSError here and must
        # surface as a diagnostic, never as a crash.
        from llama_cpp import Llama
    except Exception:
        _last_result = LocalResult(None, _runtime_missing_diagnostic())
        log.warning("llama_cpp import failed", exc_info=True)
        return None
    _local_cache = ()  # free the memory of the previous model first
    try:
        model = Llama(model_path=path, n_ctx=context, n_gpu_layers=gpu_layers,
                      verbose=False)
    except Exception as e:
        if gpu_layers != 0:
            try:
                model = Llama(model_path=path, n_ctx=context, n_gpu_layers=0,
                              verbose=False)
                _last_result = LocalResult(None, (
                    "Vulkan initialization failed; using CPU fallback. "
                    f"Original error: {e}"))
                # Under the setting that was asked for, or the next call would
                # try the GPU and load the model again.
                _local_cache = (path, gpu_layers, context, model)
                log.warning("local LLM Vulkan load failed; using CPU fallback: %s", e)
                return model
            except Exception as cpu_error:
                _last_result = LocalResult(None, f"Could not load this GGUF model: {cpu_error}")
        else:
            _last_result = LocalResult(None, f"Could not load this GGUF model: {e}")
        log.warning("could not load local LLM model %r: %s", path, e)
        return None
    _local_cache = (path, gpu_layers, context, model)
    log.info("loaded local LLM model %s", path)
    return model


def local_runtime_status(settings: dict) -> tuple[bool, str]:
    """(ready, diagnostic) for the Local provider WITHOUT loading the model:
    ready is True only when the llama_cpp package imports AND the resolved
    GGUF path exists. The diagnostic is an actionable one-liner otherwise
    ("" when ready). Used by the Ask page badge and the Settings indicator."""
    path = (str(settings.get("ai_local_model") or "").strip()
            or find_bundled_model())
    if not path:
        return False, "Choose a GGUF model file before testing Local AI."
    if not Path(path).is_file():
        return False, f"GGUF model file does not exist: {path}"
    try:
        from llama_cpp import Llama  # noqa: F401  — existence check only
    except Exception:
        msg = _runtime_missing_diagnostic()
        global _last_result
        _last_result = LocalResult(None, msg)
        return False, msg
    return True, ""


def local_diagnostic() -> str:
    """Most recent actionable Local AI load/generation status."""
    return _last_result.diagnostic if _last_result else ""


def _local_chat(settings: dict, system: str, user: str, max_tokens: int,
                wants_json: bool = False, json_grammar: str | None = None) -> LocalResult:
    """One answer of the local model. With ``wants_json`` the same prompt gives
    the same answer, in the form of ``json_grammar`` (any JSON without it)."""
    global _last_result
    # Local model = nothing leaves the device, so local context (paths,
    # emails, raw rows) is preserved — but credential-shaped strings are
    # still stripped before they reach any prompt.
    system = strip_credentials(system)
    user = strip_credentials(user)
    with _local_lock:
        model = _get_local_model(settings)
        if model is None:
            return LocalResult(None, local_diagnostic(), load_failed=True)
        try:
            # llama.cpp cuts the answer short when prompt and answer together
            # do not fit, so check it before.
            limit = _context_limit(model)
            needed = (len(model.tokenize(f"{system}\n{user}".encode("utf-8")))
                      + _TEMPLATE_TOKENS + int(max_tokens))
            if needed > limit:
                larger = (", or choose a larger context size in Settings → AI assistant"
                          if limit < _trained_context(model) else "")
                result = LocalResult(None, (
                    f"This is too long for the local model: it needs about {needed} "
                    f"tokens, and the context holds {limit}. Ask a shorter "
                    f"question{larger}."), too_long=True)
                _last_result = result
                return result
            if not wants_json:
                style = {"temperature": 0.7, "top_p": 0.9}
            elif json_grammar:
                from llama_cpp import LlamaGrammar
                style = {"temperature": 0.0, "grammar": LlamaGrammar.from_string(json_grammar)}
            else:
                style = {"temperature": 0.0, "response_format": {"type": "json_object"}}
            out = model.create_chat_completion(
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                max_tokens=int(max_tokens), **style,
            )
            text = out["choices"][0]["message"]["content"]
            result = LocalResult(text.strip() or None)
            _last_result = result
            return result
        except Exception as e:
            log.warning("local LLM generation failed: %s", e)
            result = LocalResult(None, f"Local model generation failed: {e}")
            _last_result = result
            return result


# ── External OpenAI-compatible API ────────────────────────────────────────────

# AI-03: transient failures get bounded retries; permanent 4xx never retry.
_TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})
_API_MAX_ATTEMPTS = 3          # 1 initial attempt + at most TWO retries
_RETRY_AFTER_CAP_S = 8.0       # Retry-After is honored but capped
_backoff_sleep = time.sleep    # module-level so tests can monkeypatch


def _api_chat(settings: dict, system: str, user: str, max_tokens: int,
              json_mode: bool = False) -> LocalResult:
    global _last_result
    key = decrypt_str(settings.get("ai_api_key_enc") or "")
    if not key:
        result = LocalResult(None, "No API key configured — add it in "
                                   "Settings → Notifications → AI assistant.")
        _last_result = result
        return result
    base, model_name = resolve_endpoint(
        "openai_compatible", settings.get("ai_api_base"),
        settings.get("ai_api_model"))
    # AI-01 single egress choke point: everything serialized into an external
    # request body passes the sanitizer boundary. Deterministic + idempotent;
    # redaction is logged at debug level as counts only. Retries re-send the
    # SAME sanitized payload (idempotent request type).
    system = sanitize_outbound_text(system)
    user = sanitize_outbound_text(user)
    payload = {"model": model_name,
               "messages": [{"role": "system", "content": system},
                            {"role": "user", "content": user}],
               "max_tokens": int(max_tokens), "temperature": 0.7}
    # AI-04: direct OpenAI gets its provider-specific structured path —
    # JSON-object response mode — but ONLY for strict-JSON (planner) turns.
    if json_mode and "api.openai.com" in base:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json"}
    diag = ""
    for attempt in range(_API_MAX_ATTEMPTS):
        try:
            resp = requests.post(f"{base}/chat/completions",
                                 headers=headers, json=payload, timeout=15)
            status = getattr(resp, "status_code", None)
            if status is not None and status in _TRANSIENT_STATUS:
                if attempt < _API_MAX_ATTEMPTS - 1:
                    retry_after = resp.headers.get("Retry-After")
                    try:
                        delay = min(float(retry_after), _RETRY_AFTER_CAP_S)
                    except (TypeError, ValueError):
                        delay = min(2.0 ** attempt, _RETRY_AFTER_CAP_S)
                    log.info("LLM API transient %s (attempt %d/%d), "
                             "retrying in %.1fs", status, attempt + 1,
                             _API_MAX_ATTEMPTS, delay)
                    diag = f"provider returned {status}; retrying"
                    _backoff_sleep(delay)
                    continue
                diag = ("The AI provider is temporarily unavailable "
                        f"({status}). Please try again shortly.")
                break
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"]
            result = LocalResult(text.strip() or None)
            _last_result = result
            return result
        except requests.exceptions.HTTPError as e:
            # Permanent client error (4xx beyond the transient set): never retry.
            status = getattr(e.response, "status_code", None)
            if status == 401 or status == 403:
                diag = "The API key was rejected — check it in Settings → Notifications → AI assistant."
            else:
                diag = ("The API request failed — check the API key and base "
                        "URL in Settings → Notifications → AI assistant.")
            break
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            if attempt < _API_MAX_ATTEMPTS - 1:
                delay = min(2.0 ** attempt, _RETRY_AFTER_CAP_S)
                log.info("LLM API %s (attempt %d/%d), retrying in %.1fs",
                         type(e).__name__, attempt + 1, _API_MAX_ATTEMPTS, delay)
                diag = "provider unreachable; retrying"
                _backoff_sleep(delay)
                continue
            diag = "The AI provider could not be reached — check your connection."
            break
        except Exception as e:
            # Never log the message: for a malformed key, requests puts the
            # whole Authorization header into it.
            log.warning("LLM API request failed (%s)", type(e).__name__)
            diag = ("The API request failed — check the API key and base URL "
                    "in Settings → Notifications → AI assistant.")
            break
    result = LocalResult(None, diag)
    _last_result = result
    return result


# ── Public generators ─────────────────────────────────────────────────────────

def _generate(settings: dict, system: str, user: str, max_tokens: int = 256) -> LocalResult:
    """Run one generation and return a LocalResult (text + diagnostic).
    Internal — the public generators unwrap .text and still return str | None;
    callers that need the failure reason use local_diagnostic()."""
    provider = resolve_provider(settings)
    if provider == "local":
        return _local_chat(settings, system, user, max_tokens)
    if provider == "api":
        # The adapter of the saved API family, as in the Ask assistant.
        from ai.orchestrator import _get_provider
        from ai.providers.base import GenerationRequest

        global _last_result
        res = _get_provider(settings).generate(
            GenerationRequest(system=system, user=user, max_tokens=max_tokens))
        _last_result = LocalResult(res.text, res.diagnostic)
        return _last_result
    return LocalResult(None, "")


def _sanitize_stat(value) -> str:
    """Make a stat value safe for prompt embedding: truncate and strip
    newlines so stored data (which sync-pushed rows could theoretically
    make hostile) cannot inject instructions into the prompt."""
    s = str(value).replace("\r", " ").replace("\n", " ")
    return s[:100]


_SUMMARY_SYSTEM = (
    "You write ONE short paragraph for the user's own weekly spending "
    "summary email. Use ONLY the numbers provided. Do not give financial "
    "advice, do not invent data, do not use markdown or emoji. Plain text, "
    "2-4 sentences, second person."
)


def generate_summary(stats: dict, settings: dict) -> str | None:
    """A plain-text paragraph summarizing the week's spending.

    stats keys (all numeric/EUR, pre-formatted by the caller):
    total_eur, prev_week_eur, top_categories (list of "name — amount"),
    fun_remaining (optional).
    """
    if resolve_provider(settings) == "none":
        return None
    lines = [f"Total spent this week: {_sanitize_stat(stats.get('total_eur', 0))} EUR"]
    if stats.get("prev_week_eur") is not None:
        lines.append(f"Previous week total: {_sanitize_stat(stats['prev_week_eur'])} EUR")
    top = stats.get("top_categories") or []
    if top:
        lines.append("Top categories: " + "; ".join(_sanitize_stat(t) for t in top))
    if stats.get("fun_remaining") is not None:
        lines.append(f"Fun-money budget remaining this month: {_sanitize_stat(stats['fun_remaining'])} EUR")
    user = "\n".join(lines) + "\n\nWrite the summary now."
    return _generate(settings, _SUMMARY_SYSTEM, user).text


_NARRATIVE_SYSTEM = (
    "You describe the user's own spending this month in plain language. "
    "Use ONLY the numbers provided. No financial advice, no invented data, "
    "no markdown. 2-4 sentences, second person, neutral tone."
)


def generate_narrative(stats: dict, settings: dict) -> str | None:
    """A plain-text narrative for the Insights page.

    stats keys: spent_eur, prev_spent_eur, change_pct (optional), top_category,
    unusual (list of descriptions), budget_remaining (optional)."""
    if resolve_provider(settings) == "none":
        return None
    lines = [f"Spent this month: {_sanitize_stat(stats.get('spent_eur', 0))} EUR",
             f"Previous month: {_sanitize_stat(stats.get('prev_spent_eur', 0))} EUR"]
    if stats.get("change_pct") is not None:
        lines.append(f"Month-over-month change: {_sanitize_stat(stats['change_pct'])} percent")
    if stats.get("top_category"):
        lines.append(f"Top category: {_sanitize_stat(stats['top_category'])}")
    unusual = stats.get("unusual") or []
    if unusual:
        lines.append("Unusually large expenses: "
                     + "; ".join(_sanitize_stat(u) for u in unusual))
    if stats.get("budget_remaining") is not None:
        lines.append(f"Budget remaining: {_sanitize_stat(stats['budget_remaining'])} EUR")
    user = "\n".join(lines) + "\n\nWrite the narrative now."
    return _generate(settings, _NARRATIVE_SYSTEM, user).text

