"""Independent implementation of the original A design-document target.
Target: pageviews[t+7] > pageviews[t].
Does not modify the existing team-contract target in forecast_v02.py.
"""
from __future__ import annotations
import json, hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits
import forecast_v02 as team

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "spec_v01"
TARGET_DEFINITION = "value_at_t_plus_7_days > value_at_cutoff_day_t"
MODEL_IDS = ["historical_rate", "relative_logistic", "hist_gradient_boosting"]
FEATURES = team.REL + team.TOPIC_COLS
SEED = 42

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def build_topic_frame(series, topic):
    series = series.sort_index()
    series = series.reindex(pd.date_range(series.index.min(), series.index.max(), freq="D"))
    rows = []
    for i in range(27, len(series) - 7):
        history = series.iloc[i - 27:i + 1]
        target_value = series.iloc[i + 7]
        if history.isna().any() or pd.isna(target_value):
            continue
        cutoff = series.index[i]
        feature_values = team.features(history.to_numpy(), topic, cutoff)
        cutoff_value = float(history.iloc[-1])
        target_value = float(target_value)
        rows.append({
            "topic": topic, "cutoff_date": cutoff, "target_time": series.index[i + 7],
            "cutoff_value": cutoff_value, "target_day7_value": target_value,
            "label_up": int(target_value > cutoff_value), **feature_values,
        })
    return pd.DataFrame(rows)

def load_dataset():
    manifest = json.loads((DATA / "dataset_manifest.json").read_text(encoding="utf-8-sig"))
    raw_path = DATA / "raw_pageviews.csv"
    if digest(raw_path) != manifest["raw_sha256"]:
        raise ValueError("Raw snapshot SHA256 mismatch")
    raw = pd.read_csv(raw_path, parse_dates=["date"])
    required = {"date", "topic", "views"}
    if not required.issubset(raw.columns):
        raise ValueError("Raw data missing required columns")
    if raw.duplicated(["topic", "date"]).any():
        raise ValueError("Duplicate topic/date rows")
    if raw["views"].isna().any() or (raw["views"] < 0).any():
        raise ValueError("Null or negative views")
    frames = []
    for topic, group in raw.groupby("topic"):
        if topic not in team.TOPICS:
            raise ValueError("Unexpected topic: " + str(topic))
        series = group.set_index("date")["views"].sort_index()
        frames.append(build_topic_frame(series, topic))
    df = pd.concat(frames, ignore_index=True)
    return manifest, df.sort_values(["cutoff_date", "topic"]).reset_index(drop=True)

def eligible_train(df, cutoff):
    cutoff = pd.Timestamp(cutoff)
    train = df.loc[df["target_time"] < cutoff].copy()
    if not train.empty and not (train["target_time"].max() < cutoff):
        raise AssertionError("Unresolved future labels entered training")
    return train

def fit_asof(df, cutoff, model_id):
    train = eligible_train(df, cutoff)
    if len(train) < 100 or train["label_up"].nunique() < 2:
        raise ValueError("Insufficient resolved training data at " + str(cutoff))
    y = train["label_up"]
    if model_id == "historical_rate":
        estimator, columns = float(y.mean()), []
    elif model_id == "relative_logistic":
        columns = FEATURES
        estimator = make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=1000, random_state=SEED))
        estimator.fit(train[columns], y)
    elif model_id == "hist_gradient_boosting":
        columns = FEATURES
        estimator = HistGradientBoostingClassifier(
            max_iter=60, learning_rate=0.05, max_leaf_nodes=7,
            min_samples_leaf=40, l2_regularization=2.0,
            early_stopping=False, random_state=SEED)
        estimator.fit(train[columns], y)
    else:
        raise ValueError("Unknown model: " + model_id)
    return {"estimator": estimator, "columns": columns, "n_train": len(train),
            "last_train_target_time": train["target_time"].max()}

def predict_probability(fitted, frame):
    if not fitted["columns"]:
        return np.full(len(frame), fitted["estimator"], dtype=float)
    return fitted["estimator"].predict_proba(frame[fitted["columns"]])[:, 1]

