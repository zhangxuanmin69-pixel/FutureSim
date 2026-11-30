# Prospective data store

This directory is reserved for forward-looking captures. Historical V0.1/V0.2 data is not copied, merged, or overwritten here.

Run the collector from the project root:

- Status: .\run_prospective_capture.ps1 status
- Capture: .\run_prospective_capture.ps1 capture

Each run creates a new directory under runs/. Raw response bodies are retained and hashed. observations.jsonl stores one event per returned topic/date value, including first_observed_at_utc and later revisions.

Important:
- first_observed_at_utc is when this collector first saw a value; it is not Wikimedia's exact publication timestamp.
- A missing date is unknown, not zero.
- HTTP 404 is ambiguous between zero views and data not yet loaded.
- Do not use target dates that have already passed at prediction_time_utc.
- Configure a real Wikimedia User-Agent contact before making network requests.

See ../../docs/PROSPECTIVE_CAPTURE_GUIDE.md.


---

## 本机真实采集与自动任务状态（2026-11-29）

- 已在 Windows 当前用户环境中持久配置 WIKIMEDIA_USER_AGENT；联系方式不写入本目录，manifest 仅保存其 SHA256。
- 已完成两次真实采集，每次五个主题均返回 HTTP 200。
- Run 1：20261129T060919_f4fea8d0，175 条观测事件。
- Run 2：20261129T061406_d7d368be，175 条观测事件。
- 两次均覆盖 2026-10-24 至 2026-11-27；合计 350 条事件、175 个唯一主题-日期组合；每个主题 35 天。
- 第二次采集用于验证 Windows 计划任务执行，LastTaskResult=0。
- 每日任务：FutureLabProspectiveCaptureDaily，09:00（China Standard Time，UTC+08:00）。
- 运行要求：当前 Windows 用户登录；StartWhenAvailable 已启用。
- 日志目录：logs/。
- 下一次计划运行：2026-11-30 09:00（UTC+08:00）。

运行状态：从项目根目录执行 .\run_prospective_capture.ps1 status。


---

## 实时预测与延迟评分链路（2026-11-29）

正式实时实验目录：data/prospective/live_v3/

命令：
- 模型验证与冻结（仅首次）：.\run_live_forecast.ps1 evaluate
- 生成实时预测：.\run_live_forecast.ps1 predict
- 检查预测台账：.\run_live_forecast.ps1 verify-ledger
- 尝试成熟预测评分：.\run_live_scoring.ps1 score
- 检查评分台账：.\run_live_scoring.ps1 verify

### 预测时间协议
当前采集器固定保留 2 天延迟：
- latest_observed_date = UTC prediction date - 2 days
- target_start_date = UTC prediction date + 1 day
- target_end_date = target_start_date + 6 days
- 训练标签只允许 target_end <= latest_observed_date。

新目标与 V0.2 的未来 7 日总量目标、原始任务书 t+7 单日目标均分开保存。

### 预测台账
data/prospective/live_v3/predictions/ledger.jsonl

采用 previous_record_sha256 + record_sha256 哈希链。每个 experiment_id 有独立 JSON 快照，重复的输入快照与目标窗口会被拒绝。

### ContextBundle
data/prospective/live_v3/context_bundles/<experiment_id>/

每个 experiment_id 输出 5 个主题 Bundle 和 manifest.json。Schema 见 contracts/live_context_bundle.schema.json。

### AgentSignal
B 应使用 contracts/live_agent_signal.schema.json。模拟投票频率或 Agent 聚合分数不能直接当作校准概率；probability_calibrated 必须为 false。

### 延迟评分
score_live_predictions.py 只在以下条件全部满足时生成最终项目评分：
1. target_end 至少过去 7 天；
2. 每个目标日期至少有两次完整采集；
3. 最近两次采集间隔至少 24 小时；
4. 最近两次该日期的值一致。

评分写入独立目录 data/prospective/live_v3/scores/，不会修改预测台账。这里的“稳定”是项目自定义规则，不等同于供应方声明数据最终定稿。

scheduled_prospective_capture.ps1 已改为每次成功采集后自动调用评分器；目标尚未成熟时只报告 pending。
