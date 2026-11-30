"""FutureSim A V0.2: isolated, development-selected forecasting experiment.
2024 rolling validation selects model; previously inspected 2025 is exploratory.
No changes to V0.1 data, contracts or predictions. Offline.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from datetime import date, timedelta
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits
import sklearn

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "v02"
TOPICS = ["Artificial_intelligence", "Bitcoin", "ChatGPT", "Nvidia", "Tesla,_Inc."]
TARGET = "next7_views_sum > last7_views_sum"
SEED = 42
BASE = "historical_rate"
MODELS = [BASE, "v01_logistic", "relative_logistic", "hist_gradient_boosting"]
V01 = ["last7_sum", "prev7_sum", "last28_mean", "last7_std", "momentum_7d", "weekday"]
REL = ["momentum_7d", "relative_week", "relative_prevweek", "relative_volatility",
       "relative_slope", "recent_spike", "relative_day", "weekday"]
TOPIC_COLS = ["topic_" + t for t in TOPICS]


def features(history, topic, cutoff):
    """Exactly 28 observed days, oldest first. No label or future value."""
    h = np.asarray(history, dtype=float)
    if h.shape != (28,) or not np.isfinite(h).all() or (h < 0).any():
        raise ValueError("Expected 28 valid daily observations")
    last, prev, avg = h[-7:].sum(), h[-14:-7].sum(), h.mean()
    denom = max(avg, 1.0)
    f = dict(last7_sum=last, prev7_sum=prev, last28_mean=round(avg, 4),
             last7_std=round(h[-7:].std(), 4),
             momentum_7d=round((last-prev)/max(prev, 1.0), 6),
             weekday=pd.Timestamp(cutoff).weekday(),
             relative_week=(last/7)/denom, relative_prevweek=(prev/7)/denom,
             relative_volatility=h[-7:].std()/denom,
             relative_slope=np.polyfit(np.arange(28), h/denom, 1)[0],
             recent_spike=h[-7:].max()/denom, relative_day=h[-1]/denom)
    f.update({col: int(topic == name) for col, name in zip(TOPIC_COLS, TOPICS)})
    if topic not in TOPICS:
        raise ValueError("Unknown topic")
    return f


def load_snapshot():
    manifest = json.loads((DATA/"dataset_manifest.json").read_text(encoding="utf-8-sig"))
    raw_path = DATA/"raw_pageviews.csv"
    if hashlib.sha256(raw_path.read_bytes()).hexdigest() != manifest["raw_sha256"]:
        raise ValueError("Raw data hash mismatch")
    raw = pd.read_csv(raw_path, parse_dates=["date"])
    if raw.duplicated(["topic","date"]).any():
        raise ValueError("Duplicate observations")
    rows = []
    for topic, group in raw.groupby("topic"):
        s = group.set_index("date").views.sort_index()
        s = s.reindex(pd.date_range(s.index.min(),s.index.max(),freq="D"))
        for i in range(27,len(s)-7):
            h, future = s.iloc[i-27:i+1], s.iloc[i+1:i+8]
            if h.isna().any() or future.isna().any():
                continue
            cutoff = s.index[i]
            f = features(h.to_numpy(),topic,cutoff)
            rows.append(dict(topic=topic,cutoff_date=cutoff,
                             target_end=cutoff+pd.Timedelta(days=7),
                             label_up=int(future.sum()>h.iloc[-7:].sum()), **f))
    df = pd.DataFrame(rows).sort_values(["cutoff_date","topic"]).reset_index(drop=True)
    return manifest, df


def fit_asof(df, cutoff, model_id):
    cutoff = pd.Timestamp(cutoff)
    train = df.loc[df.target_end < cutoff]
    if len(train) < 100 or train.label_up.nunique() < 2:
        raise ValueError("Insufficient resolved training labels")
    assert train.target_end.max() < cutoff
    y = train.label_up
    if model_id == BASE:
        return float(y.mean()), [], len(train), train.target_end.max()
    columns = (V01 if model_id == "v01_logistic" else REL) + TOPIC_COLS
    if model_id == "v01_logistic":
        estimator = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000,random_state=SEED))
    elif model_id == "relative_logistic":
        estimator = make_pipeline(StandardScaler(), LogisticRegression(C=0.1,max_iter=1000,random_state=SEED))
    elif model_id == "hist_gradient_boosting":
        estimator = HistGradientBoostingClassifier(max_iter=60,learning_rate=0.05,
                    max_leaf_nodes=7,min_samples_leaf=40,l2_regularization=2.0,
                    early_stopping=False,random_state=SEED)
    else:
        raise ValueError("Unknown model: "+model_id)
    estimator.fit(train[columns],y)
    return estimator, columns, len(train), train.target_end.max()


def probabilities(fitted, frame):
    estimator, cols, _, _ = fitted
    if not cols:
        return np.full(len(frame),estimator,dtype=float)
    return estimator.predict_proba(frame[cols])[:,1]


def rolling(df, dates, model_ids):
    rows = []
    for cutoff in dates:
        frame = df.loc[df.cutoff_date == cutoff]
        if len(frame) != len(TOPICS):
            raise ValueError("Missing fixed test topics at "+str(cutoff))
        for model_id in model_ids:
            fit = fit_asof(df,cutoff,model_id)
            p = probabilities(fit,frame)
            for (_,r), prob in zip(frame.iterrows(),p):
                rows.append(dict(model_id=model_id,topic=r.topic,
                    cutoff_date=cutoff.date().isoformat(),
                    target_end=r.target_end.date().isoformat(),
                    training_last_target_end=fit[3].date().isoformat(),
                    training_samples=fit[2], probability_up=float(prob),
                    actual_label=int(r.label_up)))
    return pd.DataFrame(rows)


def scores(frame):
    result = {}
    for name, g in frame.groupby("model_id"):
        p,y = g.probability_up.to_numpy(),g.actual_label.to_numpy()
        clipped = np.clip(p,1e-15,1-1e-15)
        result[name] = dict(n=len(g), accuracy=float(np.mean((p>=.5)==y)),
            brier=float(np.mean((p-y)**2)),
            log_loss=float(-np.mean(y*np.log(clipped)+(1-y)*np.log(1-clipped))))
    return result


def block_comparison(frame, candidate):
    # 4-week moving blocks, all topics kept together; descriptive, not confirmatory.
    f=frame.copy()
    f["loss"]=(f.probability_up-f.actual_label)**2
    pivot=f.pivot(index=["cutoff_date","topic"],columns="model_id",values="loss")
    dif=(pivot[candidate]-pivot[BASE]).groupby(level=0).mean().to_numpy()
    rng=np.random.default_rng(SEED)
    n=len(dif); block=4
    starts=rng.integers(0,n-block+1,size=(5000,int(np.ceil(n/block))))
    indices=(starts[:,:,None]+np.arange(block)).reshape(5000,-1)[:,:n]
    sims=dif[indices].mean(axis=1)
    return dict(delta_brier=float(dif.mean()), block_weeks=block,
                ci95=[float(x) for x in np.quantile(sims,[.025,.975])])


def predict_bundle(bundle, df, model_id, manifest):
    """Use ONLY bundle.history for the prediction input; train on resolved labels."""
    cutoff=date.fromisoformat(bundle["cutoff_date"])
    if bundle["dataset_sha256"] != manifest["raw_sha256"]:
        raise ValueError("Context dataset differs from frozen snapshot")
    if bundle["dataset_version"] != manifest["dataset"] or bundle["horizon_days"]!=7:
        raise ValueError("Dataset or horizon mismatch")
    if bundle["target_definition"] != TARGET:
        raise ValueError("Target mismatch")
    hist=bundle["history"]
    expected=[(cutoff-timedelta(days=i)).isoformat() for i in range(27,-1,-1)]
    if [p["timestamp"][:10] for p in hist]!=expected:
        raise ValueError("History must contain exactly 28 consecutive observation dates")
    if any(p["available_at"] is not None or p["published_at"] is not None for p in hist):
        raise ValueError("Unexpected provenance timestamps for frozen retrospective data")
    if {"actual_label","future7_sum","label_up","actual_outcome"} & set(bundle):
        raise ValueError("Future truth cannot appear in prediction input")
    row=pd.DataFrame([features([p["value"] for p in hist],bundle["topic"],cutoff)])
    fit=fit_asof(df,cutoff,model_id)
    probability=float(probabilities(fit,row)[0])
    return dict(experiment_id=bundle["experiment_id"],dataset_version=manifest["dataset"],
                dataset_sha256=manifest["raw_sha256"],topic=bundle["topic"],
                cutoff_date=cutoff.isoformat(),prediction_time=(cutoff+timedelta(days=1)).isoformat()+"T00:00:00Z",
                target_end=(cutoff+timedelta(days=7)).isoformat(),horizon_days=7,
                target_definition=TARGET,model_id=model_id,probability_up=probability,
                predicted_direction="up" if probability>=.5 else "down_or_equal",
                training_last_target_end=fit[3].date().isoformat(),training_samples=fit[2],
                historical_availability_verified=False)


def main():
    OUT.mkdir(exist_ok=True)
    manifest,df=load_snapshot()
    validation_dates=pd.date_range("2024-07-03","2024-12-18",freq="7D")
    test_dates=pd.date_range("2025-01-01","2025-12-17",freq="7D")
    print("Running 2024 development validation...",flush=True)
    val=rolling(df,validation_dates,MODELS)
    vs=scores(val)
    selected=min(MODELS,key=lambda m:(vs[m]["brier"],MODELS.index(m)))
    # The choice is made before the 2025 comparison in this run.
    selection=dict(model_id=selected,criterion="minimum 2024 rolling validation Brier",
                   validation_dates=[str(validation_dates[0].date()),str(validation_dates[-1].date())],
                   model_candidates=MODELS,validation_scores=vs,
                   seed=SEED,sklearn_version=sklearn.__version__,
                   dataset_sha256=manifest["raw_sha256"],
                   note="2025 already examined in V0.1; not independent confirmatory holdout.")
    (OUT/"selection.json").write_text(json.dumps(selection,indent=2),encoding="utf-8")
    print("Selected:",selected,flush=True)
    print("Running 2025 retrospective exploratory comparison...",flush=True)
    test=rolling(df,test_dates,MODELS)
    ts=scores(test)
    comparison=block_comparison(test,selected)
    val.to_csv(OUT/"validation_predictions.csv",index=False,encoding="utf-8-sig")
    test.to_csv(OUT/"exploratory_2025_predictions.csv",index=False,encoding="utf-8-sig")
    bundles=json.loads((DATA/"context_bundle_20_real.json").read_text(encoding="utf-8"))
    preds=[predict_bundle(b,df,selected,manifest) for b in bundles]
    (OUT/"context_predictions.jsonl").write_text("".join(json.dumps(p)+"\n" for p in preds),encoding="utf-8")
    result=dict(selection=selection,exploratory_2025_scores=ts,
                selected_vs_baseline=comparison,context_predictions=len(preds),
                limitations=["Retrospective snapshots; publication timestamps unknown.",
                             "2025 is previously inspected; do not claim new independent validation.",
                             "Small correlated sample; block-bootstrap interval descriptive only.",
                             "No Agent output used."])
    (OUT/"metrics.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2),flush=True)


if __name__=="__main__":
    with threadpool_limits(limits=2):
        main()
