import os, joblib, json, hashlib
import pandas as pd
import numpy as np
from pymongo import MongoClient
from datetime import datetime, timezone

MODEL_PATH = os.environ.get('MODEL_PATH', 'outputs/model.joblib')
MONGO_URI = os.environ.get('MONGO_URI', 'mongodb://localhost:27017')
MONGO_DB = os.environ.get('MONGO_DB', 'wazuh_test')
CSV_PATH = os.environ.get('CSV_PATH', 'data/master_predict.csv')

def load_model(p=MODEL_PATH):
    return joblib.load(p)

def hash_key(file_name, sample_id):
    return hashlib.md5(f"{file_name}_{sample_id}".encode()).hexdigest()

def main():
    model = load_model()
    label_map_file = 'outputs/label_map.json'
    if os.path.exists(label_map_file):
        with open(label_map_file) as f:
            label_map = json.load(f)
    else:
        label_map = {i: name for i, name in enumerate(getattr(model, 'le_classes_', []))}
    df = pd.read_csv(CSV_PATH)
    try:
        probs = model.predict_proba(df)
        preds = np.argmax(probs, axis=1)
    except Exception:
        preds = model.predict(df)
        probs = None
    client = MongoClient(MONGO_URI)
    db = client[MONGO_DB]
    coll = db.predictions
    coll.create_index('hash_key', unique=True)
    docs = []
    now = datetime.now(timezone.utc)
    numeric_cols = df.select_dtypes(include='number').columns.tolist()
    for i, row in df.iterrows():
        fn = os.path.basename(CSV_PATH)
        multiclass_label = label_map.get(str(int(preds[i])), label_map.get(int(preds[i]), str(preds[i])))
        multiclass_scores = {}
        if probs is not None:
            row_prob = probs[i]
            for idx, p in enumerate(row_prob):
                name = label_map.get(str(idx), label_map.get(idx, str(idx)))
                multiclass_scores[name] = float(p)
        else:
            multiclass_scores = {multiclass_label: 1.0}
        binary_label = 'Normal' if multiclass_label.lower() in ['normal','benign'] else 'Attack'
        features_summary = {c: (float(row[c]) if pd.notna(row[c]) else None) for c in numeric_cols[:5]}
        doc = {
            'file_name': fn, 'sample_id': f'row_{i+1}', 'upload_time': now,
            'model_version': MODEL_PATH, 'binary_label': binary_label,
            'binary_score': 1.0 - multiclass_scores.get('Normal',0.0) if 'Normal' in multiclass_scores else max(multiclass_scores.values()),
            'multiclass_label': multiclass_label, 'multiclass_scores': multiclass_scores,
            'top_k': sorted(multiclass_scores.items(), key=lambda x: x[1], reverse=True)[:3],
            'features_summary': features_summary
        }
        doc['hash_key'] = hash_key(fn, doc['sample_id'])
        docs.append(doc)
    # insert unique
    existing = set(d['hash_key'] for d in coll.find({'hash_key': {'$in': [d['hash_key'] for d in docs]}}, {'hash_key':1}))
    to_insert = [d for d in docs if d['hash_key'] not in existing]
    if to_insert:
        coll.insert_many(to_insert)
        print("Inserted", len(to_insert))
    else:
        print("No new docs to insert")

if __name__ == "__main__":
    main()