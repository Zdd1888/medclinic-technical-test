from fastapi import APIRouter, HTTPException

from app import ml
from app.schemas import NoShowFeatures, NoShowPrediction

router = APIRouter(prefix="/predict", tags=["prediction"])


@router.post("/no-show", response_model=NoShowPrediction)
def predict_no_show(body: NoShowFeatures):
    """Probability that an appointment with these features ends as a no-show."""
    try:
        return ml.predict(body.model_dump())
    except ml.ModelNotTrainedError as error:
        raise HTTPException(
            status_code=503, detail="Model is not trained yet. Run: python scripts/train_model.py"
        ) from error
