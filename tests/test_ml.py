import pytest

from app import ml


@pytest.fixture
def model_file(loaded_data, dict_conn, tmp_path, monkeypatch):
    """Train on the demo data and save the model where the API will look for it."""
    path = tmp_path / "models" / "no_show_model.joblib"
    monkeypatch.setenv("MODEL_PATH", str(path))
    ml.save_model(ml.train(dict_conn), path)
    return path


GOOD_REQUEST = {"lead_time_days": 10, "weekday": 2, "age": 35, "sms_reminder": False}


def test_train_reports_scores_for_the_rare_class(loaded_data, dict_conn):
    result = ml.train(dict_conn)

    assert result["rows"]["total"] > 1500
    assert 0.15 < result["rows"]["no_show_share"] < 0.35       # no-shows are the rare class
    for scores in (result["metrics"]["balanced_model"], result["metrics"]["without_class_weight"]):
        assert {"accuracy", "precision", "recall", "f1", "roc_auc", "confusion"} <= set(scores)
        assert 0 <= scores["recall"] <= 1 and 0 <= scores["precision"] <= 1


def test_class_weight_finds_many_more_no_shows(loaded_data, dict_conn):
    metrics = ml.train(dict_conn)["metrics"]

    # Always saying "attend" has a high accuracy but never finds a no-show.
    assert metrics["baseline_always_attend"]["recall"] == 0
    # Without class weight the model almost never predicts the rare class.
    assert metrics["balanced_model"]["recall"] > metrics["without_class_weight"]["recall"] + 0.2


def test_train_refuses_when_there_is_no_data(dict_conn):
    with pytest.raises(ml.NotEnoughDataError):
        ml.train(dict_conn)


def test_train_refuses_when_there_is_only_one_class(db, dict_conn, patient_id, clinic_id):
    db.execute(
        """INSERT INTO appointments (patient_id, clinic_id, scheduled_at, booked_at, status)
           SELECT %s, %s, timestamp '2026-01-01 08:00' + g * interval '1 hour',
                  timestamp '2025-12-01', 'completed'
           FROM generate_series(1, 80) AS g""",
        [patient_id, clinic_id],
    )
    db.commit()
    with pytest.raises(ml.NotEnoughDataError):                  # 80 rows, but no no-show at all
        ml.train(dict_conn)


def test_saved_model_can_be_loaded(model_file):
    model = ml.load_model()
    assert model["features"] == ml.FEATURES
    assert model["threshold"] == ml.THRESHOLD
    assert model["metrics"]["balanced_model"]["recall"] > 0


def test_predict_returns_503_when_the_model_is_not_trained(client, tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_PATH", str(tmp_path / "missing.joblib"))
    response = client.post("/predict/no-show", json=GOOD_REQUEST)
    assert response.status_code == 503
    assert "train_model.py" in response.json()["detail"]


def test_predict_returns_probability_and_label(client, model_file):
    response = client.post("/predict/no-show", json=GOOD_REQUEST)

    assert response.status_code == 200
    body = response.json()
    assert 0 <= body["no_show_probability"] <= 1
    assert body["threshold"] == 0.5
    expected = "no_show" if body["no_show_probability"] >= 0.5 else "attend"
    assert body["prediction"] == expected


def test_sms_reminder_lowers_the_predicted_risk(client, model_file):
    without = client.post("/predict/no-show", json=GOOD_REQUEST).json()
    with_sms = client.post("/predict/no-show", json={**GOOD_REQUEST, "sms_reminder": True}).json()
    assert with_sms["no_show_probability"] < without["no_show_probability"]


def test_predict_accepts_a_weekday_the_model_never_saw(client, model_file):
    # Friday (5) and Saturday (6) are not in the training data. The encoder ignores them.
    assert client.post("/predict/no-show", json={**GOOD_REQUEST, "weekday": 5}).status_code == 200


@pytest.mark.parametrize("change", [
    {"weekday": 7}, {"weekday": -1}, {"age": 121}, {"age": -1},
    {"lead_time_days": -1}, {"lead_time_days": 400}, {"sms_reminder": "maybe"},
])
def test_predict_rejects_invalid_input(client, model_file, change):
    assert client.post("/predict/no-show", json={**GOOD_REQUEST, **change}).status_code == 422


def test_predict_requires_every_feature(client, model_file):
    incomplete = {k: v for k, v in GOOD_REQUEST.items() if k != "sms_reminder"}
    assert client.post("/predict/no-show", json=incomplete).status_code == 422
