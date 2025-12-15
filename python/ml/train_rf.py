#!/usr/bin/env python3
"""
train_rf_improved.py
- Auto-detect numeric / categorical / text columns
- Support TF-IDF for text cols, OneHot for low-cardinality categorical
- Optional SMOTE via imblearn Pipeline
- RandomizedSearchCV by default (faster). Optionally use GridSearch with --grid
- Save artifacts: model.joblib, label_map.json, best_params.json, cv_results.csv, metrics.json
"""
import argparse
import json
import os
import joblib
from pathlib import Path
from pprint import pformat

import numpy as np
import pandas as pd
import sklearn
from sklearn.model_selection import train_test_split, StratifiedKFold, RandomizedSearchCV, GridSearchCV
from sklearn.pipeline import Pipeline
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler, OneHotEncoder, LabelEncoder
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report, roc_auc_score
from scipy.stats import randint, uniform

# imblearn for SMOTE + pipeline
from imblearn.pipeline import Pipeline as ImbPipeline
from imblearn.over_sampling import SMOTE

def detect_column_types(df, text_threshold_unique=50, cat_cardinality_threshold=20):
    numeric_cols = df.select_dtypes(include=['number']).columns.tolist()
    object_cols = df.select_dtypes(include=['object', 'category']).columns.tolist()
    text_cols = []
    categorical_cols = []
    for c in object_cols:
        nunique = df[c].nunique(dropna=True)
        if nunique >= text_threshold_unique or c.lower() in ('description','payload','decoder','message','msg','raw'):
            text_cols.append(c)
        elif nunique <= cat_cardinality_threshold:
            categorical_cols.append(c)
        else:
            # treat as text by default if medium-high cardinality
            text_cols.append(c)
    return numeric_cols, categorical_cols, text_cols

def build_preprocessor(numeric_cols, categorical_cols, text_cols):
    transformers = []
    if numeric_cols:
        num_pipe = Pipeline([
            ('imputer', SimpleImputer(strategy='median')),
            ('scaler', StandardScaler())
        ])
        transformers.append(('num', num_pipe, numeric_cols))

    if categorical_cols:
        cat_pipe = Pipeline([
            ('imputer', SimpleImputer(strategy='constant', fill_value='missing')),
            ('onehot', OneHotEncoder(handle_unknown='ignore', sparse=False))
        ])
        transformers.append(('cat', cat_pipe, categorical_cols))

    if text_cols:
        # For each text column, we will apply a TfidfVectorizer separately and let ColumnTransformer hstack results.
        # TfidfVectorizer expects 1D input so we can pass single column name per transformer
        for col in text_cols:
            txt_pipe = Pipeline([
                ('imputer', SimpleImputer(strategy='constant', fill_value='')),
                ('tfidf', TfidfVectorizer(max_features=5000, ngram_range=(1,2)))
            ])
            transformers.append((f'txt_{col}', txt_pipe, col))

    pre = ColumnTransformer(transformers, remainder='drop', sparse_threshold=0.3)
    return pre

def make_search(estimator_pipeline, param_dist, use_grid=False, cv_splits=3, n_iter=50, scoring='f1_macro', n_jobs=-1, verbose=2, random_state=42):
    cv = StratifiedKFold(n_splits=cv_splits, shuffle=True, random_state=random_state)
    if use_grid:
        return GridSearchCV(estimator_pipeline, param_grid=param_dist, cv=cv, scoring=scoring, n_jobs=n_jobs, verbose=verbose)
    else:
        return RandomizedSearchCV(estimator_pipeline, param_distributions=param_dist, cv=cv, scoring=scoring, n_iter=n_iter, n_jobs=n_jobs, verbose=verbose, random_state=random_state)

