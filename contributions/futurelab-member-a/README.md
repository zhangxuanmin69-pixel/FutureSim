# FutureSim · 成员 A：真实预测数据集入门包

## 任务定义（本版本冻结口径）

- 观测对象：英文维基百科上 5 个科技文章的每日**用户浏览量**，它是关注度的代理指标，不是全网舆情。
- **预测截止日期 t**：只使用 t（含）之前的已记录浏览量。实验把 t 日作为最后一个已观察日；并不宣称当日数据在真实世界当时已经可实时获得。
- **预测目标**：未来第 t+1 到 t+7 天的浏览量总和，是否高于 t-6 到 t 这 7 天的总和。
- 标签：`label_up = int(future7_sum > last7_sum)`。
- 初始历史数据：2024-01-01 ～ 2025-12-31。
- 回测方式：固定每 7 日一次；训练集仅包含 `target_end < cutoff_date` 的已经揭晓结果；逻辑回归与历史上涨频率对比。
- 这是第一版方向分类实验，不是通用未来预测，更不证明 Agent 有预测能力。

**注意：** 早先三人设计文档中写的是“未来第 7 天单日值大于截止日单日值”。本入门包将目标改为更平稳的“未来 7 天总量大于过去 7 天总量”。A/B/C 三组须冻结**同一个**目标定义，不能混用。

## 运行（Windows VS Code PowerShell）

```powershell
mkdir FutureSim-A
cd FutureSim-A
# 把本入门包全部文件复制到此目录
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:WIKIMEDIA_USER_AGENT = 'FutureSimForecastLab/0.1 (contact: your-real-email@example.com)'
python build_dataset.py download
python build_dataset.py build
python build_dataset.py contexts
python backtest.py
```

请把 User-Agent 中的邮箱替换为自己的有效联系邮箱。Wikimedia 明确要求请求含有可识别的 User-Agent，请求失败时查看控制台 HTTP 状态码，不要用通用 requests 默认头。不要频繁重试。

## 产出文件

| 路径 | 作用 | 是否可以交成员 B |
|---|---|---|
| `data/raw_pageviews.csv` | 真实的每日浏览量 | 仅可发送**截止日及以前**的切片 |
| `data/dataset_manifest.json` | 数据集元信息与校验摘要 | 可以 |
| `data/samples.csv` | 历史特征 + **未来真值** | **禁止直接发送** |
| `data/agent_contexts.jsonl` | 历史 28 天上下文，不含未来标签 | **可以** |
| `data/backtest_predictions.csv` | 每个预测的两组概率和真实结果 | 用于评测或 C 组结果可视化，不可提前给预测 Agent |
| `data/backtest_metrics.json` | 准确率、Brier Score | 可发 C 组展示 |

## 协作协议

成员 B 读取 `agent_contexts.jsonl`，根据每个 `cutoff_date` 之前的信息运行 Agent 仿真。Agent 可以返回 `predicted_direction`、`reasoning_summary`、`simulation_id`；如果输出概率，必须声明该概率未校准，先单独评估，不能直接当成可靠概率。

成员 C 读取 `backtest_metrics.json` 和 `backtest_predictions.csv`，绘制预测曲线与准确性比较图。

## 特别注意的数据质量问题

1. 这个 API 的历史浏览量记录可能存在补录、回溯调整，且接口没有每条统计值的历史发布时点。我们可以保证在特征构造时**不读取截止日之后的日期**，但不能将这种回顾式查询称为完全可信的“当时实时可获取数据”回测。
2. 缺失日期不补 0，而是剔除受影响的历史样本。
3. 提前选定话题、回测时间点；不要因为某些回测表现差而删除它们。
4. 尽量保留原始快照、SHA256 和数据说明；发表预测结果时披露数据的限制。
5. MiroFish 的角色仿真缺乏与维基百科浏览量自然对应的定量机制；必须单独验证 Agent 输出是否有增量价值，不要默认仿真可提升预测。
6. 如果需要更贴近新闻舆情，第二轮再扩展 GDELT 的报道覆盖率日序列，并将文章时间戳严格限制在截止日前。

官方文档：https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/examples/page-metrics.html

官方访问规则：https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html

---

## A 组评估与 Agent 信号接入（2026-11-26 更新）

### 新增文件
- `metrics.py`：BSS、按 cutoff_date 聚类的配对 bootstrap、McNemar、分主题、校准。
- `report.py` → `reports/forecast_report.md`：自动生成评估报告。
- `tests/test_no_leakage.py`：6 项产物级泄漏检查。
- `agent_signal_eval.py` + `contracts/agent_signal.proposed.schema.json`：B 组信号接入与描述性评估。

### 命令
```powershell
python backtest.py
python report.py
python tests/test_no_leakage.py
python agent_signal_eval.py --signals data/agent_signals.jsonl
```

### 口径补充
- `prediction_time = cutoff_date + 1 天 00:00 UTC`；数据为回顾式快照，不是时点可用的证明。
- 额外稳健性基线：`per_topic_rate`、`momentum_7v7`；两者均未超过多数类基线（详见报告）。
- `backtest_metrics.json` 保留 `model_scores`，新增 `paired_comparison`、`secondary_comparisons`、`per_topic`、`calibration`。

