# FutureSim A 组阶段验收报告（2026-11-29）

## 1. 验收结论

A 组已完成现有团队预测目标的 V0.2 基线、滚动回测、数据质量审计、ContextBundle 导出，以及原始任务书 t+7 单日值目标的独立补充实验。

当前可验收为：预测算法与历史回测基础工程完成；2026 年冻结样本外回测尚未执行；严格历史时点可用性尚未得到证明。

## 2. 本轮实际新增

- forecast_spec_v01.py：独立实现原始任务书的 t+7 单日值目标。
- tests/test_forecast_spec_v01.py：4 项单元测试。
- run_spec_v01.ps1：本机一键执行测试和实验。
- docs/A_GROUP_SPEC_ALIGNMENT.md：原始任务书与团队契约的标签差异说明。
- data/spec_v01/：实际生成的验证预测、探索性预测、模型选择、指标和报告。
- data/README.md：数据字典、版本与时点边界说明。

## 3. 标签口径治理

原始 A 任务书：value[t+7] > value[t]。
当前 A/B/C 团队契约：next7_views_sum > last7_views_sum。

两者是不同预测任务。本次采用独立脚本和 data/spec_v01/ 输出目录，不覆盖 forecast_v02.py、holdout_v02.py、data/v02/、现有 ContextBundle 或团队合同。

## 4. 原始任务书口径实验结果

数据：2024-01-01 至 2025-12-31，5 个主题，3,655 条原始观测。原始数据 SHA256 与 manifest 一致。

### 2024 滚动验证

共 25 个截止日期 × 5 个主题 = 125 条预测/模型。

| 模型 | Accuracy | Brier | Log Loss |
|---|---:|---:|---:|
| historical_rate | 52.80% | 0.250467 | 0.694084 |
| relative_logistic | 53.60% | 0.244072 | 0.677776 |
| hist_gradient_boosting | 56.80% | 0.252920 | 0.704469 |

按 Brier Score 选择 relative_logistic。注意：HGB 的 Accuracy 较高，但概率质量以 Brier 衡量时不如 Logistic Regression，因此不能只看 Accuracy 选模型。

### 2025 探索性回测

共 51 个截止日期 × 5 个主题 = 255 条预测/模型。

| 模型 | Accuracy | Brier | Log Loss |
|---|---:|---:|---:|
| historical_rate | 56.08% | 0.248233 | 0.689614 |
| relative_logistic | 56.86% | 0.230946 | 0.648418 |
| hist_gradient_boosting | 56.86% | 0.231823 | 0.652509 |

选定模型 relative_logistic 相对 historical_rate 的 ΔBrier = -0.017287；4 周移动区块 Bootstrap 95% 描述性区间为 [-0.028069, -0.008968]。

2025 已在此前团队 V0.1 工作中检查，因此这里只能称探索性回测，不得称为新的独立确认集，也不得把该区间包装成确认性显著性结论。

## 5. 回归测试

2026-11-29 在本机 Python 虚拟环境执行：

- tests/test_forecast_v02.py：6/6 通过。
- tests/test_no_leakage.py：6/6 通过。
- tests/test_forecast_spec_v01.py：4/4 通过。
- run_spec_v01.ps1 PowerShell 语法解析：通过。

合计 16 项测试通过。

现有 V0.2 测试输出有 NumPy/Pandas timedelta deprecation warning，不影响本轮测试通过。由于 holdout_v02.py 对 forecast_v02.py 做 SHA256 冻结校验，本次没有修改冻结文件。

## 6. 既有团队链路状态

- 原始快照 SHA256：ed87341cd1b5148bd9ec35c5d2738e877f7490340193300ab951a9cf947314e1。
- V0.2 选定模型：hist_gradient_boosting。
- 2024 验证选模依据：Brier Score。
- 2026 冻结截止日：43 个（2026-01-07 至 2026-10-28）。
- 冻结训练规则：target_end < cutoff_date。
- 2026 协议完整性检查：PASS。
- 2026 原始数据、manifest、metrics：当前均不存在，尚未执行下载和评估。

## 7. 尚未完成与原因

### 2026 冻结回测

