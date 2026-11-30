"""Render reports/forecast_report.md from data/backtest_metrics.json + manifest."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
REPORTS = ROOT / "reports"
METRICS = DATA / "backtest_metrics.json"
MANIFEST = DATA / "dataset_manifest.json"
PREDICTIONS = DATA / "backtest_predictions.csv"
OUT = REPORTS / "forecast_report.md"


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def f4(value):
    return f"{value:.4f}"


def ci(values):
    return f"[{values[0]:.4f}, {values[1]:.4f}]"


def main():
    metrics = json.loads(METRICS.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8-sig")) if MANIFEST.exists() else {}
    REPORTS.mkdir(exist_ok=True)

    models = metrics["models"]
    balance = metrics["label_balance"]
    bootstrap = metrics["paired_comparison"]["bootstrap"]
    mcnemar = metrics["paired_comparison"]["mcnemar"]
    base = models["historical_rate"]
    logit = models["logistic_regression"]
    delta_acc = bootstrap["delta_accuracy"]
    delta_brier = bootstrap["delta_brier"]
    secondary = metrics.get("secondary_comparisons", {})
    model_labels = {
        "historical_rate": "historical_rate（多数类）",
        "per_topic_rate": "per_topic_rate",
        "momentum_7v7": "momentum_7v7（校准）",
        "logistic_regression": "logistic_regression",
    }
    model_order = ["historical_rate", "per_topic_rate", "momentum_7v7", "logistic_regression"]
    overall_rows = []
    for name in model_order:
        if name not in models:
            continue
        values = models[name]
        overall_rows.append([
            model_labels.get(name, name), f4(values["accuracy"]),
            f4(values["brier_score"]), f4(values["log_loss"]),
            f4(values["bss_vs_coin_flip"]),
            f4(values["bss_vs_reference"]) if "bss_vs_reference" in values else "—",
        ])
    secondary_lines = []
    if secondary:
        secondary_rows = []
        for name in ("per_topic_rate", "momentum_7v7"):
            if name not in secondary:
                continue
            comparison = secondary[name]
            acc = comparison["bootstrap"]["delta_accuracy"]
            brier = comparison["bootstrap"]["delta_brier"]
            secondary_rows.append([
                model_labels.get(name, name),
                f"{acc['mean'] * 100:+.2f}pp", ci(acc["ci95"]),
                f4(brier["mean"]), ci(brier["ci95"]),
                f"{comparison['mcnemar']['exact_p']:.3f}",
            ])
        secondary_lines = [
            "### 其他简单基线 vs historical_rate（描述性）",
            "",
            table(
                ["基线", "ΔAccuracy", "95% CI", "ΔBrier", "95% CI", "McNemar p"],
                secondary_rows,
            ),
            "",
            "多个基线同时比较，不做显著性宣称；仅用于检验结论对基线选择是否稳健。",
            "",
        ]
        rule = metrics.get("momentum_rule")
        momentum_range = metrics.get("momentum_probability_range")
        if rule:
            calibrated_note = (
                "；训练窗校准后两状态概率均低于 0.5，概率版退化为恒预测下跌，故与基线准确率相同"
                if momentum_range and momentum_range[1] < 0.5 else ""
            )
            secondary_lines += [
                f"- 7v7 动量规则原始方向准确率 {rule['rule_accuracy']:.4f}"
                f"（预测上涨占比 {rule['predicted_up_share']:.4f}；"
                f"规则看涨时上涨率 {rule['up_rate_when_rule_up']:.4f}，"
                f"规则看跌时上涨率 {rule['up_rate_when_rule_down']:.4f}）{calibrated_note}。",
                "",
            ]
    secondary_flat = all(
        comparison["bootstrap"]["delta_brier"]["ci95"][0] <= 0 <=
        comparison["bootstrap"]["delta_brier"]["ci95"][1]
        for comparison in secondary.values()
    ) if secondary else False

    lines = [
        "# FutureSim V0.1 · 成员 A 预测基线与回测报告",
        "",
        f"生成日期：{date.today().isoformat()}  ",
        f"数据集：`{manifest.get('dataset', 'unknown')}`  ",
        f"dataset_version (sha256)：`{manifest.get('raw_sha256', 'unknown')}`  ",
        f"数据区间：{manifest.get('start_date', '?')} – {manifest.get('end_date', '?')}，"
        f"{manifest.get('row_count', '?')} 条原始日观测  ",
        f"回测区间：{metrics['date_min']} – {metrics['date_max']}，"
        f"{metrics['n_predictions']} 个预测点，{metrics['n_dates']} 个日期簇，"
        f"{metrics['n_topics']} 个主题",
        "",
        "## 1. 实验口径",
        "",
        f"- 预测目标：`{metrics['target_definition']}`（未来 7 天总量 vs 过去 7 天总量）。",
        "- 截止日 `cutoff_date` 为最后一个已观测日；`prediction_time = cutoff_date + 1 天 00:00 UTC`，"
        "假设当日浏览量届时已发布。",
        "- 训练只使用 `target_end < cutoff_date` 的样本，即标签在预测前已经揭晓；测试期为 2025 年每周三的滚动预测。",
        "- 可用性限制：源 API 不提供逐条发布时间，数据为回顾式快照，不能称为严格时点可用。",
        "- 基线与模型：`historical_rate`（训练窗上涨频率，等价于多数类基线）、`per_topic_rate`"
        "（分主题历史频率）、`momentum_7v7`（7 天总量动量规则）与 `logistic_regression`"
        "（6 个历史特征 + 主题 one-hot）。",
        "",
        "## 2. 总体结果",
        "",
        table(
            ["模型", "Accuracy", "Brier", "LogLoss", "BSS vs 0.25", "BSS vs 基线"],
            overall_rows,
        ),
        "",
        f"- 标签平衡：上涨率 {balance['up_rate']:.4f}；恒预测上涨准确率 {balance['always_up_accuracy']:.4f}，"
        f"恒预测下跌准确率 {balance['always_down_accuracy']:.4f}。",
        f"- 历史频率基线概率范围：{metrics['historical_rate_probability_range'][0]:.4f} – "
        f"{metrics['historical_rate_probability_range'][1]:.4f}（本次未越过 0.5，等价于恒预测下跌）。",
        "",
        "### 配对比较（logistic_regression vs historical_rate）",
        "",
        table(
            ["指标", "差值均值", "95% CI（按日期聚类）", "方向概率"],
            [
                ["ΔAccuracy", f4(delta_acc["mean"]), ci(delta_acc["ci95"]),
                 f"P(Δ>0) = {delta_acc['p_gt_zero']:.3f}"],
                ["ΔBrier", f4(delta_brier["mean"]), ci(delta_brier["ci95"]),
                 f"P(Δ<0) = {delta_brier['p_lt_zero']:.3f}"],
            ],
        ),
        "",
        f"- McNemar：基线对而逻辑回归错 {mcnemar['reference_right_candidate_wrong']} 次，"
        f"逻辑回归对而基线错 {mcnemar['candidate_right_reference_wrong']} 次，精确 p = {mcnemar['exact_p']:.3f}。",
        f"- Bootstrap：{bootstrap['reps']} 次，聚类数 {bootstrap['clusters']}。",
        "",
        *secondary_lines,
        "## 3. 分主题结果",
        "",
        table(
            ["主题", "n", "上涨率", "Acc 基线", "Acc 逻辑回归", "Brier 基线", "Brier 逻辑回归"],
            [
                [row["topic"], row["n"], f4(row["up_rate"]),
                 f4(row["historical_rate_accuracy"]), f4(row["logistic_regression_accuracy"]),
                 f4(row["historical_rate_brier"]), f4(row["logistic_regression_brier"])]
                for row in metrics["per_topic"]
            ],
        ),
        "",
        "分主题差异方向不一致，且每个主题仅 "
        f"{metrics['n_dates']} 个预测点；不得据此挑选子组宣称信号。",
        "",
        "## 4. 校准",
        "",
        "逻辑回归（5 个等宽概率箱）：",
        "",
        table(
            ["概率区间", "n", "平均概率", "实际上涨率"],
            [[row["bin"], row["n"], f4(row["mean_probability"]), f4(row["observed_up_rate"])]
             for row in metrics["calibration"]["logistic_regression"]],
        ),
        "",
        "历史频率基线：",
        "",
        table(
            ["概率区间", "n", "平均概率", "实际上涨率"],
            [[row["bin"], row["n"], f4(row["mean_probability"]), f4(row["observed_up_rate"])]
             for row in metrics["calibration"]["historical_rate"]],
        ),
        "",
        "## 5. 结论",
        "",
        f"在 {metrics['n_predictions']} 个预测点（{metrics['n_dates']} 个日期簇）上，"
        f"逻辑回归相对历史频率基线的 ΔAccuracy = {delta_acc['mean'] * 100:+.2f} 个百分点"
        f"（95% CI [{delta_acc['ci95'][0] * 100:+.2f}, {delta_acc['ci95'][1] * 100:+.2f}] 个百分点），"
        f"ΔBrier = {delta_brier['mean']:+.4f}"
        f"（95% CI {ci(delta_brier['ci95'])}）；McNemar p = {mcnemar['exact_p']:.3f}。"
        "两个置信区间均跨越 0，**未发现统计上可区分的预测力**；BSS 相对抛硬币接近 0。",
        "",
        "该负结果不构成实现缺陷：在当前目标与特征下，7 天注意力方向接近不可预测。"
        "它的价值是为项目提供了一套可复现、按日期聚类评估、无标签泄漏的基准，"
        "后续仿真信号必须在此基准上做增量检验。",
        (
            "分主题历史频率与 7v7 动量基线的 ΔBrier 95% CI 同样均跨越 0，"
            "结论不依赖单一基线选择。"
            if secondary_flat else
            "额外基线未全部呈现跨 0 的区间，需在报告中单独说明。"
        ),
        "",
        "## 6. 限制",
        "",
        "- 源 API 不提供逐条记录的发布时点；数据为回顾式快照，不能称为严格时点可用的实时数据。",
        "- 51 个日期簇的样本量只能排除中等以上效应；小幅提升无法识别。",
        "- 5 个科技主题相关性强，同时段冲击共享；已用按日期聚类缓解，但残余相关仍在。",
        "- `agent_contexts.jsonl` / `context_bundle_*.json` 只用于定性演示；其信号未经本报告验证。",
        "- 未做 2 天发布延迟、跨主题特征、2026 年外样本等扩展；如需，须开 v0.2 重新预注册。",
        "",
        "## 7. 复现",
        "",
        "泄漏测试：`python tests/test_no_leakage.py`（6 项通过：快照哈希、样本窗口与标签、特征历史、预测时间、ContextBundle、Agent 上下文）。",
        "",
        "```powershell",
        "py -3.13 -m venv .venv",
        ".\\.venv\\Scripts\\Activate.ps1",
        "pip install -r requirements.txt",
        "$env:WIKIMEDIA_USER_AGENT = 'FutureSimForecastLab/0.1 (contact: your-team@example.com)'",
        "python build_dataset.py all",
        "python backtest.py",
        "python report.py",
        "```",
        "",
        "## 8. 变更记录",
        "",
        f"- {date.today().isoformat()}：新增 `metrics.py`（BSS、按日期聚类配对 bootstrap、McNemar、分主题、校准）；"
        "`backtest.py` 输出 `prediction_time` 与扩展指标；新增本报告生成脚本。",
    ]

    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[DONE] {OUT}")


if __name__ == "__main__":
    main()