### 给 B 组
- 每个冻结上下文输出一条 JSONL，字段见 `contracts/agent_signal.proposed.schema.json`；`probability_calibrated` 必须为 `false`。
- 20 条以内的结果只做描述性展示，不宣称准确率提升；仿真频率不得当作概率。


---

## A 组双口径预测实验与阶段验收（2026-11-29）

原始三人任务书的目标是 t+7 单日值是否高于 cutoff 当日值；现有团队契约是未来 7 日总量是否高于过去 7 日总量。两者不同，本项目保留团队 V0.2 口径，并新增独立的 forecast_spec_v01.py，结果保存在 data/spec_v01/，不混用标签。

新增：
- forecast_spec_v01.py：原始任务书目标的独立训练与滚动回测。
- tests/test_forecast_spec_v01.py：4 项标签与防泄漏测试。
- run_spec_v01.ps1：执行独立实验。
- verify_a_group.ps1：统一运行两套模型测试、产物级泄漏测试及冻结协议完整性检查。
- data/README.md、docs/A_GROUP_SPEC_ALIGNMENT.md、docs/A_GROUP_COMPLETION_REPORT_20261129.md。

2026-11-29 本机验收：V0.2 测试 6/6、产物泄漏测试 6/6、原始目标测试 4/4，共 16 项通过。原始目标实验的选定模型为 relative_logistic（2024 验证集 Brier 最低）。2025 结果只作为探索性回测，不称为新的独立确认集。

运行全部 A 组检查：.\verify_a_group.ps1

运行原始任务书目标实验（首次运行会生成 data/spec_v01；若目录已有结果，程序拒绝覆盖）：.\run_spec_v01.ps1

2026 冻结回测协议已通过哈希校验，但数据尚未下载。Wikimedia User-Agent 需要真实、可联系的项目联系信息；不可伪造邮箱或冒用无关网站。历史快照没有逐条 published_at / available_at，因此不能宣称严格的实时前瞻验证。


---

## 前瞻采集链路（2026-11-29）

新增 prospective_capture.py，用于独立、追加式记录 Wikimedia 数据的首次观测时间、历史修订和原始响应哈希。

- 数据写入 data/prospective/runs/，不覆盖原始历史快照、模型选择或冻结协议。
- 每次默认采集最近 35 天，截止 UTC 当前日期前 2 天。
- User-Agent 支持真实联系邮箱或相关项目联系 URL；完整 User-Agent 不写入磁盘，只记录 SHA256。
- 不把缺失日期补 0；404 标记为“零浏览量或数据未加载”的歧义状态。
- first_observed_at_utc 仅代表本采集器首次观察到，不是供应方发布时间。
- 当前尚未注册 Windows 计划任务，也没有生成前瞻预测；必须先按实际预测时间和数据延迟定义未来目标。

运行：
- 状态：.\run_prospective_capture.ps1 status
- 采集：配置 WIKIMEDIA_USER_AGENT 后执行 .\run_prospective_capture.ps1 capture
- 全量验收：.\verify_a_group.ps1

详细说明见 docs/PROSPECTIVE_CAPTURE_GUIDE.md。


---

## 前瞻采集本机配置状态更新（2026-11-29）

已使用当前用户提供的联系邮箱配置 Windows 用户级 WIKIMEDIA_USER_AGENT。邮箱不写入项目文件，采集 manifest 只保留 User-Agent SHA256。

已完成两次真实 Wikimedia 采集：
- 20261129T060919_f4fea8d0：complete，175 条。
- 20261129T061406_d7d368be：complete，175 条（用于计划任务冒烟测试）。

两次运行均为 5/5 HTTP 200，覆盖 2026-10-24 至 2026-11-27；累计 350 条观测事件，175 个唯一主题-日期组合，缺失组合 0。

Windows 计划任务 FutureLabProspectiveCaptureDaily 已注册并成功手动触发验证。每天 09:00（China Standard Time，UTC+08:00）执行；当前用户需登录，启用 StartWhenAvailable；日志位于 data/prospective/logs/。下一次计划运行：2026-11-30 09:00。

运行命令：
- 状态：.\run_prospective_capture.ps1 status
- 手动采集：.\run_prospective_capture.ps1 capture

详细说明见 docs/PROSPECTIVE_CAPTURE_GUIDE.md。


---

## 实时预测阶段（2026-11-29）
已新增 lag-aware live forecast、不可覆盖预测台账、ContextBundle 与 AgentSignal Schema，以及延迟评分器。

正式实验：futurelab-live-20261129T094329Z-29478c4c
- 预测时点：2026-11-29T09:43:29Z
- 目标区间：2026-11-30 至 2026-12-06
- 训练样本：3,475
- 2024 验证选择 constant_0_5（Brier=0.25）；五个主题均弃权，不输出未经验证的方向结论。
- 预测记录：data/prospective/live_v3/predictions/ledger.jsonl
- ContextBundle：data/prospective/live_v3/context_bundles/
- 前瞻评分：data/prospective/live_v3/scores/，等待目标成熟及稳定性条件。

B/C 对接说明：docs/A_TO_BC_HANDOFF_LIVE_20261129.md
