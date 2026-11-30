# FutureLab A：前瞻数据采集运行手册

## 目的

从本轮开始，独立记录 Wikimedia 每日页面浏览量在本项目中的首次观测时间和后续修订。该数据用于未来真正发生在预测时点之后的验证。

本链路与历史回测隔离：
- 不覆盖 data/raw_pageviews.csv。
- 不覆盖 data/dataset_manifest.json。
- 不覆盖 data/samples.csv、data/v02/selection.json 或冻结的 2026 回测协议。
- 所有新增数据写入 data/prospective/runs/。

## 数据源与请求约束

- 数据源：Wikimedia Analytics API，English Wikipedia per-article daily pageviews。
- 主题：与当前 A/B/C 固定主题一致。
- 请求频率：单线程、逐个主题请求，主题请求之间等待 1.5 秒。
- 每次默认回看 35 天，结束日期取 UTC 当前日期减 2 天。
- 48 小时窗口是本项目的保守采集策略，不是 Wikimedia 对数据完整性的保证。

Wikimedia 官方说明：
- 每个请求必须设置可识别的 HTTP User-Agent。
- User-Agent 联系信息可以是 Wikimedia 用户页、相关外部网站 URL 或邮箱。
- 应等待每个请求完成后再发下一个请求。
- 数据通常几小时内加载，但异常时可能需要 24 小时或更久。
- HTTP 404 可能代表零浏览量，也可能代表数据尚未加载；零浏览量日期可能不会出现在响应中。

因此，本采集器不会把缺失日期自动补 0。

## 首次配置

在 Windows PowerShell 中设置本次终端会话的 User-Agent。请把尖括号中的内容替换为真实、可联系的邮箱或项目联系页面；不要填写示例域名：

~~~powershell
$env:WIKIMEDIA_USER_AGENT = "FutureLab-Forecast/0.1 (<真实联系邮箱或项目联系页面>) python-requests/2.x"
~~~

项目只在内存中读取 User-Agent，并仅把它的 SHA256 写入 manifest，不会将完整联系信息写入数据目录。

现有 build_dataset.py / holdout_v02.py 的历史下载流程保持不变；本手册的前瞻采集器单独校验 URL 或邮箱联系信息。

## 手动运行

查看采集状态（不访问网络）：

~~~powershell
.\run_prospective_capture.ps1 status
~~~

执行一次采集：

~~~powershell
.\run_prospective_capture.ps1 capture
~~~

也可直接运行：

~~~powershell
.\.venv\Scripts\python.exe .\prospective_capture.py status
.\.venv\Scripts\python.exe .\prospective_capture.py capture
~~~

建议每天运行一次。当前尚未注册 Windows 计划任务；需要先由项目负责人配置真实联系信息，再决定是否启用自动运行。

## 输出结构

~~~text
data/prospective/
  runs/
    <run_id>/
      manifest.json
      observations.jsonl
      raw/
        artificial_intelligence.response.bin
        bitcoin.response.bin
        chatgpt.response.bin
        nvidia.response.bin
        tesla_inc.response.bin
~~~

每次运行使用新的 run_id，不覆盖旧运行。

### observations.jsonl 关键字段

- topic / date / views：主题、统计日期、浏览量。
- observed_at_utc：本次请求返回该值的时间。
- first_observed_at_utc：本项目第一次从 API 观察到该日期数值的时间。
- previous_views：上一次观测值。
- value_changed_since_previous_observation：本次值是否相对上次发生变化。
- response_sha256：对应原始响应体的 SHA256。
- availability_semantics：明确标注这是本项目首次观测时间，不是供应方发布时间。

### manifest.json

记录请求 URL、HTTP 状态、响应哈希、响应头中的 ETag/Last-Modified/Date（若提供）、返回条数、未返回日期和错误信息。

status=complete 只代表五个主题的 HTTP 请求均成功并通过解析，不代表每个日期都返回了数据。每个主题的 missing_dates 必须单独检查。

## 时间与标签边界

不能把 latest_observed_date + 1 天直接当成真实预测开始日期，因为 API 数据有延迟，届时该日期可能已经过去。

未来预测必须满足：

1. prediction_time_utc 是实际生成预测的时间。
2. target_start_date 必须晚于 prediction_time_utc 对应的 UTC 日期。
3. target_end_date 必须是 target_start_date 后第 6 天。
4. 特征只能使用 prediction_time_utc 之前已经由本采集器观测到的数据。
5. 训练标签必须在该预测时点之前已经完整揭晓。
6. 每条预测先写入不可覆盖的预测台账；未来标签成熟后再单独评分。

当前采集器只负责采集与溯源，尚未生成实时预测，也没有宣称前瞻模型已经通过验证。等连续采集后，再按实际延迟定义并冻结一个与预测时点一致的训练/验证协议。

## 测试

~~~powershell
.\.venv\Scripts\python.exe .\tests\test_prospective_capture.py
.\verify_a_group.ps1
~~~

测试使用 Mock HTTP 响应，不会访问 Wikimedia，也不需要真实 User-Agent。


---

## 本机配置与每日自动运行（2026-11-29 已完成）

### User-Agent 联系方式
项目运行环境已在 Windows 当前用户范围持久配置 WIKIMEDIA_USER_AGENT。联系邮箱保存在 Windows 用户环境变量中，不写入项目源码、文档、原始响应或采集记录。manifest 仅保留 User-Agent 的 SHA256。

run_prospective_capture.ps1 会在当前进程变量缺失时自动从 Windows 用户环境变量读取，无须每次手动设置。

### Windows 计划任务
- 任务名：FutureLabProspectiveCaptureDaily
- 频率：每天一次
- 时间：09:00（本机时区 China Standard Time，UTC+08:00）
- 运行身份：当前 Windows 用户
- 登录要求：当前用户需要处于登录状态；未登录时不会使用明文密码或后台服务账户运行。
- 补跑策略：启用 StartWhenAvailable，设备错过计划时间后，在任务条件满足时补跑。
- 并发策略：IgnoreNew，不允许同一任务重叠执行。
- 超时：20 分钟。
- 日志：data/prospective/logs/。

首次配置后已通过 Task Scheduler 手动启动一次，验证任务实际执行成功，LastTaskResult=0。下一次计划运行时间为 2026-11-30 09:00（UTC+08:00）。

安装脚本：register_prospective_capture_task.ps1。该脚本发现同名任务时会停止，不会擅自覆盖。

### 已完成的真实采集
| Run ID | 状态 | 记录数 | HTTP |
|---|---|---:|---|
| 20261129T060919_f4fea8d0 | complete | 175 | 5/5 为 200 |
| 20261129T061406_d7d368be | complete | 175 | 5/5 为 200 |

两次运行均覆盖 2026-10-24 至 2026-11-27。合计 350 条观测事件、175 个唯一主题-日期组合；每个主题 35 个日期，未发现缺失组合。第二次运行用于验证计划任务执行，未发现两次观测之间的值修订。

邮箱未出现在 data/prospective/ 的运行记录或日志中。原始响应文件仍保留，后续如需审计可按 manifest 中的 SHA256 核验。

### 重要限制
每天 09:00 自动采集不代表数据源一定在该时刻完成发布。first_observed_at_utc 仍然只是本采集器首次看到某个统计值的时间。未来预测目标必须晚于真实预测时间，不能把已经过去的统计日期冒充前瞻目标。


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
