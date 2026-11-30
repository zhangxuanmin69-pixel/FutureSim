# FutureLab A -> B/C：实时预测 ContextBundle 交付（2026-11-29）

## 1. 本轮 A 组交付状态

A 已完成首个实时预测实验的输入冻结、基线评估、预测台账和 Agent 输入包。

- experiment_id：futurelab-live-20261129T094329Z-29478c4c
- prediction_time_utc：2026-11-29T09:43:29+00:00
- latest_observed_date：2026-11-27
- target_start_date：2026-11-30
- target_end_date：2026-12-06
- horizon_days：7
- observation_lag_days：2
- topics：Artificial_intelligence、Bitcoin、ChatGPT、Nvidia、Tesla,_Inc.
- 每个主题：28 条连续日级历史观测（2026-10-31 至 2026-11-27）

## 2. B/C 应读取的文件

本轮正式交付目录：

data/prospective/live_v3/context_bundles/futurelab-live-20261129T094329Z-29478c4c/

目录内：
- manifest.json：5 个主题 Bundle 的相对路径与 SHA256。
- artificial_intelligence.json
- bitcoin.json
- chatgpt.json
- nvidia.json
- tesla_inc.json

对应 JSON Schema：
- contracts/live_context_bundle.schema.json
- contracts/live_agent_signal.schema.json
- contracts/live_prediction_batch.schema.json

A 的传统基线预测快照：
data/prospective/live_v3/predictions/futurelab-live-20261129T094329Z-29478c4c.json

A 的预测不可覆盖台账：
data/prospective/live_v3/predictions/ledger.jsonl

## 3. ContextBundle 语义

每个 Bundle 包含：
- prediction_time_utc：真正生成本次预测的 UTC 时间。
- latest_observed_date：输入数据中最新统计日期。
- target_start_date / target_end_date：本次要预测的未来区间。
- history：28 条连续日级浏览量。
- history_sha256：历史特征快照哈希。
- provenance：采集运行编号与 manifest 哈希。

重要：
- available_at = null。
- published_at = null。
- collector_first_observed_at_utc / collector_observed_at_utc 只表示本项目采集器观察到该值的时间，不是 Wikimedia 的真实发布时间。
- 不得将观测时间伪造成供应方发布时间。
- 不得将缺失日期补成 0。
- Bundle 是数值时间序列上下文，不包含未来真实值，也不包含未来新闻事实。

## 4. B 的 AgentSignal 返回约定

每个 topic 返回一个 live AgentSignal，必须：
- 原样返回 experiment_id。
- 原样返回 topic、prediction_time_utc、latest_observed_date、target_start_date、target_end_date。
- 返回对应 context_bundle_sha256，便于 A 校验输入是否一致。
- 返回 simulation_run_id、agent_count、rounds、seed。
- 返回 predicted_direction 与 reasoning_summary。
- probability_up 可以是数值或 null，但 probability_calibrated 必须为 false。
- 如果 probability_up 来自 Agent 投票比例或模拟频次，必须标注为未校准的聚合分数，不能称为真实概率。

Schema：contracts/live_agent_signal.schema.json

## 5. C 的 Gateway 校验要求

C 应校验：
1. experiment_id 与本轮 A Bundle 一致。
2. topic 与 Bundle 一致。
3. target_start/end 与 Bundle 一致。
4. context_bundle_sha256 与 manifest 中对应主题的 SHA256 一致。
5. AgentSignal 的 probability_calibrated 必须为 false。
6. 不允许 Agent 修改 A 的 prediction_time 或目标窗口。
7. 同一 experiment_id 的重复 simulation_run_id 应按幂等键处理，不能覆盖已有运行记录。

## 6. A 当前传统模型基线

A 的正式 V3 协议选择 constant_0_5：
- 2024 滚动验证 Brier = 0.2500。
- 其余拟合模型在同一验证集上的 Brier 均高于 0.25。
- 因此本轮传统模型不输出上涨/下跌方向，prediction_status 为 abstain_no_validated_directional_edge。
- 候选模型分数保留在预测快照中，仅用于诊断，均未校准。

2025 探索性回测中 relative_logistic 与 hist_gradient_boosting 的 Brier 分别为 0.2217 和 0.2320，但 2025 不作为新的独立确认性测试集，不能据此改选模型。

## 7. 前瞻评分安排

A 已实现 score_live_predictions.py：
- 每次成功采集后自动尝试评分。
- target_end 至少过去 7 天。
- 每个目标日期必须至少有两次完整采集，间隔至少 24 小时。
- 每个目标日期最近两次观测值必须相同。
- 满足后才将 actual_label、Brier、Log Loss 和候选模型 Brier 写入独立评分台账。
- 不满足则保持 pending，不生成虚假分数。

本轮 target_end 为 2026-12-06；按 2 天采集延迟和 7 天稳定等待规则，预计最早在 2026-12-15 的采集运行后具备评分条件，仍以实际完整数据和稳定性检查为准。

## 8. 版本说明

data/prospective/live/ 与 live_v2/ 为前期研究版本，保留供审计，不应作为当前正式交付。当前正式版本为 live_v3/。
