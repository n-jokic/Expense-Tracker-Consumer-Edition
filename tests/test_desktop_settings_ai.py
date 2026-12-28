"""Wave 8-B — the desktop AI-assistant settings surface (THE SECRETS SURFACE).

Parity target: app_pages/settings_ai.py (the legacy Settings → AI assistant
tab). The legacy writes ai_provider / ai_api_kind / ai_api_base / ai_api_model
/ ai_local_model / ai_local_gpu_layers and
``ai_api_key_enc = crypto.encrypt_str(key)`` through q.save_settings; the
desktop mirrors that through services/settings_commands.py (service-owned
writes, db.save_settings delegate, audited with key NAMES only).

Surface (all under /api/web/v1):

* GET  /settings/ai — the NON-SECRET projection as a STRICT allowlist
  (extra="forbid"): provider, api family, base/model, local model + GPU
  layers, the local runtime status
  (llm.local_runtime_status — Streamlit-free, verified) and the boolean
  ``api_key_set`` (True iff ai_api_key_enc exists AND decrypts non-empty).
  The stored ciphertext has NO field — it can never reach the wire.
* PATCH /settings/ai — the legacy save: non-secret fields validated and
  written via db.save_settings; the API key takes a dedicated typed path
  that encrypts immediately (crypto.encrypt_str) and NEVER enters the
  idempotency payload hash, the outcome cache, logs, or audit details.
  Blank/absent key = keep the stored key (the legacy form has NO clear
  affordance — "Leave blank to keep the existing key", written only
  ``if ai_key:``).
* POST /settings/ai/test-summary — the legacy "Test summary" button against
  the SAVED settings: llm.generate_summary with the legacy's exact sample
  figures; no provider configured → the legacy's exact fallback message;
  a generation failure → llm.local_diagnostic() or the fallback, composed
  exactly like the legacy warning. Idempotency-keyed like every mutating
  endpoint (a keyed retry replays the outcome WITHOUT a second LLM call).

THE KEY-HASH DESIGN (the load-bearing bit): the raw key must distinguish
"set key A" from "set key B" WITHOUT ever being hashed raw into a durable
claim. The claim payload carries ``"<set:<fingerprint>>"`` where fingerprint
= SHA-256 over a CONSTANT domain-separated salt + the key
(services/settings_commands.api_key_fingerprint). A constant (not
server-random) salt keeps stored claims valid across process restarts.
Different keys → different fingerprints → the SAME Idempotency-Key with a
DIFFERENT key is a 409 IDEMPOTENCY_KEY_REUSED, never a silent replay of the
first response; the same key retried replays byte-identically. Pinned below.

There is no cloud OCR opt-in (ADR-032): the wire has no field for it.
PATCH requires the ``revision`` of the last GET as If-Match (NJO-10).

Tests stub at the llm boundary exactly like tests/test_llm.py
(monkeypatch llm.requests.post / llm._get_local_model / llama_cpp in
sys.modules): the suite NEVER hits the network and NEVER loads a model.
"""

import io
import sys
import threading
import types
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from PIL import Image

import db
import llm
from ai.providers.anthropic import AnthropicProvider
from ai.providers.base import GenerationRequest
from ai.providers.gemini import GeminiProvider
from ai.providers.openai_compatible import OpenAICompatibleProvider
from auth import hash_password
from crypto import decrypt_str, encrypt_str
from domain.errors import validation_error as _validation_error
from services import settings_commands

# The strict GET /settings/ai allowlist (pinned contract): everything else —
# above all ai_api_key_enc — must never appear.
AI_ALLOWED_KEYS = {
    "ai_provider", "ai_api_kind", "ai_api_base", "ai_api_model",
    "ai_local_model", "ai_local_gpu_layers",
    "api_key_set", "ai_local_runtime_ready", "ai_local_runtime_diagnostic",
    "revision",
}

# The G3 GET /settings allowlist is UNCHANGED by this wave: the core settings
# read stays secret-free and AI-free (the AI surface is its own projection).
G3_SETTINGS_KEYS = {
    "display_name", "default_currency", "monthly_budget", "fun_money",
    "fun_categories", "travel_budget", "travel_categories", "salary_day",
    "bill_reminder_days", "agent_confirm_threshold_eur", "rates",
    "rates_updated_at", "revision",
}

