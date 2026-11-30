# FutureSim A：原始任务书口径补充实验

## 1. 为什么单独建立实验

成员 A 原始设计任务书的预测标签为：

- 截止日：t
- 目标日：t+7
- 标签：value[t+7] > value[t]

当前团队 V0.1/V0.2 接口的标签为：

- 比较未来 7 日浏览量合计与过去 7 日浏览量合计
- 标签：next7_views_sum > last7_views_sum

两个标签定义不同，不能混用预测样本、准确率或 Brier Score。

## 2. 本次实现

新增 forecast_spec_v01.py，复用现有 forecast_v02.py 的历史特征计算，不改动现有团队预测链路。

模型候选：
- historical_rate：训练窗整体上涨频率概率基线
- relative_logistic：相对历史特征逻辑回归
- hist_gradient_boosting：梯度提升分类器

模型选择只使用 2024 年滚动验证集的 Brier Score。2025 年此前已被团队 V0.1 项目检查，因此只标记为探索性回测，不作为全新独立测试集。

## 3. 防泄漏规则

对每个预测截止日 cutoff：
- 特征仅由 cutoff 当日及之前的 28 天构造。
- 目标日为 cutoff + 7 天。
- 训练标签必须满足 target_time < cutoff。
- 预测明细保留训练集最后一个目标日期，便于审计。

## 4. 输出文件

运行后生成 data/spec_v01：
- validation_predictions.csv
- exploratory_2025_predictions.csv
- selection.json
- metrics.json
- forecast_report.md

## 5. 解释边界

- 此实验目标与团队现有 next7_views_sum > last7_views_sum 目标严格分开。
- Wikimedia 历史快照没有逐条 published_at / available_at，不能证明当时实时可用。
- Wikipedia pageviews 是主题关注度代理指标，不等同于社会事件发生概率。
- 2025 是已被先前工作检查过的探索性时期，不能声称为新独立确认性回测。