def rolling_backtest(df, dates):
    rows = []
    for cutoff in pd.DatetimeIndex(dates):
        frame = df.loc[df["cutoff_date"] == cutoff].copy()
        if set(frame["topic"]) != set(team.TOPICS):
            raise ValueError("Missing topic(s) at cutoff " + cutoff.date().isoformat())
        for model_id in MODEL_IDS:
            fitted = fit_asof(df, cutoff, model_id)
            probabilities = predict_probability(fitted, frame)
            for (_, row), probability in zip(frame.iterrows(), probabilities):
                rows.append({
                    "model_id": model_id, "topic": row["topic"],
                    "cutoff_date": cutoff.date().isoformat(),
                    "target_time": pd.Timestamp(row["target_time"]).date().isoformat(),
                    "training_last_target_time": fitted["last_train_target_time"].date().isoformat(),
                    "training_samples": fitted["n_train"], "probability_up": float(probability),
                    "actual_label": int(row["label_up"]), "cutoff_value": float(row["cutoff_value"]),
                    "target_day7_value": float(row["target_day7_value"]),
                })
    return pd.DataFrame(rows)

def metric_summary(frame):
    result = {}
    for model_id, group in frame.groupby("model_id"):
        p = group["probability_up"].to_numpy(dtype=float)
        y = group["actual_label"].to_numpy(dtype=int)
        clipped = np.clip(p, 1e-15, 1 - 1e-15)
        bins, edges = [], np.linspace(0, 1, 6)
        for index in range(5):
            mask = (p >= edges[index]) & ((p < edges[index + 1]) if index < 4 else (p <= edges[index + 1]))
            if mask.any():
                bins.append({"bin": f"{edges[index]:.1f}-{edges[index + 1]:.1f}",
                    "n": int(mask.sum()), "mean_probability": float(p[mask].mean()),
                    "observed_up_rate": float(y[mask].mean())})
        result[model_id] = {
            "n": int(len(group)), "accuracy": float(np.mean((p >= 0.5) == y)),
            "brier": float(np.mean((p - y) ** 2)),
            "log_loss": float(-np.mean(y * np.log(clipped) + (1 - y) * np.log(1 - clipped))),
            "actual_up_rate": float(y.mean()), "mean_probability": float(p.mean()),
            "calibration_bins": bins,
        }
    return result

def topic_summary(frame):
    rows = []
    for (model_id, topic), group in frame.groupby(["model_id", "topic"]):
        p, y = group["probability_up"].to_numpy(dtype=float), group["actual_label"].to_numpy(dtype=int)
        rows.append({"model_id": model_id, "topic": topic, "n": int(len(group)),
            "accuracy": float(np.mean((p >= 0.5) == y)),
            "brier": float(np.mean((p - y) ** 2)), "actual_up_rate": float(y.mean())})
    return rows

def moving_block_brier(frame, candidate, reps=5000):
    wide = frame.pivot(index=["cutoff_date", "topic"], columns="model_id", values="probability_up")
    labels = frame.pivot(index=["cutoff_date", "topic"], columns="model_id", values="actual_label")
    dates = sorted(frame["cutoff_date"].unique())
    deltas = []
    for day in dates:
        pc = wide.loc[day, candidate].to_numpy(dtype=float)
        pb = wide.loc[day, "historical_rate"].to_numpy(dtype=float)
        y = labels.loc[day, candidate].to_numpy(dtype=float)
        deltas.append(float(np.mean((pc - y) ** 2) - np.mean((pb - y) ** 2)))
    deltas = np.asarray(deltas)
    if len(deltas) < 4:
        return {"delta_brier": float(deltas.mean()), "ci95": None, "dates": len(dates)}
    rng = np.random.default_rng(SEED)
    block, n_blocks = 4, int(np.ceil(len(deltas) / 4))
    starts = rng.integers(0, len(deltas) - block + 1, size=(reps, n_blocks))
    indices = (starts[:, :, None] + np.arange(block)).reshape(reps, -1)[:, :len(deltas)]
    sampled = deltas[indices].mean(axis=1)
    return {"delta_brier": float(deltas.mean()),
        "ci95": [float(x) for x in np.quantile(sampled, [0.025, 0.975])],
        "dates": len(dates), "block_weeks": block, "reps": reps,
        "interpretation": "Descriptive moving-block interval; not a confirmatory significance test."}