本机 WIKIMEDIA_USER_AGENT 当前未配置。Wikimedia 官方要求 API 请求使用可识别应用且带有联系信息的 User-Agent；联系信息可以是邮箱、相关网站 URL 或 Wiki 用户页。当前项目没有已确认的专用联系地址，因此没有伪造邮箱或冒用第三方项目网址，也没有绕过下载脚本的检查。

待有真实可联系的项目 URL 或邮箱后，按既有冻结协议执行下载和 evaluate。不得修改 selection.json、forecast_v02.py、holdout_v02.py 或 protocol.json 来迁就测试结果。

### 历史时点可用性

原始历史浏览量快照没有逐条 published_at / available_at。fetched_at_utc 是 2026 年下载时间，不能替代历史发布时间。因此目前属于回顾式历史回测，不是严格的实时前瞻验证。

### 预测目标的外部有效性

Wikipedia 页面浏览量衡量主题关注度，不等于现实事件本身的发生概率。当前实验只能验证浏览量序列预测，不能直接宣称能准确预测社会、经济或个人未来事件。

## 8. 当前文件位置

- 算法：forecast_spec_v01.py
- 测试：tests/test_forecast_spec_v01.py
- 一键脚本：run_spec_v01.ps1
- 原始任务书口径实验：data/spec_v01/
- 团队现有 V0.2：forecast_v02.py、holdout_v02.py、data/v02/
- 数据说明：data/README.md
- 标签对齐说明：docs/A_GROUP_SPEC_ALIGNMENT.md

## 9. 最终判断

A 组已具备可复现的双口径预测实验和防泄漏测试。当前最重要的后续工作不是继续增加模型复杂度，而是取得有可信历史发布时间的数据源，完成冻结的 2026 回顾式样本外回测，并进一步设计真正从预测时点开始记录数据的前瞻实验。


## 10. 前瞻数据采集链路（2026-11-29）

### 新增实现
- prospective_capture.py：独立的 Wikimedia 前瞻数据采集器。
- tests/test_prospective_capture.py：8 项 Mock HTTP 自动化测试。
- run_prospective_capture.ps1：统一 PowerShell 入口，支持 status / capture。
- docs/PROSPECTIVE_CAPTURE_GUIDE.md：采集配置、运行、字段与时间边界说明。
- data/prospective/README.md：前瞻数据存储规范。

### 采集策略
- 默认回看 35 天，查询结束日为 UTC 当前日期减 2 天。
- 五个固定主题逐个请求，串行执行，请求间隔 1.5 秒。
- 原始响应体按 run_id 保存，记录 SHA256 和可用响应头。
- observations.jsonl 记录 views、observed_at_utc、first_observed_at_utc、previous_views 和修订标志。
- 不把未返回日期补成 0；404 作为歧义状态记录。
- 完整 User-Agent 不落盘，只记录 SHA256。

### 自动化测试
- V0.2 模型：6/6。
- 既有数据泄漏检查：6/6。
- 原始任务书 t+7 目标：4/4。
- 前瞻采集器：8/8。
- 冻结的 2026 回测协议哈希检查：PASS。

本轮统一验收合计 24 项自动化测试通过，PowerShell 统一验收脚本退出码为 0。

### 当前真实采集状态
- data/prospective/runs 当前 0 次真实采集。
- 已执行 status 命令确认数据目录为空。
- 当前 Windows 环境未配置 WIKIMEDIA_USER_AGENT。
- 所有 8 项采集测试使用 Mock HTTP，不代表已成功访问 Wikimedia。
- 尚未注册 Windows 计划任务。

### 预测时间边界
API 存在数据延迟，因此不能把最新统计日期的次日直接当成预测开始日。后续实时预测必须让 target_start_date 晚于真实 prediction_time_utc，并且训练标签在该预测时点之前已经揭晓。

本轮只完成采集和溯源，不生成虚假的前瞻预测结果。


## 11. User-Agent 配置、真实采集与计划任务（2026-11-29）

### 联系方式配置
- 已将用户提供的邮箱配置到 Windows 当前用户范围的 WIKIMEDIA_USER_AGENT 环境变量。
- 项目文件、采集 manifest、原始响应及采集日志中均未发现该邮箱。
- manifest 仅保存 User-Agent SHA256。
- run_prospective_capture.ps1 在当前进程环境变量缺失时自动读取用户级环境变量。

