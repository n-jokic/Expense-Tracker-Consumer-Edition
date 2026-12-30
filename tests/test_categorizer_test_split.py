"""NJO-141: the category model is tested on the newest expenses."""
import pandas as pd
import pytest

import forecasting
from forecasting import _categorizer_metrics
from ml import evaluation


def _expenses(n, newest_first=True):
    """One expense a day from 1 January, in the order of db.get_expenses."""
    df = pd.DataFrame({
        "date": pd.date_range("2026-01-01", periods=n),
        "description": [f"lidl {i}" if i % 2 else f"netflix {i}" for i in range(n)],
        "category": ["Groceries" if i % 2 else "Entertainment" for i in range(n)],
        "subcategory": "",
    })
    return df.iloc[::-1].reset_index(drop=True) if newest_first else df


@pytest.mark.parametrize("newest_first", [True, False])
def test_the_newest_fifth_is_the_test_set(monkeypatch, newest_first):
    seen = {"tested": []}

    class Probe:
        def train(self, df):
            seen["trained"] = list(df["date"].dt.day)
            return True

        def predict(self, text):
            seen["tested"].append(int(text.split()[1]) + 1)
            return "Groceries", 0.9

    monkeypatch.setattr(forecasting, "_CategorizerModel", Probe)
    assert _categorizer_metrics(_expenses(30, newest_first))["test_rows"] == 6
    assert seen["trained"] == list(range(1, 25))
    assert seen["tested"] == list(range(25, 31))


def test_no_threshold_when_none_reaches_the_goal():
    suggest = evaluation.suggest_threshold_for_precision
    assert suggest([False] * 6, [0.5, 0.6, 0.7, 0.8, 0.9, 0.95]) is None
    assert suggest([True, False], [0.6, 0.9]) is None
    assert suggest([False, True, True], [0.4, 0.6, 0.9]) == 0.6


def test_a_model_that_is_always_wrong_gets_no_threshold():
    df = _expenses(30)
    df.loc[df["date"] > "2026-01-24", "category"] = "Travel"
    metrics = _categorizer_metrics(df)
    assert metrics["accuracy"] == 0.0 and metrics["test_rows"] == 6
    assert "auto_threshold" not in metrics
    assert "not good enough" in forecasting.categorizer_doubt(metrics)


def test_a_good_model_gets_a_threshold():
    metrics = _categorizer_metrics(_expenses(12))
    assert metrics["accuracy"] == 1.0 and metrics["test_rows"] == 2
    assert forecasting.categorizer_doubt(metrics) is None


def test_no_test_with_too_few_labelled_rows_or_one_category():
    assert _categorizer_metrics(_expenses(11)) == {"test_rows": 0}
    unlabelled = _expenses(13)
    unlabelled.loc[:1, "category"] = None
    assert _categorizer_metrics(unlabelled) == {"test_rows": 0}
    one_category = _expenses(30)
    one_category.loc[one_category["date"] <= "2026-01-24", "category"] = "Groceries"
    assert _categorizer_metrics(one_category) == {"test_rows": 0}
    assert "not tested" in forecasting.categorizer_doubt({"test_rows": 0})


def test_a_failed_test_gives_no_threshold(monkeypatch):
    def broken(*_args):
        raise ValueError("no score")
    monkeypatch.setattr(evaluation, "evaluate_classification", broken)
    assert _categorizer_metrics(_expenses(30)) == {"test_rows": 0}
