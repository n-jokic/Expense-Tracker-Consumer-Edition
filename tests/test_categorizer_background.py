"""NJO-142: a suggestion only reads; candidates are trained in the daily jobs."""
import threading
from datetime import date

import pytest
from desktop_client import signed_in
from sqlalchemy import event

import db
import forecasting
from ml.registry import make_model_info, register_model
from services import account_commands, bank_import_commands, daily_jobs

NAME = "expense_categorizer"
CSV = (b"Date,Description,Amount\n2026-09-01,lidl market 77,-5.00\n"
       b"2026-09-02,netflix 78,-9.00\n")


def add_expenses(user_id, days=6):
    for i in range(days):
        for text, category in ((f"lidl market {i}", "Groceries"), (f"netflix {i}", "Entertainment")):
            db.add_expense(user_id, {
                "date": date(2026, 1, 1 + i), "description": text, "category": category,
                "subcategory": "", "amount": 5.0, "currency": "EUR", "amount_eur": 5.0})


def versions(user_id):
    return [m.version for m in db.list_ml_models(user_id, NAME)]


def preview_sources(user_id):
    rows = bank_import_commands.preview_bank_import(user_id, "bank.csv", CSV)["rows"]
    return [row["suggestion"]["source"] for row in rows]


@pytest.fixture()
def trained(monkeypatch):
    """The number of rows of each training."""
    sizes, train = [], forecasting._CategorizerModel.train

    def counted(self, df):
        done = train(self, df)
        if done:
            sizes.append(len(df))
        return done

    monkeypatch.setattr(forecasting._CategorizerModel, "train", counted)
    forecasting.clear_categorizers()                     # user ids repeat between tests
    return sizes


@pytest.fixture()
def writes():
    seen = []

    def note(_conn, _cursor, statement, *_rest):
        if statement.lstrip().split(None, 1)[0].upper() not in ("SELECT", "PRAGMA"):
            seen.append(statement)

    event.listen(db.get_engine(), "before_cursor_execute", note)
    yield seen
    event.remove(db.get_engine(), "before_cursor_execute", note)


def test_a_suggestion_without_an_active_model_does_not_train_or_write(desktop, trained, writes):
    add_expenses(desktop.user_id)
    writes.clear()
    assert preview_sources(desktop.user_id) == ["keywords", "keywords"]
    assert bank_import_commands.suggest_category(
        desktop.user_id, "lidl market 1")["source"] == "keywords"
    assert trained == [] and writes == [] and versions(desktop.user_id) == []


def test_after_an_app_start_only_the_active_version_is_trained(desktop, trained, writes):
    add_expenses(desktop.user_id)
    forecasting.train_candidate(desktop.user_id)
    db.activate_ml_model(desktop.user_id, NAME, 1)
    add_expenses(desktop.user_id, 1)
    forecasting.clear_categorizers()                     # the app was started again
    trained.clear()
    writes.clear()
    assert preview_sources(desktop.user_id) == ["classifier", "classifier"]
    assert preview_sources(desktop.user_id) == ["classifier", "classifier"]
    assert trained == [12]                               # the stored rows, not the 14 of now
    assert writes == [] and versions(desktop.user_id) == [1]


def test_the_daily_jobs_make_one_candidate_for_each_change(desktop, trained, monkeypatch):
    # Users left by other test files would push this user's model out of the
    # cache, which holds 8 models (NJO-187).
    train = forecasting.train_candidate
    monkeypatch.setattr(forecasting, "train_candidate",
                        lambda user_id: train(user_id) if user_id == desktop.user_id else None)
    add_expenses(desktop.user_id)
    for _ in range(2):
        daily_jobs.train_category_models()
    assert versions(desktop.user_id) == [1]
    assert trained == [12, 10]                           # the model and its test
    assert db.get_active_ml_model(desktop.user_id, NAME) is None

    db.activate_ml_model(desktop.user_id, NAME, 1)
    trained.clear()
    assert preview_sources(desktop.user_id) == ["classifier", "classifier"]
    assert trained == []                                 # the job's model is used

    add_expenses(desktop.user_id, 1)
    forecasting.clear_categorizers()
    daily_jobs.train_category_models()
    assert versions(desktop.user_id) == [1, 2]
    trained.clear()
    assert preview_sources(desktop.user_id) == ["classifier", "classifier"]
    assert trained == []                                 # the job made version 1 ready


