# FutureSim A · V0.2 预测算法增强实验（2026-11-26）

## 范围
仅 A 组，保留 V0.1 原始数据、回测结果、接口契约。预测任务不变：未来 7 天浏览量总和是否严格大于截止日及以前 7 天总和。数据是历史回顾快照，逐条发布时间未知。

## 模型及选择
- historical_rate：历史上涨率。
- v01_logistic：原 6 个历史特征 + topic one-hot。
- relative_logistic：相对周强度、相对波动、归一化斜率、峰值及相对日强度；L2 LogisticRegression，C=0.1。
- hist_gradient_boosting：同一相对特征；60 轮、学习率 0.05、最多 7 个叶节点、最小叶样本 40、L2=2、禁止早停。
- 固定种子 42；严格训练 target_end < cutoff_date；25 个 2024 年每周三开发验证时点、125 条预测。使用验证 Brier 最小值选模，选出 hist_gradient_boosting。
- 2025 年 51 个时点、255 条预测/模型，已经在 V0.1 被检查过，仅探索性比较，不能作为独立确认集。

## 实际结果

| 模型 | 2024 验证 Accuracy | 2024 Brier | 2025 Accuracy | 2025 Brier |
|---|---:|---:|---:|---:|
| historical_rate | 46.40% | 0.262413 | 54.12% | 0.249504 |
| v01_logistic | 42.40% | 0.269361 | 55.29% | 0.250053 |
| relative_logistic | 52.00% | 0.244491 | 66.27% | 0.211344 |
| hist_gradient_boosting | 60.80% | 0.237362 | 62.75% | 0.228572 |

选定模型相对基线 2025 年 Brier 差 -0.020932；4 周移动块 bootstrap 描述性 95% 区间 [-0.039542, -0.002588]。不得据此声称独立验证通过。相对逻辑回归是 2025 年探索比较中的最佳模型，不能根据这一结果替换冻结模型并再次宣称独立测试成功。

## 交付
- forecast_v02.py：独立训练、预测及回测；predict_bundle 从 ContextBundle 的历史观测计算特征。
- tests/test_forecast_v02.py：6 项测试实际通过，包括 V0.1 标签与特征一致性、未来特征/标签篡改不影响预测、错误 ContextBundle 拒绝、验证集选择、输出完整性和预测输出无真实标签。
- data/v02/selection.json、validation_predictions.csv、exploratory_2025_predictions.csv、metrics.json：实际实验结果。
- data/v02/context_predictions.jsonl：对 20 份真实上下文的 A 组冻结模型预测，不包含真实答案；并非 B 组 AgentSignal。
- holdout_v02.py 和 data/v02/holdout_2026/protocol.json：冻结 2026 年独立时段回顾式验证设计（43 个周三 × 5 个主题；2026-01-07 至 2026-10-28）。锁定选模文件、脚本及原始快照 SHA256，不在 2026 年改参数或重新选模。

## 运行
在项目 PowerShell 中使用 .venv：
```powershell
python forecast_v02.py
python tests/test_forecast_v02.py
python holdout_v02.py prepare
# 2026 新数据下载前，在当前终端设置真实的 Wikimedia User-Agent
$env:WIKIMEDIA_USER_AGENT = "FutureSimForecastLab/0.2 (contact: your-real-email@example.com)"
python holdout_v02.py download
python holdout_v02.py evaluate
```
必须用真实联系方式替换示例邮箱。当前远程终端未配置该变量，2026 数据没有下载，独立时段评估尚未运行。先冻结协议，再下载数据，保持原始数据不覆盖。2026 仍为回顾式数据，不是实时前瞻验证。只有独立时段结果支持提升，才有理由进一步进行实时、冻结预测后验证的实验。

## 局限
- 现阶段预测的是英文维基百科文章关注度方向，不是通用世界未来。
- 2025 已经用于前期探索，不能独立证明提升。相对特征带来的贡献尚未做消融。
- 数据缺少实际 published_at / available_at，无法完全证明历史时点可用性。
- 本轮不依赖 B/C，不使用 Agent 输出，也没有测试多 Agent 增量。
- V0.2 主程序当前 pandas/NumPy 组合出现非阻断 timedelta deprecation warning，实际运行和 6 项测试均成功。
