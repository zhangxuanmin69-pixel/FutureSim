# FutureSim — 成员 A 交付包

打包日期：2026-11-30  
来源目录：D:\ai\qoder-in  
职责范围：真实数据预测基线、历史回测、数据质量与防泄漏、ContextBundle / AgentSignal 契约、前瞻采集、实时预测与延迟评分。

## 目录内容

- *.py：成员 A 的预测、特征、回测、指标、数据导出、前瞻采集、实时预测和评分实现。
- *.ps1：数据实验、采集、定时任务、实时预测、评分与统一验收入口。
- contracts/：ContextBundle、PredictionBatch、AgentSignal JSON Schema。
- tests/：模型、标签、防泄漏、采集、实时预测、评分及契约测试。
- data/：原始数据快照、数据字典、训练/验证/探索性预测、ContextBundle、前瞻采集原始响应与 live_v3 预测台账。
- reports/、docs/：实验报告、阶段验收、原始设计文档、数据采集指南及 A→B/C 交接说明。

本包保留原始任务书 t+7 单日值目标、团队 V0.2 七日总量目标和 Live V3 延迟目标的独立数据目录；这些标签与指标不能混用。

## 当前状态（截至 2026-11-30）

1. 原始数据快照为 2024-01-01 至 2025-12-31，5 个主题、3,655 条观测；打包前 SHA256 与 manifest 一致。
2. 原始任务书 t+7 单日值实验已实现：2024 滚动验证集 125 个预测样本/模型，2025 为探索性回测；按 2024 Brier 选择 relative_logistic。
3. 团队 V0.2 口径与原始任务书口径分开保存，另有冻结的 2026 回测协议（43 个 cutoff）。
4. 统一验收中七个测试套件共 50 项 Python 单元测试通过；V0.2 冻结协议完整性检查通过。
5. Live V3 已有一条不可覆盖预测记录，哈希链有效；模型为 constant_0_5，五个主题均弃权，不宣称存在已验证的方向性优势。
6. 2026-11-30 前瞻采集运行 20261130T010005_9ebaaaf1 成功：5/5 主题 HTTP 200，共 175 条观测事件，覆盖 2026-10-25 至 2026-11-28。该次自动评分为 pending，因为目标尚未成熟且稳定性条件未满足。
7. 当前包不包含 B 组真实 AgentSignal，因此尚不能完成“传统基线 vs 基线 + MiroFish 信号”的增量对照实验。

## 复现与运行

在 Windows PowerShell 中进入本目录：

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
.\verify_a_group.ps1
~~~

常用入口：

~~~powershell
# 原始任务书 t+7 单日值实验测试与运行
python .\tests\test_forecast_spec_v01.py
.\run_spec_v01.ps1

# Live V3 状态、预测台账与延迟评分
.\run_live_forecast.ps1 status
.\run_live_forecast.ps1 verify-ledger
.\run_live_scoring.ps1 status
.\run_live_scoring.ps1 verify
~~~

注意：data/spec_v01/ 已包含本次实验结果，run_spec_v01.ps1 会在输出目录非空时拒绝覆盖。若要重新运行，请先复制备份到其他目录，并在独立工作副本中执行；不要直接删除本包中的现有结果。

前瞻采集需要自行配置真实、可联系的 Wikimedia User-Agent 联系方式（邮箱或项目 URL）。该环境变量及其明文值不包含在交付包中。详见 docs/PROSPECTIVE_CAPTURE_GUIDE.md。

## 尚未完成 / 研究边界

- 原始 t+7 目标仍需独立 2026 测试集；2025 已用于先前探索，不是新的独立确认集。
- 团队 V0.2 的冻结 2026 回测协议已锁定，但其 2026 数据下载和评估尚未完成。
- 需要 B 组交付符合 contracts/live_agent_signal.schema.json 的真实 AgentSignal，再进行相同目标窗口的增量比较。
- Wikimedia 历史数据没有逐条历史 published_at / available_at，因此历史回测不能宣称完全证明了当时的实时可用性。
- Wikipedia pageviews 是主题关注度代理指标，不等于现实事件发生概率。

## 安全与打包说明

- 不包含 .venv/、Python 缓存、Git 元数据、旧 ZIP 包、日志目录、.env 或凭据文件。
- 保留原始数据、实验输出、采集原始响应及哈希信息，便于审计与复现。
- PACKAGE_MANIFEST.csv 列出包内文件大小与 SHA256（清单文件自身不在清单内）。

## Public repository scope

See GITHUB_README.md for publication omissions and evaluation boundaries. The manifest below was regenerated for this public subset. The full local delivery archive is unchanged.
