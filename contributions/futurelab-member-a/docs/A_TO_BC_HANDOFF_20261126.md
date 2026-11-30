# FutureSim V0.1 — A 组给 B / C 组的接口交接（2026-11-26）

> 状态：A 组预测与回测已完成；ContextBundle 已导出；等待 B 组回传真实 AgentSignal。本文只说明已在本机验证的事实；尚未合并为团队最终 Schema。

## 当前数据与验证
- 根目录：`D:\ai\qoder-in`
- 真实数据：`data/raw_pageviews.csv`，5 个 Wikipedia 科技主题，2024-01-01 ～ 2025-12-31，3,655 行。
- 数据版本：`futuresim-wikipedia-pageviews-v0.1`；原始快照 SHA256 参阅 `data/dataset_manifest.json`。
- 任务：`next7_views_sum > last7_views_sum`，未来 7 日浏览量合计是否大于历史 7 日合计。
- 回测：`data/backtest_predictions.csv`，255 组；`data/backtest_metrics.json`；`reports/forecast_report.md`。
- 测试：`python tests/test_no_leakage.py`，2026-11-26 实际重跑 6/6 通过。
- A 组预测性能：历史频率基线 Accuracy 54.12%、Brier 0.2495；逻辑回归 Accuracy 55.29%、Brier 0.2501。无可靠增量预测力证据。

## 给 B 组 — 只读预测输入
1. 建议读取 `data/context_bundle_20_real.jsonl`（每行一个 ContextBundle，20 份真实历史上下文，每份 28 条观测）。
   - JSON 数组版：`data/context_bundle_20_real.json`
   - 单个例子：`data/context_bundle_single_real.json`
2. Schema 提案：`contracts/context_bundle.proposed.schema.json`。
3. 每条包含：`experiment_id`, `dataset_version`, `dataset_sha256`, `topic`, `cutoff_date`, `cutoff_time`, `horizon_days=7`, `target_definition`, `history[]`，以及 `provenance`。
4. 每条 history 记录具有 `timestamp`, `value`, `source`, `available_at=null`, `published_at=null`。
   - **`timestamp` 是观测日的日期表示（当日 00:00Z），不是数据发布时刻。**
   - `cutoff_time` 当前是日期字符串（YYYY-MM-DD），不是可审计的实时发布时间。
   - 源 API 不提供逐条发布时间 / 可获得时间；`fetched_at_utc` 是 2026 年的下载时间，严禁替代 `available_at`。
5. **绝对禁止**将 `data/samples.csv`、`data/backtest_predictions.csv`、未来标签或实际答案传给预测 Agent。只提供冻结的 ContextBundle。
6. 20 个上下文按 2025-09-01、10-01、11-01、12-01 × 5 个主题组合。不得在看到结果后选择“表现最好”的案例。
7. 每个上下文回传一条 AgentSignal，字段结构见 `contracts/agent_signal.proposed.schema.json`。
   示例（**仅为字段示意，非真实 Agent 运行结果，不可作实验数据**）：
   ```json
   {
     "schema_version": "0.1.0-draft",
     "simulation_run_id": "replace-with-real-run-id",
     "experiment_id": "wiki-artificial-intelligence-2025-09-01",
     "topic": "Artificial_intelligence",
     "cutoff_date": "2025-09-01",
     "source_cutoff": "2025-09-01",
     "horizon_days": 7,
     "predicted_direction": "up",
     "probability_up": null,
     "probability_calibrated": false,
     "agent_count": 5,
     "rounds": 10,
     "seed": 42,
     "reasoning_summary": "仅示范字段结构；正式输出填入真实模拟推理摘要"
   }
   ```
8. 建议 B 交付的实际文件为 `data/agent_signals.jsonl`，且 `experiment_id` 必须与输入一一对应。请保留 simulation_run_id / agent_count / rounds / seed 和原始事件日志。
9. Agent 的频率、投票比例、语言自信度都不等价于已经校准的现实事件概率。若提供 probability_up，须保持 probability_calibrated=false。

## 给 C 组 — Gateway 与结果展示
- 实验输入/上下文：读取 `context_bundle_20_real.jsonl`，按 `experiment_id` 关联。
- 结果展示（仅供网页、评估器，不传给预测 Agent）：`backtest_predictions.csv`、`backtest_metrics.json`、`reports/forecast_report.md`。
- `experiment_id` 为跨组键；按 `topic + cutoff_date` 做内部辅助校验。
- `target_start` / `target_end` 是目标结果窗口，不是预测时间戳；回测预测时间见 CSV 的 `prediction_time`。
- 请 C 与 B 一起确认并冻结 `contracts/schema.json`。A 组现有两个文件均为 `proposed`，不得误当最终合同。
- Gateway 应明确分离预测输入与真实标签（例如独立接口、权限或阶段），避免传递未来真值。
- `published_at` 与 `available_at` 缺失不得伪造；前端明确标示回顾式验证局限。

## A 组下一步执行命令
在 VS Code PowerShell：
```powershell
cd D:\ai\qoder-in
.\.venv\Scripts\Activate.ps1
python tests/test_no_leakage.py
# 等 B 组生成 data/agent_signals.jsonl 后：
python agent_signal_eval.py --signals data/agent_signals.jsonl
```
成功后应生成：
- `data/agent_signal_eval.json`：B 组信号与 A 组基线对照（仅描述性）。
- `reports/agent_signal_report.md`：可供 C 组显示的报告。

## 预先写明的研究边界
- 20 条上下文不足以支持“Agent 显著提高预测准确性”的结论；暂以接口联调和描述性统计为目标。
- 现有浏览量数据是事后拉取的历史快照，不能声称真实预测时点逐条可获得。
- 若 B 组仿真与“维基浏览量方向”指标之间缺乏合理映射，需要把仿真结果标成探索性信号，而不是直接当作标准预测概率。
