"""services/daily_jobs.py — backups, exchange rates, alert emails and rewards
without a click. The launcher starts one background loop."""

from __future__ import annotations

import logging
import threading

CHECK_EVERY_S = 3600

log = logging.getLogger("daily_jobs")


def run_due_jobs() -> None:
    """Every job checks for itself if it is due, so a second call is safe. A
    failed job must not stop the others."""
    import db as db_module
    from github_backup import maybe_auto_backup
    from rates import rates_are_stale
    from services.alert_emails import send_due_emails
    from services.day_rates import update_history
    from services.rewards_commands import award_due
    from services.settings_commands import rates_refresh
    try:
        db_module.init_db()
        db_module.backup_db()
        with db_module.get_session() as session:
            user_ids = [row.id for row in session.query(db_module.User.id)]
    except Exception:
        log.exception("daily backup failed")
        return
    try:
        update_history()
    except Exception as exc:  # often only offline; the next run continues
        log.warning("exchange rates of earlier days failed: %s", exc)
    for user_id in user_ids:
        try:
            maybe_auto_backup(user_id, db_module.get_settings(user_id))
        except Exception:
            log.exception("GitHub backup failed for user %s", user_id)
        try:
            # Before the emails, which print amounts in the user's currency.
            if rates_are_stale(db_module.get_settings(user_id)):
                rates_refresh(user_id)
        except Exception:
            log.exception("exchange rates failed for user %s", user_id)
        try:
            send_due_emails(user_id)
        except Exception:
            log.exception("alert emails failed for user %s", user_id)
        try:
            award_due(user_id)
        except Exception:
            log.exception("milestone awards failed for user %s", user_id)


def start(stop: threading.Event) -> None:
    def loop():
        run_due_jobs()
        while not stop.wait(CHECK_EVERY_S):
            run_due_jobs()

    threading.Thread(target=loop, name="expense-tracker-daily-jobs",
                     daemon=True).start()