### 真实采集
1. 20261129T060919_f4fea8d0：complete，5/5 HTTP 200，175 条观测事件。
2. 20261129T061406_d7d368be：complete，5/5 HTTP 200，175 条观测事件。

两个 run 均覆盖 2026-10-24 至 2026-11-27。合计 350 条事件，175 个唯一主题-日期组合（每主题 35 天），未发现缺失组合。两次观测间未检测到数值修订。

### Windows 计划任务
- 名称：FutureLabProspectiveCaptureDaily。
- 每天 09:00，China Standard Time（UTC+08:00）。
- 当前 Windows 用户交互式登录运行，不保存账户密码。
- StartWhenAvailable=true；IgnoreNew；20 分钟执行上限。
- 日志目录：data/prospective/logs/。
- 已通过 Start-ScheduledTask 手动触发，LastTaskResult=0。
- 下一次计划运行：2026-11-30 09:00（UTC+08:00）。

### 验收边界
本轮完成的是前瞻采集与定时存档，不代表预测模型已完成真实前瞻验证。必须持续观察 API 数据可用性和修订；未来目标期尚未发生之前不得计算前瞻预测得分。


## 12. Lag-aware 实时预测与前瞻评分（2026-11-29）

### 新增实现
- live_forecast.py：固定两天观测延迟的实时预测实验。
- tests/test_live_forecast.py：12 项测试。
- score_live_predictions.py：成熟预测延迟评分与稳定性检查。
- tests/test_score_live_predictions.py：8 项测试。
- run_live_forecast.ps1 / run_live_scoring.ps1：统一运行入口。
- contracts/live_context_bundle.schema.json。
- contracts/live_prediction_batch.schema.json。
- contracts/live_agent_signal.schema.json。
- docs/A_TO_BC_HANDOFF_LIVE_20261129.md。
- reports/live_forecast_report_20261129.md。

### 正式 V3 结果
- 正式目录：data/prospective/live_v3/。
- 目标：target_start = prediction UTC date + 1；target_end = start + 6。
- latest_observed_date = prediction UTC date - 2。
- 训练数据：2024-01-01 至 2025-12-31，SHA256 与原 manifest 一致。
- lag-aware 训练样本：3,475 条。
- 2024 滚动验证：125 个样本。
- constant_0_5 Brier = 0.2500；其余拟合模型 Brier 均大于 0.25。
- 正式选中 constant_0_5，5 个主题全部 abstain，不伪造方向性判断。
- 2025 relative_logistic / HGB 结果仅作探索，不用于选模。

### 首次预测
- experiment_id：futurelab-live-20261129T094329Z-29478c4c。
- prediction_time_utc：2026-11-29T09:43:29+00:00。
- target：2026-11-30 至 2026-12-06。
- ContextBundle：5 份，每份 28 条连续历史观测。
- prediction ledger：1 条，哈希链有效，快照核验通过。

### 自动评分
- score_live_predictions.py 已实现。
- 评分要求 target_end 至少过去 7 天，且目标日最近两次采集至少间隔 24 小时、数值相同。
- 评分独立写入 score ledger，不修改预测记录。
- 当前评分状态 pending，符合目标尚未发生的事实。
- scheduled_prospective_capture.ps1 已改为采集成功后自动尝试评分。

### 版本管理
- live/ 与 live_v2/ 保留为被后续修正取代的研究版本。
- live_v3/ 为正式版本；V0.1/V0.2 和冻结的 2026 协议未修改。


## 13. 最终统一验收（2026-11-29）
- 7 个测试套件共 50 项单元测试全部通过。
- Python 编译检查通过。
- V0.2 冻结协议哈希检查通过。
- live_v3 模型协议、预测台账哈希链与快照核验通过。
- 评分台账状态正常（当前 0 条，预测尚未成熟）。
- 3 份 live JSON Schema 可正常解析；实际 5 份 ContextBundle 与 PredictionBatch 结构检查通过。
- PowerShell 入口、计划任务脚本与统一验收脚本语法检查通过。
- 当前正式预测记录仍为 1 条，未覆盖或改写。