# Legacy strings (app_pages/settings_ai.py), pinned verbatim.
AI_SAVED_MESSAGE = "AI settings saved."
SETTINGS_UNCHANGED_MESSAGE = "Settings unchanged."
TEST_SUMMARY_FALLBACK_MESSAGE = ("No summary generated — check the provider, "
                                 "the model path, or the API key, then try "
                                 "again.")
KEY_REJECTED_DIAGNOSTIC = ("The API key was rejected — check it in Settings "
                           "→ Notifications → AI assistant.")

# Legacy disclosure copy anchors (:119-144) — the parity bar for the UI.
DISCLOSURE_API = ("What this test sends to the external provider: your "
                  "question plus sanitized aggregate figures (weekly totals, "
                  "category names). Identifiers, emails, local file paths and "
                  "anything credential-shaped are redacted first. Raw "
                  "transactions never leave the device.")
DISCLOSURE_PLATFORM_KEY = ("needs a platform API key with API billing — "
                           "ChatGPT/Claude/Gemini app subscriptions do not "
                           "include API access, and Claude does not allow "
                           "OAuth logins in third-party apps.")
DISCLOSURE_LOCAL = ("Nothing leaves the device with the local model — "
                    "generation runs entirely on this PC.")


def _user(suffix: str) -> int:
    username = f"settings_ai_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), f"AI User {suffix}")


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, _validation_error)

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    def require_csrf(request: Request,
                     user: dict[str, int] = Depends(web_current_user)
                     ) -> dict[str, int]:
        if not request.headers.get("X-CSRF-Token"):
            raise HTTPException(status_code=403, detail={
                "code": "CSRF_INVALID",
                "message": "CSRF token is missing or invalid"})
        return user

    from server.desktop.settings import register_settings_routes
    register_settings_routes(app, web_current_user, require_csrf)
    return TestClient(app)


def _web_session_user(tmp_path, label: str):
    """Real-app session bootstrap (tests/test_desktop_api.py pattern) for the
    auth/CSRF/405 pins."""
    db.init_db()
    username = f"desktop_settings_ai_{label}_{uuid.uuid4().hex[:10]}"
    user_id = db.create_user(username, f"{username}@example.test",
                             hash_password("password123"), f"AI {label}")
    from server.desktop.app import create_app
    from server.desktop.sessions import DesktopSessionStore
    store = DesktopSessionStore(startup_secret="desktop-test-secret")
    client = TestClient(create_app(session_store=store, assets_root=tmp_path))
    exchange = client.post("/api/web/v1/session/exchange",
                           json={"secret": "desktop-test-secret"})
    assert exchange.status_code == 200
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200
    return client, login.json()["csrf_token"], int(user_id)


def _ai_get(client: TestClient):
    return client.get("/api/web/v1/settings/ai")


def _ai_patch(client: TestClient, body: dict, key: str | None = None,
              revision: str | None = None):
    if revision is None:
        revision = _ai_get(client).json()["revision"]
    headers = {"X-CSRF-Token": "t", "If-Match": revision}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.patch("/api/web/v1/settings/ai", headers=headers, json=body)


def _ai_test(client: TestClient, key: str | None = None):
    headers = {"X-CSRF-Token": "t"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/api/web/v1/settings/ai/test-summary",
                       headers=headers, json={})


def _reset_llm_state():
    """Clear llm's module-global local cache/diagnostic between scenarios
    (tests/test_llm.py _reset_local_state convention) — the legacy fallback
    warning composition reads local_diagnostic() first."""
    llm._local_cache = ()
    llm._last_result = None


# ── GET /settings/ai: the strict non-secret allowlist ─────────────────────────

def test_ai_view_initial_state_is_the_exact_allowlist():
    db.init_db()
    user = _user("initial")
    try:
        with _client(user) as client:
            response = _ai_get(client)
        assert response.status_code == 200
        body = response.json()
        assert set(body) == AI_ALLOWED_KEYS
        assert body["ai_provider"] == "none"
        assert body["ai_api_kind"] is None
        assert body["ai_api_base"] is None
        assert body["ai_api_model"] is None
        assert body["ai_local_model"] is None
        assert body["ai_local_gpu_layers"] == -1   # the legacy number_input default
        assert body["api_key_set"] is False
        # runtime status is only evaluated for the local provider
        assert body["ai_local_runtime_ready"] is None
        assert body["ai_local_runtime_diagnostic"] is None
    finally:
        db.delete_user_account(user)


