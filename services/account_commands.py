"""services/account_commands.py — password change and account deletion for the
desktop Settings page (legacy Account tab)."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from services.plan_commands import (PlanCommandError, PlanOutcome, rejected,
                                    run_plan_command)

# The idempotency claim is stored in the database, so it must not hold a fast
# hash of a password. This key exists only in memory: the stored digest cannot
# be used to guess the password, and a retry after a restart is a 409.
_DIGEST_KEY = secrets.token_bytes(32)


def secret_digest(password: str) -> str:
    return hmac.new(_DIGEST_KEY, password.encode(), hashlib.sha256).hexdigest()


def change_password(user_id: int, current: str, new: str, *,
                    idempotency_key: str | None = None) -> PlanOutcome:
    """The current password takes the place of a revision: a stale form
    cannot overwrite a password that was changed elsewhere."""
    import auth
    import db as db_module
    current, new = current.strip(), new.strip()  # login strips them too

    def prepare():
        with db_module.get_session() as session:
            stored = (session.query(db_module.User.password_hash)
                      .filter(db_module.User.id == int(user_id)).scalar())
        if not stored or not auth.verify_password(current, stored):
            raise rejected("Current password is incorrect.")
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


def delete_account(user_id: int) -> None:
    """Delete the user and all data in one transaction. This also deletes the
    user's idempotency records, so there is nothing to replay: a second call
    finds no user and changes nothing."""
    from db import delete_user_account
    from forecasting import clear_categorizers
    clear_categorizers()
    delete_user_account(int(user_id))
