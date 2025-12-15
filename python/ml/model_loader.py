# ml/model_loader.py
import joblib, os
def load_model(path='outputs/model.joblib'):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    return joblib.load(path)
