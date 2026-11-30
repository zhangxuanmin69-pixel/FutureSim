"""FutureSim A - evaluation metrics with cluster-aware uncertainty.

Predictions made on the same cutoff_date share attention/news shocks, so
confidence intervals resample whole dates (clusters), not individual rows.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import binomtest

PROB_COLUMNS = {
    "historical_rate": "historical_rate_probability",
    "per_topic_rate": "per_topic_rate_probability",
    "momentum_7v7": "momentum_probability",
    "logistic_regression": "logistic_probability",
}
EPS = 1e-6


def _accuracy(y, p):
    return float(np.mean((p >= 0.5) == y))


def _brier(y, p):
    return float(np.mean((p - y) ** 2))


def _log_loss(y, p):
    p = np.clip(p, EPS, 1.0 - EPS)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def point_metrics(y, p, reference_brier=None):
    y = np.asarray(y, dtype=float)
    p = np.clip(np.asarray(p, dtype=float), 0.0, 1.0)
    result = {
        "n": int(len(y)),
        "accuracy": round(_accuracy(y, p), 6),
        "brier_score": round(_brier(y, p), 6),
        "log_loss": round(_log_loss(y, p), 6),
        "bss_vs_coin_flip": round(1.0 - _brier(y, p) / 0.25, 6),
    }
    if reference_brier is not None:
        result["bss_vs_reference"] = round(1.0 - _brier(y, p) / reference_brier, 6)
    return result


def per_topic_metrics(df, true_col="actual_label"):
    rows = []
    for topic, group in df.groupby("topic", sort=True):
        row = {
            "topic": topic,
            "n": int(len(group)),
            "up_rate": round(float(group[true_col].mean()), 4),
        }
        for name, column in PROB_COLUMNS.items():
            metrics = point_metrics(group[true_col], group[column])
            row[f"{name}_accuracy"] = metrics["accuracy"]
            row[f"{name}_brier"] = metrics["brier_score"]
        rows.append(row)
    return rows


def calibration_table(df, prob_col, true_col="actual_label", n_bins=5):
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    bins = pd.cut(df[prob_col], edges, include_lowest=True)
    rows = []
    for interval, group in df.groupby(bins, observed=True):
        rows.append({
            "bin": str(interval),
            "n": int(len(group)),
            "mean_probability": round(float(group[prob_col].mean()), 4),
            "observed_up_rate": round(float(group[true_col].mean()), 4),
        })
    return rows


def mcnemar(y, prob_a, prob_b):
    y = np.asarray(y, dtype=int)
    a_correct = (np.asarray(prob_a) >= 0.5).astype(int) == y
    b_correct = (np.asarray(prob_b) >= 0.5).astype(int) == y
    a_only = int(np.sum(a_correct & ~b_correct))
    b_only = int(np.sum(~a_correct & b_correct))
    p_value = float(binomtest(b_only, a_only + b_only, 0.5).pvalue) if a_only + b_only else 1.0
    return {
        "reference_right_candidate_wrong": a_only,
        "candidate_right_reference_wrong": b_only,
        "exact_p": round(p_value, 6),
    }


def momentum_rule_stats(df, true_col="actual_label", direction_col="momentum_direction"):
    if direction_col not in df.columns:
        return None
    y = df[true_col].to_numpy(dtype=int)
    direction = df[direction_col].to_numpy(dtype=int)
    up = y[direction == 1]
    down = y[direction == 0]
    return {
        "n": int(len(df)),
        "rule_accuracy": round(float(np.mean(direction == y)), 6),
        "predicted_up_share": round(float(np.mean(direction)), 4),
        "up_rate_when_rule_up": round(float(np.mean(up)), 4) if len(up) else None,
        "up_rate_when_rule_down": round(float(np.mean(down)), 4) if len(down) else None,
    }


def paired_cluster_bootstrap(df, true_col="actual_label", prob_a=None, prob_b=None,
                             cluster_col="cutoff_date", reps=10000, seed=42):
    prob_a = prob_a or PROB_COLUMNS["historical_rate"]
    prob_b = prob_b or PROB_COLUMNS["logistic_regression"]
    y = df[true_col].to_numpy(dtype=float)
    pa = np.clip(df[prob_a].to_numpy(dtype=float), 0.0, 1.0)
    pb = np.clip(df[prob_b].to_numpy(dtype=float), 0.0, 1.0)
    groups = list(df.groupby(cluster_col, sort=True).indices.values())
    rng = np.random.default_rng(seed)
    n_groups = len(groups)
    delta_accuracy = np.empty(reps)
    delta_brier = np.empty(reps)
    for i in range(reps):
        picked = rng.integers(0, n_groups, n_groups)
        idx = np.concatenate([groups[j] for j in picked])
        yy, aa, bb = y[idx], pa[idx], pb[idx]
        delta_accuracy[i] = _accuracy(yy, bb) - _accuracy(yy, aa)
        delta_brier[i] = _brier(yy, bb) - _brier(yy, aa)

    def _ci(values):
        low, high = np.percentile(values, [2.5, 97.5])
        return [round(float(low), 6), round(float(high), 6)]

    return {
        "reference": prob_a,
        "candidate": prob_b,
        "clusters": int(n_groups),
        "reps": int(reps),
        "delta_accuracy": {
            "mean": round(float(delta_accuracy.mean()), 6),
            "ci95": _ci(delta_accuracy),
            "p_gt_zero": round(float((delta_accuracy > 0).mean()), 4),
        },
        "delta_brier": {
            "mean": round(float(delta_brier.mean()), 6),
            "ci95": _ci(delta_brier),
            "p_lt_zero": round(float((delta_brier < 0).mean()), 4),
        },
    }


def summarize(df, bootstrap_reps=10000, seed=42):
    y = df["actual_label"].to_numpy()
    baseline_metrics = point_metrics(y, df[PROB_COLUMNS["historical_rate"]])
    models = {"historical_rate": baseline_metrics}
    for name, column in PROB_COLUMNS.items():
        if name == "historical_rate":
            continue
        models[name] = point_metrics(
            y, df[column], reference_brier=baseline_metrics["brier_score"]
        )
    up_rate = float(np.mean(y))
    secondary = {}
    for name in ("per_topic_rate", "momentum_7v7"):
        secondary[name] = {
            "bootstrap": paired_cluster_bootstrap(
                df, prob_b=PROB_COLUMNS[name], reps=bootstrap_reps, seed=seed
            ),
            "mcnemar": mcnemar(
                y,
                df[PROB_COLUMNS["historical_rate"]],
                df[PROB_COLUMNS[name]],
            ),
        }
    return {
        "n_predictions": int(len(df)),
        "n_dates": int(df["cutoff_date"].nunique()),
        "n_topics": int(df["topic"].nunique()),
        "label_balance": {
            "up_rate": round(up_rate, 4),
            "always_up_accuracy": round(up_rate, 4),
            "always_down_accuracy": round(1.0 - up_rate, 4),
        },
        "historical_rate_probability_range": [
            round(float(df[PROB_COLUMNS["historical_rate"]].min()), 6),
            round(float(df[PROB_COLUMNS["historical_rate"]].max()), 6),
        ],
        "momentum_probability_range": [
            round(float(df[PROB_COLUMNS["momentum_7v7"]].min()), 6),
            round(float(df[PROB_COLUMNS["momentum_7v7"]].max()), 6),
        ],
        "momentum_rule": momentum_rule_stats(df),
        "models": models,
        "paired_comparison": {
            "bootstrap": paired_cluster_bootstrap(
                df, reps=bootstrap_reps, seed=seed
            ),
            "mcnemar": mcnemar(y, df[PROB_COLUMNS["historical_rate"]],
                               df[PROB_COLUMNS["logistic_regression"]]),
        },
        "secondary_comparisons": secondary,
        "per_topic": per_topic_metrics(df),
        "calibration": {
            name: calibration_table(df, column)
            for name, column in PROB_COLUMNS.items()
        },
    }