def test_training_waits_for_the_first_pages_and_repeats_until_the_app_stops(monkeypatch):
    calls, stopped = [], threading.Event()

    class Stop:
        def wait(self, seconds):
            calls.append(seconds)
            if calls.count(daily_jobs.CHECK_EVERY_S) == 2:
                stopped.set()
            return stopped.is_set()

    monkeypatch.setattr(daily_jobs, "run_due_jobs", lambda: calls.append("jobs"))
    monkeypatch.setattr(daily_jobs, "train_category_models", lambda: calls.append("train"))
    daily_jobs.start(Stop())
    assert stopped.wait(5)
    assert calls == ["jobs", 60, "train", 3600, "jobs", "train", 3600]


def test_a_failed_training_does_not_stop_the_next_user(desktop, monkeypatch):
    with signed_in("desktop_ml_other") as other:
        asked = []

        def fails(user_id):
            asked.append(user_id)
            raise RuntimeError("no memory")

        monkeypatch.setattr(forecasting, "train_candidate", fails)
        daily_jobs.train_category_models()
        assert {desktop.user_id, other.user_id} <= set(asked)


def test_two_runs_at_the_same_time_make_one_candidate(desktop, trained):
    add_expenses(desktop.user_id)
    runs = [threading.Thread(target=forecasting.train_candidate, args=(desktop.user_id,))
            for _ in range(2)]
    for run in runs:
        run.start()
    for run in runs:
        run.join()
    assert versions(desktop.user_id) == [1] and trained == [12, 10]


def test_requests_at_the_same_time_wait_for_one_training(desktop, trained):
    add_expenses(desktop.user_id)
    forecasting.train_candidate(desktop.user_id)
    db.activate_ml_model(desktop.user_id, NAME, 1)
    forecasting.clear_categorizers()
    trained.clear()
    sources = []
    requests = [threading.Thread(target=lambda: sources.append(
        bank_import_commands.suggest_category(desktop.user_id, "lidl market 1")["source"]))
        for _ in range(4)]
    for request in requests:
        request.start()
    for request in requests:
        request.join()
    assert sources == ["classifier"] * 4 and trained == [12]


def test_a_new_account_with_the_same_id_does_not_get_the_old_expenses(desktop, monkeypatch):
    add_expenses(desktop.user_id)
    forecasting.train_candidate(desktop.user_id)
    db.activate_ml_model(desktop.user_id, NAME, 1)
    add_expenses(desktop.user_id, 1)
    forecasting.clear_categorizers()
    train, new_ids = forecasting._CategorizerModel.train, []

    def account_replaced(self, df):
        if not new_ids:                                  # the active version is trained first
            account_commands.delete_account(desktop.user_id, "test1234")
            new_ids.append(db.create_user("ml_same_id", "same@example.test", "x", "Same id"))
        return train(self, df)

    monkeypatch.setattr(forecasting._CategorizerModel, "train", account_replaced)
    try:
        forecasting.train_candidate(desktop.user_id)
        assert new_ids == [desktop.user_id] and versions(desktop.user_id) == []
    finally:
        db.delete_user_account(new_ids[0])


def test_a_ready_model_does_not_wait_for_another_training(desktop):
    add_expenses(desktop.user_id)
    forecasting.train_candidate(desktop.user_id)
    db.activate_ml_model(desktop.user_id, NAME, 1)
    sources = []
    with forecasting._ACTIVE_LOCK:
        request = threading.Thread(target=lambda: sources.extend(preview_sources(desktop.user_id)))
        request.start()
        request.join(30)
        assert sources == ["classifier", "classifier"]


def test_nothing_is_stored_when_the_training_stops_or_the_account_goes(desktop, monkeypatch):
    add_expenses(desktop.user_id)

    def closed(_df):
        raise SystemExit                                 # the app is closed

    with monkeypatch.context() as patch:
        patch.setattr(forecasting, "_categorizer_metrics", closed)
        with pytest.raises(SystemExit):
            forecasting.train_candidate(desktop.user_id)
    assert versions(desktop.user_id) == []

    def deleted(_df):
        account_commands.delete_account(desktop.user_id, "test1234")
        return {"test_rows": 0}

    with monkeypatch.context() as patch:
        patch.setattr(forecasting, "_categorizer_metrics", deleted)
        forecasting.train_candidate(desktop.user_id)
    assert versions(desktop.user_id) == []

    forecasting.train_candidate(desktop.user_id)         # an account without expenses
    assert versions(desktop.user_id) == []


