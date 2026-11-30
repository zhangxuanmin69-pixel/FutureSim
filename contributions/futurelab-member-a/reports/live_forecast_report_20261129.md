# FutureLab A 组实时预测与前瞻验证报告

日期：2026-11-29

## 1. 本轮目标

在不修改 V0.1/V0.2 冻结数据、模型选择记录和 2026 回测协议的前提下，建立一个与真实数据延迟匹配的实时预测实验，输出可审计的 ContextBundle、传统基线预测和未来评分链路。

## 2. 新预测目标

当前采集策略的结束日期为 UTC 当前日期减 2 天。为了确保目标区间完全位于真实预测时间之后，定义新的独立目标：

- latest_observed_date = prediction_date_utc - 2 days
- target_start_date = prediction_date_utc + 1 day = latest_observed_date + 3 days
- target_end_date = target_start_date + 6 days = latest_observed_date + 9 days
- 标签：未来 7 天浏览量总和是否大于最新已观测日期之前（含当天）的 7 天浏览量总和。

target_id：lag2_next7_sum_gt_last7_observed_sum_v1

该目标与团队 V0.2 的 next7_views_sum > last7_views_sum 不同，因为中间排除了两个尚未观测的日历日期；也与原始任务书 t+7 单日值目标不同。三个目标不能混用指标。

## 3. 训练样本与时间边界

训练数据：
- 来源：data/raw_pageviews.csv。
- 日期范围：2024-01-01 至 2025-12-31。
- 原始行数：3,655。
- 主题：5 个。
- SHA256：ed87341cd1b5148bd9ec35c5d2738e877f7490340193300ab951a9cf947314e1。
- 数据集抓取时间：2026-11-24T12:51:50.843797+00:00。
- 新目标训练样本：3,475 条。

每个训练样本：
- 特征仅使用截止日 t 及之前 28 天。
- 排除 t+1、t+2。
- 目标窗口为 t+3 至 t+9，共 7 天。
- 训练时只允许使用 target_end <= latest_observed_date 的已成熟标签。

## 4. 2024 滚动验证与模型选择

验证区间：2024-07-03 至 2024-12-18，每周一个 cutoff，共 25 个 cutoff、125 个主题样本。

| 模型 | Accuracy | Directional Coverage | Brier | Log Loss |
|---|---:|---:|---:|---:|
| constant_0_5 | 不适用 | 0% | 0.2500 | 0.6931 |
| historical_rate | 0.4800 | 100% | 0.2587 | 0.7108 |
| relative_logistic | 0.4880 | 100% | 0.2673 | 0.7280 |
| hist_gradient_boosting | 0.5120 | 100% | 0.2713 | 0.7394 |
| v01_logistic | 0.3760 | 100% | 0.2787 | 0.7578 |

constant_0_5 在验证集上取得最低 Brier。它没有方向性覆盖，因此 Accuracy 不适用，预测状态为 abstain。没有拟合模型在 2024 验证集上优于该无技巧基准。

## 5. 2025 探索性结果

2025 已被之前的 V0.1 项目工作检查过，因此只能作为探索性结果。

| 模型 | Accuracy | Brier | Log Loss |
|---|---:|---:|---:|
| relative_logistic | 0.6196 | 0.2217 | 0.6308 |
| hist_gradient_boosting | 0.6314 | 0.2320 | 0.6555 |
| constant_0_5 | 不适用 | 0.2500 | 0.6931 |
| historical_rate | 0.5333 | 0.2503 | 0.6938 |
| v01_logistic | 0.5255 | 0.2520 | 0.7979 |

不能使用这组已探索数据重新选择模型并声称获得独立测试结论。

## 6. 本次真实预测记录

- experiment_id：futurelab-live-20261129T094329Z-29478c4c
- prediction_time_utc：2026-11-29T09:43:29+00:00
- latest_observed_date：2026-11-27
- target：2026-11-30 至 2026-12-06
- selected_model：constant_0_5
- training_samples：3,475
- training_last_target_end：2025-12-31
- topic predictions：5 条
- 所有主题概率：0.5
- 所有主题状态：abstain_no_validated_directional_edge
- probability_calibrated：false

候选模型的单次输出也写入预测快照，但均标记为未校准诊断值，不作为正式预测结论。

## 7. 不可覆盖台账与哈希

预测台账：
data/prospective/live_v3/predictions/ledger.jsonl

当前记录数：1
哈希链：valid
预测快照核验：1/1
最新 record_sha256：
068b03934d393832dc1a8d0203b76b9fa9a0108e297132e700e662060905434f

ContextBundle：
data/prospective/live_v3/context_bundles/futurelab-live-20261129T094329Z-29478c4c/

每个主题 28 条连续历史观测，history_sha256 与 context_bundle_sha256 均记录在 manifest。

## 8. 自动前瞻评分

新增 score_live_predictions.py。评分采用独立 append-only score ledger，不修改预测台账。

稳定性门槛：
- target_end 至少过去 7 天；
- 每个目标日期至少有两次完整采集；
- 两次采集间隔至少 24 小时；
- 最近两次目标值一致。

本轮执行结果：pending，0 条评分。目标窗口尚未发生，属于预期状态。预计最早在 2026-12-15 的每日采集后具备评分条件，仍需实际数据通过稳定性检查。

## 9. Agent 对接

已新增：
- contracts/live_context_bundle.schema.json
- contracts/live_prediction_batch.schema.json
- contracts/live_agent_signal.schema.json
- docs/A_TO_BC_HANDOFF_LIVE_20261129.md

B 应使用本轮五个 ContextBundle 运行 MiroFish；C 应按 experiment_id、topic、时间窗口和 context_bundle_sha256 校验 AgentSignal。

Agent 的模拟投票比例不能直接当作校准概率。A 的基线预测和 Agent 输出必须分别保存，之后在相同目标标签上比较 Brier、Log Loss、方向准确率与覆盖率。

## 10. 重要限制

- 2024/2025 历史数据的逐日发布时间未知，历史滚动验证不是严格的历史实时可用性回放。
- 当前 50% 结果代表弃权，不代表模型准确预测。
- Wikipedia 页面浏览量是主题关注度代理指标，不是现实事件概率。
- 当前没有完成任何未来目标的前瞻评分。
- 不得把 V0.2、原始任务书 t+7 和 lag2 新目标的指标混合。