def main(args):
    print("sklearn version:", sklearn.__version__)
    os.makedirs(args.output_dir, exist_ok=True)

    df = pd.read_csv(args.input)
    if args.target not in df.columns:
        raise ValueError(f"Target column {args.target} not found. Columns: {df.columns.tolist()}")

    X = df.drop(columns=[args.target])
    y_raw = df[args.target].astype(str)
    le = LabelEncoder()
    y = le.fit_transform(y_raw)

    numeric_cols, categorical_cols, text_cols = detect_column_types(X,
                                                                   text_threshold_unique=args.text_unique_threshold,
                                                                   cat_cardinality_threshold=args.cat_card_threshold)
    print("Detected cols -> numeric:", numeric_cols, "categorical:", categorical_cols, "text:", text_cols)

    pre = build_preprocessor(numeric_cols, categorical_cols, text_cols)

    rf = RandomForestClassifier(random_state=args.random_state, n_jobs=1)  # n_jobs in search set to -1 via search if needed
    if args.use_smote:
        print("Using imblearn Pipeline with SMOTE")
        pipeline = ImbPipeline(steps=[('pre', pre), ('smote', SMOTE(random_state=args.random_state)), ('clf', rf)])
    else:
        pipeline = Pipeline(steps=[('pre', pre), ('clf', rf)])

    # Parameter search space (Randomized defaults)
    param_dist = {
        'clf__n_estimators': randint(50, 300),
        'clf__max_depth': [None] + list(range(5, 31, 5)),
        'clf__min_samples_split': randint(2, 11),
        'clf__min_samples_leaf': randint(1, 6),
        'clf__max_features': ['auto', 'sqrt', 0.2, 0.5],
        # you could include class_weight or bootstrap in search if wanted
    }

    search = make_search(pipeline, param_dist, use_grid=args.grid_search, cv_splits=args.cv, n_iter=args.n_iter,
                         scoring=args.scoring, n_jobs=args.n_jobs, verbose=2, random_state=args.random_state)

    # Train/test split for final evaluation
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=args.test_size, stratify=y, random_state=args.random_state)
    print(f"Train: {len(X_train)} rows, Test: {len(X_test)} rows. Classes: {list(le.classes_)}")

    # Fit search on training data
    search.fit(X_train, y_train)

    print("Best params found:")
    print(pformat(search.best_params_))

    best = search.best_estimator_

    # Evaluate on test set
    y_pred = best.predict(X_test)
    report = classification_report(y_test, y_pred, target_names=le.classes_, output_dict=True)
    print("Classification report (test):")
    print(classification_report(y_test, y_pred, target_names=le.classes_))

    metrics = {}
    if len(le.classes_) == 2:
        # try ROC AUC
        try:
            probs = best.predict_proba(X_test)[:, 1]
            metrics['roc_auc'] = float(roc_auc_score(y_test, probs))
        except Exception as e:
            print("Couldn't compute ROC AUC:", e)
            metrics['roc_auc'] = None

    # Save artifacts
    model_path = Path(args.output_dir) / args.output_model
    joblib.dump(best, model_path)
    with open(Path(args.output_dir) / 'label_map.json', 'w') as f:
        json.dump({int(i): name for i, name in enumerate(le.classes_)}, f, indent=2)

    # Save best params and cv results
    with open(Path(args.output_dir) / 'best_params.json', 'w') as f:
        json.dump(search.best_params_, f, indent=2)
    try:
        cvdf = pd.DataFrame(search.cv_results_)
        cvdf.to_csv(Path(args.output_dir) / 'cv_results.csv', index=False)
    except Exception as e:
        print("Could not save cv_results_:", e)

    with open(Path(args.output_dir) / 'metrics.json', 'w') as f:
        json.dump({'classification_report': report, 'metrics': metrics}, f, indent=2)

    print("Saved model to", model_path)
    print("Artifacts saved in", args.output_dir)

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--input', required=True)
    p.add_argument('--target', default='Label')
    p.add_argument('--output-dir', default='outputs')
    p.add_argument('--output-model', default='model.joblib')
    p.add_argument('--use-smote', dest='use_smote', action='store_true')
    p.add_argument('--grid', dest='grid_search', action='store_true', help='Use GridSearchCV (slower)')
    p.add_argument('--n-iter', dest='n_iter', type=int, default=50, help='n_iter for RandomizedSearchCV')
    p.add_argument('--test-size', type=float, default=0.2)
    p.add_argument('--cv', type=int, default=3)
    p.add_argument('--scoring', type=str, default='f1_macro')
    p.add_argument('--n-jobs', type=int, default=-1)
    p.add_argument('--random-state', type=int, default=42)
    p.add_argument('--text-unique-threshold', type=int, default=50)
    p.add_argument('--cat-card-threshold', type=int, default=20)
    args = p.parse_args()
    main(args)