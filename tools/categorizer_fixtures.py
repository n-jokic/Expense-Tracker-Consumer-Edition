"""
categorizer_fixtures.py -- export the learned categorizer for TS inference.

Trains _CategorizerModel on DETERMINISTIC synthetic data sized below the
calibration threshold (<50 rows) so the classifier stays plain
LogisticRegression, then exports vocabulary, IDF vectors, coefficients,
intercepts, class order, and PREPARED eval texts (merchant
normalization stays PC-side by contract; see plan.md).
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('EXPENSE_TRACKER_DATA_DIR',
                      str(ROOT / 'data' / '_golden_tmp' / 'cat_probe'))
(ROOT / 'data' / '_golden_tmp' / 'cat_probe').mkdir(parents=True, exist_ok=True)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402

from forecasting import CATEGORIZER_MODEL_VERSION, _prepare_texts, \
    _CategorizerModel

OUT = ROOT / 'protocol' / 'golden' / 'categorizer.json'

# 4 categories x 7 rows = 28 (<50 -> no calibration wrapper).
ROWS = []
_SEEDS = {
    "Groceries": ["rewe berlin", "edeka mitte", "lidl altona",
                  "aldi sued", "netto city", "kaufland hafen", "denize market"],
    "Transport": ["bvg ticket", "deutsche bahn fahrkarte",
                  "hvv karte", "taxi berlin", "fuel shell station",
                  "parkhaus mitte", "lime scooter"],
    "Dining Out": ["mcdonalds", "pizza hut delivery",
                   "starbucks coffee", "doener imbiess", "restaurant sapori",
                   "sushi circle", "subway sandwich"],
    "Housing & Utilities": ["miete wohnung", "strom vattenfall",
                            "internet telekom", "gas eon", "wasserwerke",
                            "rundfunk beitrag", "hausrat versicherung"],
}
for cat, descs in _SEEDS.items():
    for d in descs:
        ROWS.append({"description": d, "category": cat, "subcategory": ""})

EVAL_TEXTS = [
    "rewe frankfurt",
    "bvg monatsticket",
    "burger king essen",
    "strom enbw",
    "kaufland saarbruecken",
]


def build_document() -> dict:
    df = pd.DataFrame(ROWS)
    model = _CategorizerModel()
    assert model.train(df), "fixture corpus must train"
    assert isinstance(model.clf, LogisticRegression), \
        "calibration wrapped the fixture model (<50 rows guard moved?)"
    word = model.vec.transformer_list[0][1]
    char = model.vec.transformer_list[1][1]
    eval_cases = []
    for raw in EVAL_TEXTS:
        prepared = _prepare_texts(pd.Series([raw]))[0]
        label, conf = model.predict(raw)
        assert label is not None and conf >= 0.25, "weak fixture pred " + raw
        eval_cases.append({"raw": raw, "prepared": prepared, "expected": label})
    return {
        "meta": {
            "source": "forecasting._CategorizerModel v" + str(CATEGORIZER_MODEL_VERSION),
            "trained_rows": model.trained_rows,
        },
        "classes": model.categories,
        "word": {"vocab": word.vocabulary_,
                 "idf": [float(x) for x in word.idf_]},
        "char": {"vocab": char.vocabulary_,
                 "idf": [float(x) for x in char.idf_]},
        "coef": [[float(x) for x in row] for row in model.clf.coef_],
        "intercept": [float(x) for x in model.clf.intercept_],
        "eval": eval_cases,
    }


def main() -> None:
    if '--check' in sys.argv:
        want = json.loads(OUT.read_text(encoding='utf-8'))
        got = build_document()
        # The solver's last digits depend on the CPU, so only the fitted
        # weights get a tolerance. Everything else must match exactly.
        same = True
        for key in ("coef", "intercept"):
            a, b = np.array(got.pop(key)), np.array(want.pop(key))
            same = same and a.shape == b.shape and np.allclose(a, b, rtol=0, atol=1e-12)
        sys.exit(0 if same and got == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)) + " classes=" + str(len(doc["classes"])))


if __name__ == "__main__":
    main()
