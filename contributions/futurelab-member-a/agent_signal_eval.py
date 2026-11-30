"""Evaluate B-group Agent signals against frozen contexts and A benchmarks.

Descriptive only: at most 20 contexts, no significance or accuracy-lift claims.
Input: data/agent_signals.jsonl (or --signals), one JSON object per line,
following contracts/agent_signal.proposed.schema.json.

Run:
  python agent_signal_eval.py --signals data/agent_signals.jsonl
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
REPORTS = ROOT / "reports"
FEATURES = ["last7_sum", "prev7_sum", "last28_mean", "last7_std", "momentum_7d", "weekday"]
REQUIRED = {
    "schema_version", "simulation_run_id", "experiment_id", "topic", "cutoff_date",
    "source_cutoff", "horizon_days", "predicted_direction", "probability_calibrated",
    "agent_count", "rounds", "seed", "reasoning_summary",
}
FORBIDDEN = {"future7_sum", "label_up", "actual_label", "actual_outcome", "future"}


def load_signals(path):
    text = Path(path).read_text(encoding="utf-8").strip()
    if not text:
        raise SystemExit("信号文件为空")
    if text.startswith("["):
        signals = json.loads(text)
    else:
        signals = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not isinstance(signals, list):
        raise SystemExit("信号文件必须是 JSONL 或 JSON 数组")
    return signals


def load_contexts():
    bundle_path = DATA / "context_bundle_20_real.json"
    if bundle_path.exists():
        return json.loads(bundle_path.read_text(encoding="utf-8"))
    path = DATA / "agent_contexts.jsonl"
    if not path.exists():
        raise SystemExit("缺少 context bundle / agent_contexts")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def validate_signals(signals, contexts):
    errors = []
    context_map = {(b["topic"], b["cutoff_date"]): b for b in contexts}
    seen = set()
    for index, signal in enumerate(signals, 1):
        where = f"signal #{index}"
        missing = REQUIRED - set(signal)
        if missing:
            errors.append(f"{where}: missing fields {sorted(missing)}")
            continue
        try:
            date.fromisoformat(signal["cutoff_date"])
            date.fromisoformat(signal["source_cutoff"])
        except ValueError:
            errors.append(f"{where}: cutoff_date/source_cutoff must be ISO dates")
        if signal["schema_version"] != "0.1.0-draft":
            errors.append(f"{where}: schema_version must be 0.1.0-draft")
        if signal["predicted_direction"] not in ("up", "down"):
            errors.append(f"{where}: predicted_direction must be up/down")
        if signal["horizon_days"] != 7:
            errors.append(f"{where}: horizon_days must be 7")
        if signal["source_cutoff"] != signal["cutoff_date"]:
            errors.append(f"{where}: source_cutoff must equal cutoff_date")
        if signal["probability_calibrated"] is not False:
            errors.append(f"{where}: probability_calibrated must be false")
        probability = signal.get("probability_up")
        if probability is not None:
            if isinstance(probability, bool) or not isinstance(probability, (int, float)):
                errors.append(f"{where}: probability_up must be a number or null")
            elif not 0 <= probability <= 1:
                errors.append(f"{where}: probability_up must be in [0, 1]")
        if FORBIDDEN & set(signal):
            errors.append(f"{where}: future fields are forbidden: {sorted(FORBIDDEN & set(signal))}")
        key = (signal["topic"], signal["cutoff_date"])
        if key in seen:
            errors.append(f"{where}: duplicate topic/cutoff {key}")
        seen.add(key)
        if key not in context_map:
            errors.append(f"{where}: no frozen context for {key}")
        elif signal["experiment_id"] != context_map[key]["experiment_id"]:
            errors.append(
                f"{where}: experiment_id mismatch, expected {context_map[key]['experiment_id']}"
            )
    return errors


def build_benchmarks(contexts, samples):
    xall = pd.concat(
        [samples[FEATURES], pd.get_dummies(samples["topic"], prefix="topic", dtype=int)],
        axis=1,
    ).astype(float)
    truth = {
        (row.topic, row.cutoff_date.strftime("%Y-%m-%d")): int(row.label_up)
        for row in samples.itertuples()
    }
    benchmarks = {}
    for cutoff_text in sorted({bundle["cutoff_date"] for bundle in contexts}):
        cutoff = pd.Timestamp(cutoff_text)
        train_mask = samples["target_end"] < cutoff
        ytrain = samples.loc[train_mask, "label_up"].astype(int)
        if train_mask.sum() < 100 or ytrain.nunique() < 2:
            raise SystemExit(f"cutoff {cutoff_text}: insufficient training history")
        historical_rate = float(ytrain.mean())
        model = make_pipeline(
            StandardScaler(), LogisticRegression(max_iter=1000, random_state=42)
        )
        model.fit(xall.loc[train_mask], ytrain)
        for bundle in (b for b in contexts if b["cutoff_date"] == cutoff_text):
            key = (bundle["topic"], cutoff_text)
            row_mask = (samples["topic"] == bundle["topic"]) & (
                samples["cutoff_date"] == cutoff
            )
            if row_mask.sum() != 1:
                raise SystemExit(f"cutoff {cutoff_text}: sample row missing for {bundle['topic']}")
            benchmarks[key] = {
                "actual_label": truth[key],
                "historical_rate_probability": historical_rate,
                "logistic_probability": float(
                    model.predict_proba(xall.loc[row_mask])[0, 1]
                ),
            }
    return benchmarks


def evaluate(signals, benchmarks):
    rows = []
    for signal in signals:
        key = (signal["topic"], signal["cutoff_date"])
        bench = benchmarks[key]
        rows.append({
            "topic": signal["topic"],
            "cutoff_date": signal["cutoff_date"],
            "agent_prediction": int(signal["predicted_direction"] == "up"),
            "agent_probability": signal.get("probability_up"),
            "actual_label": bench["actual_label"],
            "historical_rate_probability": bench["historical_rate_probability"],
            "logistic_probability": bench["logistic_probability"],
        })
    frame = pd.DataFrame(rows)
    y = frame["actual_label"].to_numpy(dtype=float)
    probabilities = frame["agent_probability"]
    has_probability = probabilities.notna().all()
    agent_brier = (
        float(np.mean((probabilities.to_numpy(dtype=float) - y) ** 2))
        if has_probability else None
    )
    historical_brier = float(
        np.mean((frame["historical_rate_probability"].to_numpy() - y) ** 2)
    )
    logistic_brier = float(
        np.mean((frame["logistic_probability"].to_numpy() - y) ** 2)
    )

    def accuracy(prediction):
        return float(np.mean(np.asarray(prediction) == y))

    per_topic = []
    for topic, group in frame.groupby("topic", sort=True):
        topic_y = group["actual_label"].to_numpy(dtype=float)
        topic_prob = group["agent_probability"]
        per_topic.append({
            "topic": topic,
            "n": int(len(group)),
            "agent_accuracy": round(float(np.mean(group["agent_prediction"] == topic_y)), 4),
            "historical_rate_accuracy": round(
                float(np.mean((group["historical_rate_probability"] >= 0.5) == topic_y)), 4
            ),
            "logistic_accuracy": round(
                float(np.mean((group["logistic_probability"] >= 0.5) == topic_y)), 4
            ),
            "agent_brier": (
                round(float(np.mean((topic_prob.to_numpy(dtype=float) - topic_y) ** 2)), 4)
                if topic_prob.notna().all() else None
            ),
        })
    return {
        "n_signals": int(len(frame)),
        "n_with_probability": int(probabilities.notna().sum()),
        "agent": {
            "accuracy": round(accuracy(frame["agent_prediction"]), 4),
            "brier_score": round(agent_brier, 4) if agent_brier is not None else None,
        },
        "benchmarks_same_rows": {
            "historical_rate": {
                "accuracy": round(
                    accuracy((frame["historical_rate_probability"] >= 0.5).astype(int)), 4
                ),
                "brier_score": round(historical_brier, 4),
            },
            "logistic_regression": {
                "accuracy": round(
                    accuracy((frame["logistic_probability"] >= 0.5).astype(int)), 4
                ),
                "brier_score": round(logistic_brier, 4),
            },
        },
        "per_topic": per_topic,
    }


def render_report(result, contexts, signals_path):
    lines = [
        "# FutureSim V0.1 · Agent 信号增量检验（描述性）",
        "",
        f"生成日期：{date.today().isoformat()}  ",
        f"信号文件：`{signals_path}`  ",
        f"覆盖：{result['n_signals']} / {len(contexts)} 个冻结上下文",
        "",
        "## 口径",
        "",
        "- 本报告只做描述性对比：样本上限 20，不做显著性检验，不宣称准确率提升。",
        "- Agent 概率若提供，必须声明未校准；仿真频率不是概率。",
        "- 基准与主回测一致：同一 cutoff 重新训练 historical_rate 与 logistic_regression。",
        "",
        "## 总体",
        "",
        "| 预测器 | Accuracy | Brier |",
        "|---|---|---|",
        f"| Agent（方向） | {result['agent']['accuracy']:.4f} | "
        f"{result['agent']['brier_score'] if result['agent']['brier_score'] is not None else 'n/a'} |",
        f"| historical_rate | {result['benchmarks_same_rows']['historical_rate']['accuracy']:.4f} | "
        f"{result['benchmarks_same_rows']['historical_rate']['brier_score']:.4f} |",
        f"| logistic_regression | {result['benchmarks_same_rows']['logistic_regression']['accuracy']:.4f} | "
        f"{result['benchmarks_same_rows']['logistic_regression']['brier_score']:.4f} |",
        "",
        "## 分主题",
        "",
        "| 主题 | n | Agent Acc | 基线 Acc | 逻辑回归 Acc | Agent Brier |",
        "|---|---|---|---|---|---|",
    ]
    for row in result["per_topic"]:
        lines.append(
            f"| {row['topic']} | {row['n']} | {row['agent_accuracy']:.4f} | "
            f"{row['historical_rate_accuracy']:.4f} | {row['logistic_accuracy']:.4f} | "
            f"{row['agent_brier'] if row['agent_brier'] is not None else 'n/a'} |"
        )
    lines += [
        "",
        "## 结论边界",
        "",
        "- n ≤ 20，任何差值都可能是噪声；不得据此宣称 Agent 有增量价值。",
        "- 若 Agent 表现接近或低于多数类基线，应如实报告无提升。",
        "- 若要检验增量，需在 v0.2 中用新的预注册窗口扩大样本。",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signals", default=str(DATA / "agent_signals.jsonl"))
    parser.add_argument("--output", default=str(DATA / "agent_signal_eval.json"))
    parser.add_argument("--report", default=str(REPORTS / "agent_signal_report.md"))
    args = parser.parse_args()
    signals_path = Path(args.signals)
    if not signals_path.exists():
        raise SystemExit(
            "未找到信号文件。请 B 组按 contracts/agent_signal.proposed.schema.json "
            f"输出 JSONL 到 {signals_path} 后重跑。"
        )
    contexts = load_contexts()
    signals = load_signals(signals_path)
    errors = validate_signals(signals, contexts)
    if errors:
        raise SystemExit("信号校验失败：\n- " + "\n- ".join(errors))
    samples = pd.read_csv(
        DATA / "samples.csv", encoding="utf-8-sig", parse_dates=["cutoff_date", "target_end"]
    ).sort_values(["cutoff_date", "topic"]).reset_index(drop=True)
    benchmarks = build_benchmarks(contexts, samples)
    result = evaluate(signals, benchmarks)
    covered = {(signal["topic"], signal["cutoff_date"]) for signal in signals}
    missing = [
        {"topic": bundle["topic"], "cutoff_date": bundle["cutoff_date"]}
        for bundle in contexts
        if (bundle["topic"], bundle["cutoff_date"]) not in covered
    ]
    result["contexts_total"] = len(contexts)
    result["missing_contexts"] = missing
    result["notes"] = [
        "描述性检验；n<=20，不做显著性宣称。",
        "Agent 概率为未校准信号；仿真频率不等于概率。",
        "基准在同一行集合上重新训练，criterion 与主回测一致。",
    ]
    output = Path(args.output)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORTS.mkdir(exist_ok=True)
    report_path = Path(args.report)
    report_path.write_text(render_report(result, contexts, signals_path), encoding="utf-8")
    print(f"[DONE] {output}")
    print(f"[DONE] {report_path}")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()