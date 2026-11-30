# FutureSim A 组阶段记录与下一步

更新时间：2026-11-26

## 本轮已完成

1. V0.2 自动化测试：6/6 通过。
2. 2026 回顾式独立时段协议完整性检查：PASS。
3. 原始数据 SHA256 与 dataset_manifest.json 一致。
4. 原始数据 3,655 行；5 个主题各 731 天；无重复日期、无缺失日、无负浏览量。
5. 训练样本 3,485 条；上涨标签总体占比 46.08%。
6. 20 份 ContextBundle，共 560 条历史观测；20 条 A 组基线预测与 experiment_id 一一对应。

## 本轮新增

- audit_v02.py：只读数据质量审计脚本。
- reports/data_quality_v02.md：数据质量审计报告。
- data/v02/data_quality.json：审计机器可读结果。
- run_holdout_2026.ps1：本地交互式运行脚本，执行时提示输入 Wikimedia 联系邮箱；邮箱只存于当前进程环境，不写入文件。

## 冻结的 2026 实验

- 冻结模型：hist_gradient_boosting。
- 参考基线：historical_rate。
- 选模依据：2024 年滚动验证 Brier Score。
- 2026 截止日：43 个，每周一次，2026-01-07 至 2026-10-28。
- 每个截止日 5 个主题；预测未来 7 天。
- 下载日期范围：2026-01-01 至 2026-11-04。
- 训练规则：仅使用 target_end < cutoff_date 的已揭晓样本。
- 协议文件：data/v02/holdout_2026/protocol.json。
- 当前协议哈希检查已通过；不要修改 forecast_v02.py、holdout_v02.py 或 selection.json，否则冻结协议会拒绝运行。

## 仍待完成

2026 数据尚未下载，因为本机当前 PowerShell 环境没有配置符合要求的 WIKIMEDIA_USER_AGENT。没有擅自伪造联系邮箱。

在 VS Code PowerShell 中执行：

    cd D:\ai\qoder-in
    .\run_holdout_2026.ps1

脚本会提示输入有效联系邮箱，随后下载 2026 数据并执行冻结回测。邮箱不会写入项目文件。

## 结果位置

- data/v02/holdout_2026/raw_2026.csv
- data/v02/holdout_2026/manifest.json
- data/v02/holdout_2026/predictions.csv
- data/v02/holdout_2026/metrics.json

## 解释边界

即使 2026 回测优于基线，也只能称为 out-of-period retrospective validation。Wikimedia 历史接口没有提供每条统计记录的历史 published_at / available_at，因此不能证明这些数据在当时实际可用，也不能称为实时前瞻预测。
