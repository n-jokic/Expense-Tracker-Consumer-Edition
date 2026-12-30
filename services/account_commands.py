"""services/account_commands.py — sign-up, password change and account deletion
for the desktop client."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from sqlalchemy.exc import IntegrityError

from services.idempotency import (ClaimMode, IdempotencyEngine, ReleasePolicy,
                                  store_result_on_marker)
from services.plan_commands import (_ENGINE_ERRORS, PlanCommandError,
                                    PlanOutcome, rejected, run_plan_command)

# The idempotency claim is stored in the database, so it must not hold a fast
# hash of a password. This key exists only in memory: the stored digest cannot
# be used to guess the password, and a retry after a restart is a 409.
_DIGEST_KEY = secrets.token_bytes(32)


def secret_digest(password: str) -> str:
    return hmac.new(_DIGEST_KEY, password.encode(), hashlib.sha256).hexdigest()


def register(username: str, email: str, password: str, display_name: str, *,
             idempotency_key: str | None = None) -> None:
    """Create one account. It does not sign in.

    A taken username and a taken email give the same answer after the same
    work, so the answer does not tell which one exists. The throttle limits
    how many names a client can try. There is no revision: the account has no
    earlier version."""
    import auth
    import db as db_module
    username, email = username.strip().lower(), email.strip().lower()
    password = password.strip()  # login strips it too
    display_name = display_name.strip()

    if not auth._registration_enabled():
        raise PlanCommandError(403, "REGISTRATION_DISABLED",
                               "Creating accounts is turned off.")
    valid, message = auth._valid_registration(username, email, password)
    if not valid:
        raise rejected(message)
    # Not a possible login key: those contain a "|".
    if auth._throttled("register"):
        raise PlanCommandError(
            429, "TOO_MANY_ATTEMPTS",
            "Too many attempts. Please wait a minute and try again.")

    engine = IdempotencyEngine(
        operation="account.register", errors=_ENGINE_ERRORS,
        mode=ClaimMode.CALLER_TXN,
        release_policy=ReleasePolicy.NEVER_RELEASE_ON_UNKNOWN,
        hash_allow_nan=False)
    payload_hash = engine.request_hash({
        "username": username, "email": email, "password": secret_digest(password),
        "display_name": display_name})
    password_hash = auth.hash_password(password)
    try:
        with db_module.get_session() as session:
            user_id = db_module.create_user(username, email, password_hash,
                                            display_name, session=session)
            marker, _ = engine.claim_on_session(
                session, user_id, idempotency_key, payload_hash)
            store_result_on_marker(marker, {"created": True})
    except IntegrityError as exc:
        # The claim belongs to the new account, so a retry finds it there.
        existing = db_module.get_user_by_username(username)
        if existing and idempotency_key and engine.lookup_committed(
                existing["id"], idempotency_key, payload_hash):
            return
        raise PlanCommandError(
            409, "ACCOUNT_NOT_CREATED",
            "The account could not be created. Try a different username and "
            "email, or sign in if you already have an account.") from exc


def change_password(user_id: int, current: str, new: str, *,
                    idempotency_key: str | None = None) -> PlanOutcome:
    """The current password takes the place of a revision: a stale form
    cannot overwrite a password that was changed elsewhere."""
    import auth
    import db as db_module
    current, new = current.strip(), new.strip()  # login strips them too

    def prepare():
        stored, message = auth.check_password(user_id, current)
        if stored is None:
            raise rejected(message)
        valid, message = auth._valid_password(new)
        if not valid:
            raise rejected(message)
        return stored, auth.hash_password(new)

    def execute(session, prepared):
        verified, new_hash = prepared
        stored = (session.query(db_module.User.password_hash)
                  .filter(db_module.User.id == int(user_id)).scalar())
        if stored != verified:
            raise PlanCommandError(
                409, "PASSWORD_CHANGED",
                "The password was changed elsewhere, so nothing was saved.")
        db_module.update_user_password(int(user_id), new_hash, session=session)
        return True, (), "Password changed successfully."

    return run_plan_command(
        user_id, "account.password",
        {"current": secret_digest(current), "new": secret_digest(new)}, idempotency_key,
        prepare=prepare, execute=execute)


def delete_account(user_id: int, password: str) -> None:
    """Delete the user and all data in one transaction. This also deletes the
    user's idempotency records, so there is nothing to replay: a second call
    finds no user and changes nothing."""
    import auth
    from db import delete_user_account
    from forecasting import clear_categorizers
    stored, message = auth.check_password(user_id, password)
    if stored is None:
        raise rejected(message)
    delete_user_account(int(user_id))
    clear_categorizers()    # last: it also stops a training that read the old expenses