def test_canary_key_set_via_wire_never_appears_anywhere():
    """THE canary matrix: a MARK-value key set through the wire must appear
    NOWHERE raw-text — GET /settings, GET /settings/ai, GET /bootstrap,
    /openapi.json, error bodies, the idempotency-conflict body and the audit
    rows — and must be stored encrypted (ciphertext != plaintext)."""
    db.init_db()
    user = _user("canary")
    mark = f"sk-CANARY-{uuid.uuid4().hex}"
    try:
        with _client(user) as client:
            saved = _ai_patch(client, {"ai_provider": "api",
                                       "ai_api_key": mark}, key="canary-1")
            assert saved.status_code == 200, saved.json()
            assert saved.json()["message"] == AI_SAVED_MESSAGE

            settings_body = client.get("/api/web/v1/settings")
            ai_body = _ai_get(client)
            bootstrap_body = client.get("/api/web/v1/bootstrap")
            openapi_body = client.get("/openapi.json")
            # an error body: invalid family (transport 422)
            bad_kind = _ai_patch(client, {"ai_api_kind": "bogus"})
            assert bad_kind.status_code == 422
            # an error body: the same Idempotency-Key with a DIFFERENT key
            conflict = _ai_patch(client, {"ai_provider": "api",
                                          "ai_api_key": f"{mark}-2"},
                                 key="canary-1")
            assert conflict.status_code == 409
            assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"

        for response in (settings_body, ai_body, bootstrap_body,
                         openapi_body, bad_kind, conflict):
            assert mark not in response.text, response.url
            assert f"{mark}-2" not in response.text
        # the core GET /settings allowlist carries no AI field
        assert set(settings_body.json()) == G3_SETTINGS_KEYS
        # the AI projection carries the boolean, never the value or hint
        ai = ai_body.json()
        assert set(ai) == AI_ALLOWED_KEYS
        assert ai["api_key_set"] is True
        assert "ai_api_key_enc" not in ai
        # stored ciphertext: not the plaintext, decrypts back to it
        stored = db.get_settings(user)["ai_api_key_enc"]
        assert stored != mark and mark not in stored
        assert decrypt_str(stored) == mark
        # audit rows carry written-key NAMES only (db.save_settings contract)
        rows = db.get_audit_log(user, limit=100).to_dict("records")
        assert any("ai_api_key_enc" in str(row["details"]) for row in rows)
        for row in rows:
            assert mark not in str(row["details"])
    finally:
        db.delete_user_account(user)


# ── PATCH /settings/ai: idempotency with the fingerprint claim ────────────────

def test_idempotency_same_key_replays_and_different_key_conflicts():
    """The CRITICAL design point: the claim must distinguish 'set key A' from
    'set key B' WITHOUT hashing the raw key — a naive placeholder would let a
    second different key silently replay the first response and never store
    key B."""
    db.init_db()
    user = _user("idem")
    try:
        with _client(user) as client:
            first = _ai_patch(client, {"ai_provider": "api",
                                       "ai_api_key": "sk-first"}, key="K1")
            assert first.status_code == 200, first.json()
            rev_after_first = db.get_data_revision(user)

            # same payload + same real key → byte-identical REPLAY, no write
            replay = _ai_patch(client, {"ai_provider": "api",
                                        "ai_api_key": "sk-first"}, key="K1")
            assert replay.status_code == replay.status_code == 200
            assert replay.json() == first.json()
            assert db.get_data_revision(user) == rev_after_first
            assert decrypt_str(db.get_settings(user)["ai_api_key_enc"]) \
                == "sk-first"

            # same Idempotency-Key + DIFFERENT real key → 409, stored key
            # untouched (the placeholder design must NOT collapse these)
            mismatch = _ai_patch(client, {"ai_provider": "api",
                                          "ai_api_key": "sk-second"}, key="K1")
            assert mismatch.status_code == 409
            assert mismatch.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
            assert decrypt_str(db.get_settings(user)["ai_api_key_enc"]) \
                == "sk-first"
            assert db.get_data_revision(user) == rev_after_first

            # same key reused for a different non-secret payload → 409 too
            other = _ai_patch(client, {"ai_provider": "api",
                                       "ai_api_model": "other-model",
                                       "ai_api_key": "sk-first"}, key="K1")
            assert other.status_code == 409
    finally:
        db.delete_user_account(user)