def test_a_discarded_version_comes_back_only_after_the_expenses_change(desktop, trained):
    user_id = desktop.user_id
    add_expenses(user_id)
    forecasting.train_candidate(user_id)
    db.activate_ml_model(user_id, NAME, 1)
    add_expenses(user_id, 1)
    forecasting.train_candidate(user_id)
    active, _ = db.list_ml_models(user_id, NAME)
    group, = desktop.get("/ml/models")["models"]
    candidate = group["candidate"]
    assert group["active_stale"] and candidate["version"] == 2
    response = desktop.post(f"/ml/models/{candidate['id']}/discard", {},
                            rev=str(candidate["revision"]), key="discard-2")
    assert response.status_code == 200, response.text
    forecasting.clear_categorizers()                     # the app was started again
    trained.clear()
    forecasting.train_candidate(user_id)
    assert versions(user_id) == [1]
    group, = desktop.get("/ml/models")["models"]
    assert group["active_stale"] and group["candidate"] is None
    assert trained == [12]                               # only the active version is made ready
    now = db.get_active_ml_model(user_id, NAME)
    assert (now.version, now.trained_at, now.metrics) == (1, active.trained_at, active.metrics)
    assert preview_sources(user_id) == ["classifier", "classifier"]

    add_expenses(user_id, 2)
    forecasting.train_candidate(user_id)
    assert versions(user_id) == [1, 2]
    assert db.list_ml_models(user_id, NAME)[1].trained_rows == 18
    assert db.get_active_ml_model(user_id, NAME).version == 1

    db.deactivate_ml_model(user_id, NAME)                # also without any version left
    for version in (1, 2):
        db.discard_ml_model_version(user_id, NAME, version)
    forecasting.train_candidate(user_id)
    assert versions(user_id) == []
    assert "you discarded the model for your current expenses" in desktop.get("/ml/models")["status_line"]
    add_expenses(user_id, 1)
    assert "no usable model yet" in desktop.get("/ml/models")["status_line"]


def test_a_discard_counts_only_for_its_own_user(desktop):
    with signed_in("desktop_ml_other") as other:
        for user_id in (desktop.user_id, other.user_id):
            add_expenses(user_id)
        forecasting.train_candidate(desktop.user_id)
        db.discard_ml_model_version(desktop.user_id, NAME, 1)
        for user_id in (desktop.user_id, other.user_id):
            forecasting.train_candidate(user_id)
        assert versions(desktop.user_id) == [] and versions(other.user_id) == [1]


def test_settings_say_when_an_old_active_version_cannot_answer(desktop):
    def status():
        return desktop.get("/ml/models")["status_line"]

    user_id = desktop.user_id
    add_expenses(user_id)
    forecasting.train_candidate(user_id)
    db.activate_ml_model(user_id, NAME, 1)
    with db.get_session() as session:                    # made before the rows were stored
        session.query(db.MlModel).filter_by(user_id=user_id).update({"training_rows": None})
    in_use = "ML model v1 active — suggestions come from your own history."
    assert status() == in_use
    assert preview_sources(user_id) == ["classifier", "classifier"]
    add_expenses(user_id, 1)
    assert status() == in_use                            # it is still trained in memory
    assert preview_sources(user_id) == ["classifier", "classifier"]

    forecasting.clear_categorizers()                     # the app was started again
    lost = "Keyword rules choose the category — the active ML model v1 cannot be used any more"
    assert preview_sources(user_id) == ["keywords", "keywords"]
    assert status().startswith(lost) and "The app trains a new version" in status()

    forecasting.train_candidate(user_id)
    assert status().startswith(lost) and status().endswith("Activate v2 to replace it.")
    # A newer version that may not choose either is not the advice.
    now = forecasting._dataset_fingerprint(db.get_expenses(user_id))
    for fingerprint in (now, "earlier expenses"):
        weak = make_model_info(NAME, 0, 12, fingerprint, {"accuracy": 0.2, "test_rows": 2})
        register_model(weak, user_id=user_id, training_rows=[["a", "b", ""]])
    assert status().endswith("Activate v2 to replace it.")
    db.discard_ml_model_version(user_id, NAME, 2)
    assert status().startswith(lost) and "v3 is not good enough yet" in status()
    db.discard_ml_model_version(user_id, NAME, 3)        # v4 says nothing about now
    assert status().startswith(lost) and "You discarded the newer version" in status()
    db.discard_ml_model_version(user_id, NAME, 4)
    assert versions(user_id) == [1]
    assert db.get_active_ml_model(user_id, NAME).version == 1

    add_expenses(user_id, 2)
    forecasting.train_candidate(user_id)
    db.activate_ml_model(user_id, NAME, 2)
    assert status() == in_use.replace("v1", "v2")
    assert preview_sources(user_id) == ["classifier", "classifier"]


