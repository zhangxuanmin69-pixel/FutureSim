"""FutureSim A - 简单步进式历史回测（基线 vs 逻辑回归）.

每个预测时点只训练已知真实结果的数据。不可随机打乱时序划分。
输出扩展评估：BSS、按 cutoff_date 聚类的配对 bootstrap、McNemar、
分主题指标与校准表，详见 metrics.py。
"""
from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import metrics

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
FEATURES = ["last7_sum", "prev7_sum", "last28_mean", "last7_std", "momentum_7d", "weekday"]
TARGET_DEFINITION = "next7_views_sum > last7_views_sum"
AVAILABILITY_NOTE = (
    "cutoff_date 是最后一个已观测日；prediction_time = cutoff_date + 1 天 00:00 UTC，"
    "假设当日浏览量届时已发布。源 API 不提供逐条发布时间，因此这是回顾式基准，"
    "不是已验证的时点快照。"
)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", default=str(DATA / "samples.csv"))
    parser.add_argument("--predictions", default=str(DATA / "backtest_predictions.csv"))
    parser.add_argument("--metrics", default=str(DATA / "backtest_metrics.json"))
    parser.add_argument("--bootstrap-reps", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def load_dataset_version():
    manifest_path = DATA / "dataset_manifest.json"
    if not manifest_path.exists():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    return manifest.get("raw_sha256")


def main():
    args = parse_args()
    source = Path(args.samples)
    if not source.exists():
        raise SystemExit("先执行 python build_dataset.py build")
    df = pd.read_csv(source, parse_dates=["cutoff_date", "target_end"])
    df = df.sort_values(["cutoff_date", "topic"]).reset_index(drop=True)
    # 话题 one-hot 属于已知静态元数据，不含未来事件值。
    topic_features = pd.get_dummies(df["topic"], prefix="topic", dtype=int)
    xall = pd.concat([df[FEATURES], topic_features], axis=1).astype(float)
    # 固定日期回测，统一在周三预测；不根据回测效果挑选时点。
    dates = pd.date_range("2025-01-01", "2025-12-17", freq="7D")
    predictions = []
    for date in dates:
        # 严格禁止训练样本的结果跨过本次预测日期：需要 label 已经揭晓。
        train_mask = df["target_end"] < date
        test_mask = df["cutoff_date"] == date
        if not test_mask.any() or train_mask.sum() < 100:
            continue
        ytrain = df.loc[train_mask, "label_up"].astype(int)
        if ytrain.nunique() < 2:
            continue
        xt, xv = xall.loc[train_mask], xall.loc[test_mask]
        yt = df.loc[test_mask, "label_up"].astype(int)
        train_df = df.loc[train_mask]
        baseline_probability = float(ytrain.mean())
        topic_rates = train_df.groupby("topic")["label_up"].mean()
        rule_up_train = train_df["last7_sum"] > train_df["prev7_sum"]
        p_up_if_rule_up = (
            float(train_df.loc[rule_up_train, "label_up"].mean())
            if rule_up_train.any() else baseline_probability
        )
        p_up_if_rule_down = (
            float(train_df.loc[~rule_up_train, "label_up"].mean())
            if (~rule_up_train).any() else baseline_probability
        )
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000, random_state=args.seed))
        model.fit(xt, ytrain)
        model_probability = model.predict_proba(xv)[:, 1]
        prediction_time = (date + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")
        for j, (row_idx, r) in enumerate(df.loc[test_mask].iterrows()):
            rule_up = bool(r["last7_sum"] > r["prev7_sum"])
            predictions.append({
                "topic": r["topic"],
                "cutoff_date": str(date.date()),
                "prediction_time": prediction_time,
                "target_end": str(r["target_end"].date()),
                "actual_label": int(yt.loc[row_idx]),
                "historical_rate_probability": round(baseline_probability, 6),
                "per_topic_rate_probability": round(
                    float(topic_rates.get(r["topic"], baseline_probability)), 6
                ),
                "momentum_probability": round(
                    p_up_if_rule_up if rule_up else p_up_if_rule_down, 6
                ),
                "momentum_direction": int(rule_up),
                "logistic_probability": round(float(model_probability[j]), 6),
                "training_samples": int(train_mask.sum()),
            })
    if not predictions:
        raise SystemExit("未生成回测结果：检查样本日期、类别或训练样本数")
    pred = pd.DataFrame(predictions)
    prediction_path = Path(args.predictions)
    pred.to_csv(prediction_path, index=False, encoding="utf-8-sig")

    summary = metrics.summarize(
        pred, bootstrap_reps=args.bootstrap_reps, seed=args.seed
    )
    result = {
        "dataset_version": load_dataset_version(),
        "target_definition": TARGET_DEFINITION,
        "availability_assumption": AVAILABILITY_NOTE,
        "date_min": pred.cutoff_date.min(),
        "date_max": pred.cutoff_date.max(),
        **summary,
        # 保持旧版字段，C 组现有读取逻辑不受影响。
        "model_scores": {
            name: {
                "accuracy": values["accuracy"],
                "brier_score": values["brier_score"],
            }
            for name, values in summary["models"].items()
        },
        "notes": [
            "时间步进回测；测试标签仅用于评分。",
            "historical_rate 基线为训练窗上涨频率；其概率在本次测试中未越过 0.5 时等价于恒预测下跌。",
            "置信区间按 cutoff_date 聚类重采样，日期内 5 个主题共享冲击。",
            "agent_contexts / context_bundle 仅用于定性演示，不可用于宣称准确率提升。",
        ],
    }
    metrics_path = Path(args.metrics)
    metrics_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print("[DONE] 回测结果:", prediction_path)
    print(json.dumps({key: result[key] for key in [
        "n_predictions", "n_dates", "n_topics", "label_balance",
        "historical_rate_probability_range", "models", "paired_comparison",
    ]}, ensure_ascii=False, indent=2))
    print("指标文件:", metrics_path)
    print("说明：时间步进回测，测试用的真实标签仅用于评分。历史 API 不是已验证的当时实时快照。")


if __name__ == "__main__":
    main()