def test_blank_or_absent_key_keeps_the_stored_key():
    """Legacy semantics: the key input has NO clear affordance — blank means
    keep ("Leave blank to keep the existing key", written only if ai_key:)."""
    db.init_db()
    user = _user("keep")
    try:
        with _client(user) as client:
            assert _ai_patch(client, {"ai_provider": "api",
                                      "ai_api_key": "sk-keep",
                                      "ai_api_model": "m1"}, key="k1") \
                .status_code == 200
            # absent key field: a pure non-secret edit keeps the stored key
            edit = _ai_patch(client, {"ai_api_model": "m2"}, key="k2")
            assert edit.status_code == 200
            assert edit.json()["changed"] is True
            assert decrypt_str(db.get_settings(user)["ai_api_key_enc"]) \
                == "sk-keep"
            # explicit blank string: identical legacy meaning
            blank = _ai_patch(client, {"ai_api_key": ""}, key="k3")
            assert blank.status_code == 200
            assert decrypt_str(db.get_settings(user)["ai_api_key_enc"]) \
                == "sk-keep"
            body = _ai_get(client).json()
            assert body["api_key_set"] is True
            assert body["ai_api_model"] == "m2"
    finally:
        db.delete_user_account(user)


def test_family_change_needs_the_key_of_the_new_provider():
    """NJO-29: the stored key must not go to the provider of another family."""
    db.init_db()
    user = _user("family")
    try:
        with _client(user) as client:
            assert _ai_patch(client, {
                "ai_provider": "api", "ai_api_key": "sk-openrouter",
            }, key="f-1").status_code == 200
            # Naming the family that was used until now is not a change.
            assert _ai_patch(client, {
                "ai_api_kind": "openai_compatible"}, key="f-2").status_code == 200

            refused = _ai_patch(client, {"ai_api_kind": "anthropic"}, key="f-3")
            assert refused.status_code == 422, refused.json()
            assert "API key" in refused.json()["detail"]["message"]
            assert db.get_settings(user)["ai_api_kind"] == "openai_compatible"

            assert _ai_patch(client, {
                "ai_api_kind": "anthropic", "ai_api_key": "sk-claude",
            }, key="f-4").status_code == 200
            assert decrypt_str(db.get_settings(user)["ai_api_key_enc"]) == "sk-claude"
    finally:
        db.delete_user_account(user)


def test_non_secret_fields_round_trip():
    db.init_db()
    user = _user("roundtrip")
    try:
        with _client(user) as client:
            saved = _ai_patch(client, {
                "ai_provider": "api", "ai_api_kind": "anthropic",
                "ai_api_base": "https://api.anthropic.com/v1",
                "ai_api_model": "claude-sonnet-x",
            }, key="rt-1")
            assert saved.status_code == 200, saved.json()
            assert saved.json()["revision"] == db.get_data_revision(user)
            body = _ai_get(client).json()
            assert body["ai_provider"] == "api"
            assert body["ai_api_kind"] == "anthropic"
            assert body["ai_api_base"] == "https://api.anthropic.com/v1"
            assert body["ai_api_model"] == "claude-sonnet-x"
            assert body["api_key_set"] is False

            stored = db.get_settings(user)
            assert stored["ai_api_kind"] == "anthropic"
            assert stored["ai_api_base"] == "https://api.anthropic.com/v1"
            assert stored["ai_api_model"] == "claude-sonnet-x"

            # local provider branch: path + GPU layers round-trip
            local = _ai_patch(client, {
                "ai_provider": "local", "ai_local_model": "C:\\models\\g.gguf",
                "ai_local_gpu_layers": 27,
            }, key="rt-2")
            assert local.status_code == 200, local.json()
            body = _ai_get(client).json()
            assert body["ai_provider"] == "local"
            assert body["ai_local_model"] == "C:\\models\\g.gguf"
            assert body["ai_local_gpu_layers"] == 27
            assert db.get_settings(user)["ai_local_gpu_layers"] == 27
    finally:
        db.delete_user_account(user)


