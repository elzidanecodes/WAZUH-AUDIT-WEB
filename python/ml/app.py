# ml/app.py
from fastapi import FastAPI, File, UploadFile, Form, HTTPException
from fastapi.responses import JSONResponse
import pandas as pd, io, os
from model_loader import load_model
import numpy as np

app = FastAPI(title="ML Predict Service")
MODEL_PATH = os.environ.get('MODEL_PATH', 'outputs/model.joblib')
model = load_model(MODEL_PATH)
binary_map = {0: 'Normal', 1: 'Attack'}
label_map = {i: name for i, name in enumerate(getattr(model, 'le_classes_', []))}

def parse_csv_bytes(content: bytes):
    try:
        return pd.read_csv(io.BytesIO(content))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"CSV parse error: {e}")

def top_k_from_probs(names, probs, k=3):
    idx = np.argsort(probs)[::-1][:k]
    return [(names[i], float(probs[i])) for i in idx]

@app.post("/predict")
async def predict(file: UploadFile = File(None), file_path: str = Form(None), model_version: str = Form("v1.0"), return_top_k: int = Form(3)):
    if file is None and not file_path:
        raise HTTPException(status_code=400, detail="No file provided")
    if file is not None:
        content = await file.read()
        df = parse_csv_bytes(content)
        fname = file.filename
    else:
        df = pd.read_csv(file_path)
        fname = os.path.basename(file_path)
    n = len(df)
    try:
        probs = model.predict_proba(df)
        preds_idx = np.argmax(probs, axis=1)
    except Exception:
        preds_idx = model.predict(df)
        probs = None
    results = []
    numeric_cols = df.select_dtypes(include='number').columns.tolist()
    summary_cols = numeric_cols[:5]
    classes = getattr(model, 'le_classes_', None)
    for i in range(n):
        multiclass_label = label_map.get(int(preds_idx[i]), str(preds_idx[i]))
        multiclass_scores = {}
        topk = []
        if probs is not None:
            row_prob = probs[i]
            for idx, p in enumerate(row_prob):
                name = label_map.get(idx, str(idx))
                multiclass_scores[name] = float(p)
            topk = top_k_from_probs(list(multiclass_scores.keys()), list(multiclass_scores.values()), k=return_top_k)
            binary_score = 1.0 - multiclass_scores.get('Normal', 0.0) if 'Normal' in multiclass_scores else max(multiclass_scores.values())
        else:
            multiclass_scores = {multiclass_label: 1.0}
            binary_score = 1.0 if multiclass_label != 'Normal' else 0.0
        features_summary = {}
        if summary_cols:
            row = df.iloc[i]
            for c in summary_cols:
                features_summary[c] = float(row[c]) if pd.notna(row[c]) else None
        results.append({
            'sample_id': f'row_{i+1}',
            'file_name': fname,
            'binary_label': 'Attack' if multiclass_label != 'Normal' else 'Normal',
            'binary_score': float(binary_score),
            'multiclass_label': multiclass_label,
            'multiclass_scores': multiclass_scores,
            'top_k': topk,
            'features_summary': features_summary
        })
    resp = {
        'model_version': model_version,
        'n_samples': n,
        'binary_label_map': binary_map,
        'multiclass_label_map': label_map,
        'predictions': results,
        'metrics': getattr(model, 'metrics_', {})
    }
    return JSONResponse(resp)