def run():
    if OUT.exists() and any(OUT.iterdir()):
        raise FileExistsError("data/spec_v01 already has outputs; refusing to overwrite")
    manifest, df = load_dataset()
    validation_dates = pd.date_range("2024-07-03", "2024-12-18", freq="7D")
    exploratory_dates = pd.date_range("2025-01-01", "2025-12-17", freq="7D")
    validation = rolling_backtest(df, validation_dates)
    validation_metrics = metric_summary(validation)
    selected = min(MODEL_IDS, key=lambda name: validation_metrics[name]["brier"])
    exploratory = rolling_backtest(df, exploratory_dates)
    exploratory_metrics = metric_summary(exploratory)
    comparison = moving_block_brier(exploratory, selected)

    OUT.mkdir(parents=True, exist_ok=True)
    validation.to_csv(OUT / "validation_predictions.csv", index=False, encoding="utf-8-sig")
    exploratory.to_csv(OUT / "exploratory_2025_predictions.csv", index=False, encoding="utf-8-sig")
    selection = {"target_definition": TARGET_DEFINITION, "selected_model": selected,
        "selection_metric": "Brier score",
        "selection_period": [validation_dates[0].date().isoformat(), validation_dates[-1].date().isoformat()],
        "candidate_models": MODEL_IDS, "validation_scores": validation_metrics,
        "dataset_sha256": manifest["raw_sha256"], "random_seed": SEED,
        "note": "2025 was previously inspected in team V0.1 work; exploratory, not a new independent holdout."}
    (OUT / "selection.json").write_text(json.dumps(selection, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metrics = {"status": "completed", "target_definition": TARGET_DEFINITION,
        "selected_model": selected, "validation_scores": validation_metrics,
        "exploratory_2025_scores": exploratory_metrics,
        "selected_vs_historical_rate_2025": comparison, "per_topic": topic_summary(exploratory),
        "validation_prediction_rows": int(len(validation)),
        "exploratory_prediction_rows": int(len(exploratory)), "dataset_sha256": manifest["raw_sha256"],
        "limitations": [
            "This target differs from the current team target next7_views_sum > last7_views_sum.",
            "2025 is exploratory because it was previously examined; not a new independent holdout.",
            "The retrospective source has no historical published_at/available_at timestamps.",
            "Wikipedia pageviews are a topic-attention proxy, not a real-world event probability."]}
    (OUT / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# FutureSim A · 原始任务书口径独立预测实验", "",
        f"- 目标：{TARGET_DEFINITION}", f"- 选定模型：{selected}（按 2024 滚动验证 Brier Score）",
        f"- 2024 验证预测：{len(validation)} 条", f"- 2025 探索性预测：{len(exploratory)} 条",
        "", "## 2024 验证结果", "", "| 模型 | N | Accuracy | Brier | Log Loss |",
        "|---|---:|---:|---:|---:|"]
    for name in MODEL_IDS:
        m = validation_metrics[name]
        lines.append(f"| {name} | {m['n']} | {m['accuracy']:.4f} | {m['brier']:.6f} | {m['log_loss']:.6f} |")
    lines += ["", "## 2025 探索性结果", "", "| 模型 | N | Accuracy | Brier | Log Loss |",
        "|---|---:|---:|---:|---:|"]
    for name in MODEL_IDS:
        m = exploratory_metrics[name]
        lines.append(f"| {name} | {m['n']} | {m['accuracy']:.4f} | {m['brier']:.6f} | {m['log_loss']:.6f} |")
    lines += ["", "## 选定模型相对历史频率基线", "",
        f"- 2025 ΔBrier：{comparison['delta_brier']:.6f}",
        f"- 4 周移动区块 Bootstrap 95% CI：{comparison['ci95']}",
        "- 该区间为描述性结果；2025 已被此前项目检查，不作为独立确认性测试。",
        "", "## 解释边界", "",
        "- 本实验严格按原始任务书实现 t+7 单日值标签，与团队现有未来 7 日总量标签分开。",
        "- 训练只纳入 target_time 严格早于预测 cutoff 的已揭晓标签。",
        "- 数据源没有逐条历史发布时间，不能证明历史时点实时可用。",
        "- 浏览量只能表示主题关注度代理变量，不等于事件发生概率。"]
    (OUT / "forecast_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print("Artifacts:", OUT)

if __name__ == "__main__":
    with threadpool_limits(limits=2):
        run()
