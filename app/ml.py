"""No-show prediction model (bonus).

The model answers: "will this patient miss the appointment?"
  - Data: finished appointments only (completed or no_show), read with SQL
    (query "no_show_training_data" in sql/analytics.sql).
  - Features: lead time (days), weekday (0 = Sunday), age, SMS reminder (0/1).
  - Model: logistic regression. It is simple and easy to explain.
  - Class imbalance: only about 1 appointment in 4 is a no-show, so the model is trained with
    class_weight="balanced" (errors on the rare class cost more) and it is judged with
    precision and recall, not with accuracy alone.
"""
import os
from pathlib import Path

import joblib
import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from app.queries import QUERIES
from app.timeutil import now_riyadh

FEATURES = ["lead_time_days", "weekday", "age", "sms_reminder"]  # this order is used everywhere
THRESHOLD = 0.5          # probability above this is predicted as "no_show"
MIN_ROWS = 50            # fewer finished appointments than this: not enough to train
MIN_PER_CLASS = 5        # we need at least this many no-shows and this many attended
DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "no_show_model.joblib"


class NotEnoughDataError(ValueError):
    """Not enough finished appointments (or only one class) to train a model."""


class ModelNotTrainedError(Exception):
    """The model file does not exist yet."""


def model_path() -> Path:
    return Path(os.getenv("MODEL_PATH", str(DEFAULT_MODEL_PATH)))


# --------------------------------------------------------------------------
# Training
# --------------------------------------------------------------------------
def load_training_data(conn):
    """Return X (rows of features) and y (1 = no_show) from the database. conn uses dict rows."""
    rows = conn.execute(QUERIES["no_show_training_data"]).fetchall()
    X = np.array([[row[name] for name in FEATURES] for row in rows], dtype=float)
    y = np.array([row["no_show"] for row in rows], dtype=int)
    return X, y


def build_pipeline(balanced: bool) -> Pipeline:
    """Scale the numbers, one-hot the weekday, then logistic regression."""
    prepare = ColumnTransformer(
        [
            ("numbers", StandardScaler(), [0, 2]),                    # lead_time_days, age
            ("weekday", OneHotEncoder(handle_unknown="ignore"), [1]),  # 7 yes/no columns
        ],
        remainder="passthrough",                                      # sms_reminder is already 0/1
    )
    model = LogisticRegression(class_weight="balanced" if balanced else None, max_iter=1000)
    return Pipeline([("prepare", prepare), ("model", model)])


def evaluate(pipeline: Pipeline, X, y) -> dict:
    """Scores for the no_show class (the rare class we care about)."""
    probability = pipeline.predict_proba(X)[:, 1]
    predicted = (probability >= THRESHOLD).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, predicted, labels=[0, 1]).ravel()
    return {
        "accuracy": round(accuracy_score(y, predicted), 3),
        "precision": round(precision_score(y, predicted, zero_division=0), 3),
        "recall": round(recall_score(y, predicted, zero_division=0), 3),
        "f1": round(f1_score(y, predicted, zero_division=0), 3),
        "roc_auc": round(roc_auc_score(y, probability), 3),
        "confusion": {"true_negative": int(tn), "false_positive": int(fp),
                      "false_negative": int(fn), "true_positive": int(tp)},
    }


def train(conn, test_size: float = 0.25, seed: int = 42) -> dict:
    """Train on a stratified split and measure on the held-out part.

    Returns {"pipeline": the balanced model, "metrics": {...}, "rows": {...}}.
    """
    X, y = load_training_data(conn)
    no_shows = int(y.sum())
    if len(y) < MIN_ROWS or min(no_shows, len(y) - no_shows) < MIN_PER_CLASS:
        raise NotEnoughDataError(
            f"Not enough data to train: {len(y)} finished appointments, {no_shows} no-shows "
            f"(need at least {MIN_ROWS} rows and {MIN_PER_CLASS} of each class). Load the data first."
        )

    # stratify=y keeps the same share of no-shows in the training and the test part.
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, random_state=seed, stratify=y
    )

    balanced = build_pipeline(balanced=True).fit(X_train, y_train)
    plain = build_pipeline(balanced=False).fit(X_train, y_train)

    baseline_predicted = np.zeros_like(y_test)  # "everybody attends": always predicts 0
    metrics = {
        "balanced_model": evaluate(balanced, X_test, y_test),
        "without_class_weight": evaluate(plain, X_test, y_test),
        "baseline_always_attend": {
            "accuracy": round(accuracy_score(y_test, baseline_predicted), 3),
            "precision": round(precision_score(y_test, baseline_predicted, zero_division=0), 3),
            "recall": round(recall_score(y_test, baseline_predicted, zero_division=0), 3),
        },
    }
    rows = {
        "total": len(y), "no_show_share": round(no_shows / len(y), 3),
        "train": len(y_train), "test": len(y_test),
    }
    return {"pipeline": balanced, "metrics": metrics, "rows": rows}


def save_model(result: dict, path: Path | None = None) -> Path:
    path = path or model_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "pipeline": result["pipeline"],
            "features": FEATURES,
            "threshold": THRESHOLD,
            "metrics": result["metrics"],
            "rows": result["rows"],
            "trained_at": now_riyadh().isoformat(),
        },
        path,
    )
    return path


# --------------------------------------------------------------------------
# Prediction (used by POST /predict/no-show)
# --------------------------------------------------------------------------
_cache: dict = {}  # path -> (file modification time, loaded model)


def load_model() -> dict:
    """Load the model file. It is read again only when the file changes (after retraining)."""
    path = model_path()
    if not path.exists():
        raise ModelNotTrainedError(str(path))
    modified = path.stat().st_mtime
    cached = _cache.get(path)
    if cached is None or cached[0] != modified:
        _cache[path] = (modified, joblib.load(path))
    return _cache[path][1]


def predict(features: dict) -> dict:
    model = load_model()
    row = np.array([[features[name] for name in model["features"]]], dtype=float)
    probability = float(model["pipeline"].predict_proba(row)[0, 1])
    return {
        "no_show_probability": round(probability, 4),
        "prediction": "no_show" if probability >= model["threshold"] else "attend",
        "threshold": model["threshold"],
    }
