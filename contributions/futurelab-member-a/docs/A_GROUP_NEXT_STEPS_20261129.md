# FutureLab A 组后续执行清单（2026-11-29 更新）

## 已完成
- [x] 原始数据快照完整性检查。
- [x] 团队口径 V0.2 自动化测试 6/6。
- [x] 团队口径数据泄漏测试 6/6。
- [x] 原始任务书 t+7 单日值标签独立实现。
- [x] 原始任务书口径单元测试 4/4。
- [x] 2024 验证集模型选择。
- [x] 2025 探索性滚动回测。
- [x] Accuracy、Brier、Log Loss、校准分箱、分主题指标。
- [x] 原始任务书与团队接口标签差异文档。
- [x] 冻结的 2026 回测协议完整性检查。
- [x] 前瞻采集器及原始响应留存。
- [x] 首次观测时间与历史修订追踪。
- [x] 缺失值/404 歧义保护。
- [x] 前瞻采集器自动化测试 8/8。
- [x] User-Agent 当前用户环境变量持久配置。
- [x] 第一次真实 Wikimedia 采集（5/5 HTTP 200，175 条）。
- [x] 第二次采集（计划任务冒烟测试，5/5 HTTP 200，175 条）。
- [x] Windows 每日 09:00（UTC+08:00）计划任务注册。
- [x] 计划任务执行验证（LastTaskResult=0）。
- [x] 日志输出、邮箱不落项目文件检查。
- [x] 统一验收脚本原有 24 项测试全部通过。

## 当前真实数据状态
- Run 1：20261129T060919_f4fea8d0，complete，175 条。
- Run 2：20261129T061406_d7d368be，complete，175 条。
- 唯一主题-日期组合：175（5 个主题 × 35 天）。
- 每个主题覆盖 35 个日期，当前缺失组合 0。
- 两次采集之间未观察到值修订；这不代表数据源永远不会修订。
- 下一次计划运行：2026-11-30 09:00（UTC+08:00）。
- 任务需要当前 Windows 用户登录；启用 StartWhenAvailable。
- 运行日志：data/prospective/logs/。

## 后续研究工作
- [ ] 持续观察每日 API 数据延迟、缺失与历史修订。
- [ ] 根据真实预测时间与数据可用性，冻结 live target 定义。
- [ ] 建立不可覆盖的预测台账（prediction_time、target_start/end、model_version、feature_snapshot_hash）。
- [ ] 训练数据仅允许使用预测时点前已经可观测、且标签已经成熟的样本。
- [ ] 未来目标期结束且数据稳定后，执行前瞻评分。
- [ ] 与 B/C 对齐 ContextBundle 的可用时间、experiment_id、dataset_version 和预测截止时间。

## 不得执行
- 不得把 fetched_at_utc 或 first_observed_at_utc 伪造成供应方 published_at。
- 不得把 API 缺失日期自动填 0。
- 不得把 2025 探索性回测称为新独立测试集。
- 不得混合两个 target_definition。
- 不得使用已经过去的 target_start_date 冒充未来预测。
- 不得修改冻结的 V0.2 模型或 2026 holdout 协议来迁就结果。


## 实时预测与评分闭环（2026-11-29）
- [x] 定义固定 2 天观测延迟的 live target，确保目标区间严格晚于 prediction_time。
- [x] 用 2024 滚动验证选择 lag-aware target 的模型/基线。
- [x] 纳入 constant 0.5 无技巧基准，避免复杂模型没有优势时强行选模。
- [x] 2025 仅保留为探索性结果，不用于新模型选择。
- [x] 生成 5 个主题的实时 ContextBundle，每个 28 天连续历史。
- [x] 生成第一批真实预测并写入哈希链台账。
- [x] 建立 ContextBundle、PredictionBatch、AgentSignal 三份 live schema。
- [x] 编写延迟评分器与 7 天稳定性门槛。
- [x] 每日采集任务成功后自动尝试成熟预测评分。
- [x] 新增 12 项 live forecasting 单元测试。
- [x] 新增 8 项延迟评分单元测试。

## 当前预测实验
- experiment_id：futurelab-live-20261129T094329Z-29478c4c
- prediction_time_utc：2026-11-29T09:43:29+00:00
- 目标区间：2026-11-30 至 2026-12-06
- 模型：constant_0_5（2024 验证 Brier 最低）
- 正式方向判断：5 个主题均 abstain；无已验证方向性优势。
- 预测台账：1 条，哈希链有效。
- 前瞻评分：pending；目标尚未发生。

## 后续
- [ ] 等待每日采集持续运行。
- [ ] 让 B 使用本轮 ContextBundle 执行 MiroFish 仿真。
- [ ] 让 C 按 live AgentSignal schema 校验并保存仿真输出。
- [ ] 目标窗口结束并满足稳定性门槛后自动评分。
- [ ] 比较 Agent 与传统基线的 Brier、Log Loss、方向准确率和覆盖率。
- [ ] 至少积累多个独立预测批次后，再考虑重新训练或模型选择。