def test_local_runtime_status_surfaces_from_the_same_engine():
    db.init_db()
    user = _user("runtime")
    try:
        missing = "Z:\\does\\not\\exist.gguf"
        with _client(user) as client:
            _ai_patch(client, {"ai_provider": "local",
                               "ai_local_model": missing}, key="rt-miss")
            body = _ai_get(client).json()
        assert body["ai_local_runtime_ready"] is False
        assert body["ai_local_runtime_diagnostic"] == \
            f"GGUF model file does not exist: {missing}"

        # a real file + a faked runtime → ready (llama_cpp faked in sys.modules,
        # the tests/test_llm.py pattern — the suite never loads a model)
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            from pathlib import Path as _P
            model = _P(tmp) / "model.gguf"
            model.write_bytes(b"GGUF")

            class FakeLlama:
                def __init__(self, **kwargs):
                    pass

            monkey_mod = types.SimpleNamespace(Llama=FakeLlama)
            old = sys.modules.get("llama_cpp")
            sys.modules["llama_cpp"] = monkey_mod
            try:
                with _client(user) as client:
                    _ai_patch(client, {"ai_local_model": str(model)},
                              key="rt-ok")
                    body = _ai_get(client).json()
            finally:
                if old is None:
                    sys.modules.pop("llama_cpp", None)
                else:
                    sys.modules["llama_cpp"] = old
            assert body["ai_local_runtime_ready"] is True
            assert body["ai_local_runtime_diagnostic"] is None
    finally:
        db.delete_user_account(user)


def test_ai_patch_noop_returns_changed_false():
    db.init_db()
    user = _user("noop")
    try:
        with _client(user) as client:
            first = _ai_patch(client, {"ai_provider": "none"}, key="n-1")
            assert first.status_code == 200
            assert first.json()["changed"] is False
            assert first.json()["message"] == SETTINGS_UNCHANGED_MESSAGE
            assert first.json()["revision"] is None
            rev = db.get_data_revision(user)
            again = _ai_patch(client, {"ai_provider": "none"}, key="n-2")
            assert again.json()["changed"] is False
            assert db.get_data_revision(user) == rev
    finally:
        db.delete_user_account(user)


# ── Validation matrix ─────────────────────────────────────────────────────────

def test_ai_validation_matrix():
    db.init_db()
    user = _user("valid")
    try:
        with _client(user) as client:
            # transport-level rejections (extra="forbid" + Literal + caps)
            for body in (
                {"ai_provider": "bogus"},
                {"ai_provider": "api", "ai_api_kind": "bogus"},
                {"ai_provider": "api", "ai_api_base": "x" * 301},
                {"ai_provider": "api", "ai_api_model": "x" * 201},
                {"ai_provider": "local", "ai_local_model": "x" * 501},
                {"ai_provider": "local", "ai_local_gpu_layers": -2},
                {"ai_provider": "local", "ai_local_gpu_layers": 1000},
                {"ai_provider": "api", "nonsense": True},
                {"ai_provider": "api", "ocr_cloud_fallback": True},
                {"ai_provider": "api", "ai_api_key_enc": "evil-ciphertext"},
            ):
                rejected = _ai_patch(client, body)
                assert rejected.status_code == 422, body
                assert rejected.json()["error"]["code"] == "VALIDATION_ERROR", body
            # the secret takes the dedicated typed path: an oversized key is a
            # SERVICE rejection whose message never echoes the value
            oversized = "k" * 4097
            rejected = _ai_patch(client, {"ai_provider": "api",
                                          "ai_api_key": oversized})
            assert rejected.status_code == 422
            assert rejected.json()["detail"]["code"] == "MUTATION_REJECTED"
            assert oversized not in rejected.text
            assert db.get_settings(user)["ai_api_key_enc"] is None
        stored = db.get_settings(user)
        assert stored["ai_provider"] == "none"
    finally:
        db.delete_user_account(user)


# ── Revision check (NJO-10) ───────────────────────────────────────────────────

def test_ai_patch_with_a_stale_revision_conflicts_and_writes_nothing():
    db.init_db()
    user = _user("stale")
    try:
        with _client(user) as client:
            stale = _ai_get(client).json()["revision"]
            assert _ai_patch(client, {"ai_provider": "api",
                                      "ai_api_model": "m1",
                                      "ai_api_key": "sk-one"},
                             revision=stale).status_code == 200
            conflict = _ai_patch(client, {"ai_api_model": "m2",
                                          "ai_api_key": "sk-two"},
                                 key="stale-1", revision=stale)
            assert conflict.status_code == 409
            assert conflict.json()["detail"]["code"] \
                == "SETTINGS_REVISION_CONFLICT"
            assert "sk-two" not in conflict.text
            stored = db.get_settings(user)
            assert stored["ai_api_model"] == "m1"
            assert decrypt_str(stored["ai_api_key_enc"]) == "sk-one"

            # a changed key alone also makes an open form stale
            seen = _ai_get(client).json()["revision"]
            assert _ai_patch(client, {"ai_api_key": "sk-three"},
                             revision=seen).status_code == 200
            assert _ai_patch(client, {"ai_api_model": "m2"},
                             revision=seen).status_code == 409

            missing = client.patch("/api/web/v1/settings/ai",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"ai_provider": "none"})
            assert missing.status_code == 428
            assert missing.json()["detail"]["code"] \
                == "SETTINGS_REVISION_REQUIRED"
    finally:
        db.delete_user_account(user)