def test_settings_do_not_suggest_an_old_version_that_cannot_answer(desktop):
    def view():
        body = desktop.get("/ml/models")
        return body["status_line"], [group["candidate_status"] for group in body["models"]]

    user_id = desktop.user_id
    add_expenses(user_id)
    forecasting.train_candidate(user_id)                 # v1, never activated
    with db.get_session() as session:                    # made before the rows were stored
        session.query(db.MlModel).filter_by(user_id=user_id).update({"training_rows": None})
    status, labels = view()                              # the same expenses: it can be trained
    assert "activate" in status and labels == ["New candidate awaiting your review"]

    add_expenses(user_id, 1)
    status, labels = view()
    assert "activate" not in status and "The app trains one" in status
    assert labels[0].startswith("Cannot be used any more")

    forecasting.train_candidate(user_id)
    status, labels = view()
    assert "v2 is ready; activate it" in status and labels == ["New candidate awaiting your review"]
    db.discard_ml_model_version(user_id, NAME, 2)
    status, labels = view()
    assert "you discarded the model for your current expenses" in status
    assert labels[0].startswith("Cannot be used any more") and versions(user_id) == [1]

    add_expenses(user_id, 2)
    forecasting.train_candidate(user_id)
    old = make_model_info(NAME, 0, 12, "earlier expenses", {"accuracy": 1.0})
    register_model(old, user_id=user_id)                 # v3, newer but without rows
    status, labels = view()
    assert "v2 is ready; activate it" in status and labels[0].startswith("Cannot be used any more")
    assert db.get_active_ml_model(user_id, NAME) is None


def test_home_and_settings_agree_on_a_version_that_can_answer(desktop):
    def home():
        return next(part for part in desktop.get("/home/overview")["intelligence"].split(" · ")
                    if part.startswith("categorizer"))

    user_id = desktop.user_id
    add_expenses(user_id)
    forecasting.train_candidate(user_id)
    with db.get_session() as session:                    # v1 is from before the rows were stored
        session.query(db.MlModel).filter_by(user_id=user_id).update({"training_rows": None})
    assert home() == "categorizer candidate awaiting review"
    add_expenses(user_id, 1)
    assert "no usable model yet" in desktop.get("/ml/models")["status_line"]
    assert home() == "categorizer keyword rules"
    forecasting.clear_categorizers()                     # as after a restart
    db.activate_ml_model(user_id, NAME, 1)
    assert "cannot be used any more" in desktop.get("/ml/models")["status_line"]
    assert home() == "categorizer keyword rules, because v1 cannot choose (see Settings)"

    db.deactivate_ml_model(user_id, NAME)
    forecasting.train_candidate(user_id)
    assert home() == "categorizer candidate awaiting review"
    db.activate_ml_model(user_id, NAME, 2)
    assert home() == "categorizer active (v2)"
    with db.get_session() as session:                    # its test failed
        session.query(db.MlModel).filter_by(user_id=user_id, version=2).update(
            {"metrics": {"accuracy": 0.2, "test_rows": 2}})
    assert "not good enough" in desktop.get("/ml/models")["status_line"]
    assert home() == "categorizer keyword rules, because v2 cannot choose (see Settings)"
    assert versions(user_id) == [1, 2]


def test_settings_suggest_a_working_version_with_few_expenses_left(desktop):
    user_id = desktop.user_id
    add_expenses(user_id)
    forecasting.train_candidate(user_id)
    for expense_id in db.get_expenses(user_id)["id"].tolist()[:-9]:
        db.soft_delete_expense(user_id, expense_id)
    body = desktop.get("/ml/models")
    assert body["labelled_count"] == 9
    assert "v1 is ready; activate it" in body["status_line"]
    db.activate_ml_model(user_id, NAME, 1)
    assert preview_sources(user_id) == ["classifier", "classifier"]


def test_an_old_candidate_beside_a_working_active_version_says_so(desktop):
    user_id = desktop.user_id
    add_expenses(user_id)
    forecasting.train_candidate(user_id)
    db.activate_ml_model(user_id, NAME, 1)
    old = make_model_info(NAME, 0, 12, "earlier expenses", {"accuracy": 1.0})
    register_model(old, user_id=user_id)                 # v2 without rows
    body = desktop.get("/ml/models")
    assert body["status_line"].startswith("ML model v1 active")
    assert body["models"][0]["candidate_status"].startswith("Cannot be used any more")