def test_same_key_retry_replays_even_though_the_revision_moved():
    """The lost-response case: the client repeats the exact request, whose
    If-Match is stale by now because the first attempt was saved."""
    db.init_db()
    user = _user("retry")
    try:
        with _client(user) as client:
            seen = _ai_get(client).json()["revision"]
            body = {"ai_provider": "api", "ai_api_key": "sk-retry"}
            first = _ai_patch(client, body, key="retry-1", revision=seen)
            assert first.status_code == 200
            stored = db.get_settings(user)["ai_api_key_enc"]
            replay = _ai_patch(client, body, key="retry-1", revision=seen)
            assert replay.status_code == 200
            assert replay.json() == first.json()
            assert db.get_settings(user)["ai_api_key_enc"] == stored
    finally:
        db.delete_user_account(user)


def test_parallel_ai_saves_let_exactly_one_win(monkeypatch):
    """All writers pass the first check together; the check inside the write
    transaction must still stop every one but the first."""
    db.init_db()
    user = _user("race")
    try:
        with _client(user) as client:
            seen = _ai_get(client).json()["revision"]
        barrier = threading.Barrier(4)
        bump = db.bump_data_revision

        def bump_together(*args, **kwargs):
            barrier.wait(timeout=20)
            return bump(*args, **kwargs)

        monkeypatch.setattr(db, "bump_data_revision", bump_together)

        def save(number):
            try:
                settings_commands.ai_update(
                    user, ai_api_model=f"model-{number}", if_match=seen,
                    idempotency_key=f"race-{number}")
                return f"model-{number}"
            except settings_commands.SettingsRevisionConflict:
                return None

        with ThreadPoolExecutor(4) as pool:
            winners = [model for model in pool.map(save, range(4)) if model]
        assert len(winners) == 1
        assert db.get_settings(user)["ai_api_model"] == winners[0]
    finally:
        db.delete_user_account(user)


# ── No receipt upload, no key in the logs ─────────────────────────────────────

def test_unreadable_receipt_is_never_uploaded(monkeypatch):
    """With an external AI provider and key saved, a receipt that local OCR
    cannot read still causes no outbound call."""
    from ingestion.receipt import service as receipt_service
    db.init_db()
    user = _user("receipt")
    calls = []
    try:
        with _client(user) as client:
            assert _ai_patch(client, {
                "ai_provider": "api", "ai_api_key": "sk-receipt",
                "ai_api_base": "https://provider.example/v1"}).status_code == 200

        def record(self, method, url, **kwargs):
            calls.append(url)
            raise AssertionError("a receipt must not leave the PC")

        monkeypatch.setattr("requests.sessions.Session.request", record)
        image = io.BytesIO()
        Image.new("RGB", (64, 64), "white").save(image, "PNG")
        result = receipt_service.analyze_receipt(
            image.getvalue(), db.get_expenses(user), user_id=user,
            default_currency="EUR")
        assert result["ok"] is False
        assert calls == []
    finally:
        db.delete_user_account(user)


@pytest.mark.parametrize("provider", [
    OpenAICompatibleProvider, AnthropicProvider, GeminiProvider])
def test_malformed_api_key_never_reaches_the_log(provider, caplog):
    """requests quotes the whole key header when it rejects it."""
    with caplog.at_level("DEBUG"):
        result = provider({
            "ai_api_key_enc": encrypt_str("sk-LEAK\nsk-LEAK"),
            "ai_api_base": "http://127.0.0.1:9",
        }).generate(GenerationRequest(system="system", user="user"))
    assert result.text is None
    assert "InvalidHeader" in caplog.text
    assert "sk-LEAK" not in caplog.text + result.diagnostic


# ── Test summary action (legacy "Test summary" button) ────────────────────────

def test_test_summary_unconfigured_exact_legacy_message():
    db.init_db()
    user = _user("summary-none")
    try:
        _reset_llm_state()

        def boom(**kwargs):
            raise AssertionError("no provider must never touch the network")

        orig = llm.requests.post
        llm.requests.post = boom
        try:
            with _client(user) as client:
                response = _ai_test(client)
        finally:
            llm.requests.post = orig
        assert response.status_code == 200
        assert response.json() == {
            "ok": False, "summary": None,
            "message": TEST_SUMMARY_FALLBACK_MESSAGE,
        }
    finally:
        db.delete_user_account(user)


def test_test_summary_api_provider_success_via_llm_seam():
    """Configured provider → the endpoint makes the REAL llm call, stubbed at
    the llm.requests.post boundary (tests/test_llm.py pattern). The stub also
    proves the SAVED (encrypted) key is the one used — no network, ever."""
    db.init_db()
    user = _user("summary-api")
    try:
        with _client(user) as client:
            assert _ai_patch(client, {
                "ai_provider": "api",
                "ai_api_base": "https://example.com/v1",
                "ai_api_model": "gemma-test",
                "ai_api_key": "sk-live-wire",
            }, key="s-1").status_code == 200

        captured = {}

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": "You spent 123 EUR."}}]}

        def fake_post(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            captured["auth"] = headers["Authorization"]
            return _Resp()

        orig_post = llm.requests.post
        llm.requests.post = fake_post
        try:
            with _client(user) as client:
                response = _ai_test(client, key="s-2")
        finally:
            llm.requests.post = orig_post
        assert response.status_code == 200
        assert response.json() == {"ok": True, "summary": "You spent 123 EUR.",
                                   "message": None}
        assert captured["url"] == "https://example.com/v1/chat/completions"
        assert captured["auth"] == "Bearer sk-live-wire"
    finally:
        db.delete_user_account(user)


def test_test_summary_failure_surfaces_legacy_diagnostic():
    db.init_db()
    user = _user("summary-fail")
    try:
        with _client(user) as client:
            assert _ai_patch(client, {"ai_provider": "api",
                                      "ai_api_key": "sk-bad"}, key="f-1") \
                .status_code == 200

        import requests as requests_module

        class _FakeResponse:
            status_code = 401

        def failing_post(url, headers=None, json=None, timeout=None):
            error = requests_module.exceptions.HTTPError("401")
            error.response = _FakeResponse()   # 401 → the legacy key-rejected
            raise error                        # diagnostic, no retry

        orig_post = llm.requests.post
        llm.requests.post = failing_post
        try:
            with _client(user) as client:
                response = _ai_test(client)
        finally:
            llm.requests.post = orig_post
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False and body["summary"] is None
        assert body["message"] == KEY_REJECTED_DIAGNOSTIC
    finally:
        db.delete_user_account(user)


def test_test_summary_idempotent_replay_does_not_recall_the_llm():
    db.init_db()
    user = _user("summary-idem")
    try:
        with _client(user) as client:
            assert _ai_patch(client, {"ai_provider": "api",
                                      "ai_api_key": "sk-x"}, key="i-0") \
                .status_code == 200

        calls = []

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": "Weekly text."}}]}

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append(url)
            return _Resp()

        orig_post = llm.requests.post
        llm.requests.post = fake_post
        try:
            with _client(user) as client:
                first = _ai_test(client, key="sum-1")
                calls_snapshot = list(calls)
                replay = _ai_test(client, key="sum-1")
        finally:
            llm.requests.post = orig_post
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        assert calls == calls_snapshot          # exactly ONE llm call
        assert replay.json()["summary"] == "Weekly text."
    finally:
        db.delete_user_account(user)


# ── Auth / CSRF / wrong-method over the REAL app ─────────────────────────────

def test_ai_routes_require_authentication():
    from server.desktop.app import app as desktop_app
    with TestClient(desktop_app) as client:
        for method, path, kwargs in (
            ("get", "/api/web/v1/settings/ai", {}),
            ("patch", "/api/web/v1/settings/ai", {"json": {"ai_provider": "api"}}),
            ("post", "/api/web/v1/settings/ai/test-summary", {"json": {}}),
        ):
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 401, path
            assert response.json() == {
                "error": {"code": "UNAUTHENTICATED",
                          "message": "Authentication required",
                          "details": None}}


def test_ai_mutations_require_csrf(tmp_path):
    client, csrf_token, user = _web_session_user(tmp_path, "csrf")
    try:
        get_response = client.get("/api/web/v1/settings/ai")
        assert get_response.status_code == 200   # read control: auth passed
        for method, path, body in (
            ("patch", "/api/web/v1/settings/ai", {"ai_provider": "api"}),
            ("post", "/api/web/v1/settings/ai/test-summary", {}),
        ):
            response = getattr(client, method)(path, json=body)
            assert response.status_code == 403, path
            assert response.json() == {
                "error": {"code": "CSRF_INVALID",
                          "message": "CSRF token is missing or invalid",
                          "details": None}}
        authorized = client.patch("/api/web/v1/settings/ai",
                                  headers={"X-CSRF-Token": csrf_token},
                                  json={"ai_provider": "api"})
        assert authorized.status_code != 403
    finally:
        client.close()
        db.delete_user_account(user)


def test_ai_wrong_method_uses_exact_error_envelope(tmp_path):
    client, csrf_token, user = _web_session_user(tmp_path, "405")
    try:
        for method, path in (
            ("get", "/api/web/v1/settings/ai/test-summary"),
            ("delete", "/api/web/v1/settings/ai"),
            ("put", "/api/web/v1/settings/ai"),
        ):
            response = getattr(client, method)(path,
                                               headers={"X-CSRF-Token": csrf_token})
            assert response.status_code == 405, path
            assert response.json() == {
                "error": {"code": "METHOD_NOT_ALLOWED",
                          "message": "Method not allowed",
                          "details": None}}
    finally:
        client.close()
        db.delete_user_account(user)


def test_two_users_ai_settings_are_isolated():
    db.init_db()
    alice = _user("iso-a")
    bob = _user("iso-b")
    try:
        with _client(alice) as client:
            assert _ai_patch(client, {"ai_provider": "api",
                                      "ai_api_key": "sk-alice"}, key="a-1") \
                .status_code == 200
        with _client(bob) as client:
            body = _ai_get(client).json()
            assert body["api_key_set"] is False       # alice's key never leaks
            assert body["ai_provider"] == "none"
            # claims are ACTOR-scoped: the same key is a fresh intent for bob
            theirs = _ai_patch(client, {"ai_provider": "api",
                                        "ai_api_key": "sk-alice"}, key="a-1")
            assert theirs.status_code == 200
            assert decrypt_str(db.get_settings(bob)["ai_api_key_enc"]) \
                == "sk-alice"
        with _client(alice) as client:
            body = _ai_get(client).json()
        assert body["api_key_set"] is True
    finally:
        db.delete_user_account(alice)
        db.delete_user_account(bob)


def test_legacy_disclosure_copy_anchors_are_verbatim():
    """The parity bar for the UI: the legacy per-provider disclosure copy
    (app_pages/settings_ai.py :119-144) stays in the legacy source — guarded
    here so a rewording of the disclosure fails this pin. The desktop UI pins
    the same copy (unwrapped) in SettingsPage.test.tsx."""
    import app_pages.settings_ai as legacy_source
    src = open(legacy_source.__file__, encoding="utf-8").read()
    for anchor in (
        "your question plus sanitized aggregate figures",
        "Identifiers, emails, ",
        "local file paths and anything credential-shaped are ",
        "Raw transactions never leave the device.",
        "needs a *platform API* key ",
        "ChatGPT/Claude/Gemini app subscriptions do not ",
        "Claude does not allow OAuth logins in ",
        "Nothing leaves the device with the ",
        "generation runs entirely on this PC.",
    ):
        assert anchor in src, anchor


def test_ai_view_serves_oversized_legacy_values_intact(tmp_path):
    """The READ model serves what is stored (audit_log/travel/ml precedent):
    the legacy text_inputs are uncapped, so a stored 400-char base (or long
    model path) must render intact — the old response caps would have 500'd
    the whole GET. Seeded via db.save_settings, the owning write delegate,
    read-fixture style (the desktop write path caps at the service and
    cannot produce these rows)."""
    client, _csrf, uid = _web_session_user(tmp_path, "legacy-long")
    try:
        db.save_settings(uid, {
            "ai_provider": "api",
            "ai_api_base": "https://" + "b" * 390 + ".example.test",
            "ai_api_model": "m" * 400,
        })
        response = client.get("/api/web/v1/settings/ai")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ai_api_base"] == "https://" + "b" * 390 + ".example.test"
        assert body["ai_api_model"] == "m" * 400
    finally:
        client.close()
        db.delete_user_account(uid)
