# FutureSim A · V0.2 数据质量审计

- 状态：**PASS**
- 原始记录：3,655
- 原始 SHA256：ed87341cd1b5148bd9ec35c5d2738e877f7490340193300ab951a9cf947314e1
- 训练样本：3,485
- 标签上涨比例：46.08%
- ContextBundle：20 份 / 560 条历史观测
- 对应基线预测：20 条

## 原始数据分主题
| 主题 | 记录数 | 日期范围 | 缺失日 | 零浏览日 | 均值 | 中位数 |
|---|---:|---|---:|---:|---:|---:|
| Artificial_intelligence | 731 | 2024-01-01 至 2025-12-31 | 0 | 0 | 11826.4 | 10956.0 |
| Bitcoin | 731 | 2024-01-01 至 2025-12-31 | 0 | 0 | 6391.2 | 5355.0 |
| ChatGPT | 731 | 2024-01-01 至 2025-12-31 | 0 | 0 | 84293.7 | 72646.0 |
| Nvidia | 731 | 2024-01-01 至 2025-12-31 | 0 | 0 | 8882.5 | 6961.0 |
| Tesla,_Inc. | 731 | 2024-01-01 至 2025-12-31 | 0 | 0 | 7167.8 | 6384.0 |

## 标签分布（按主题）

| 主题 | 样本数 | 上涨数 | 上涨比例 |
|---|---:|---:|---:|
| Artificial_intelligence | 697 | 322 | 46.20% |
| Bitcoin | 697 | 292 | 41.89% |
| ChatGPT | 697 | 356 | 51.08% |
| Nvidia | 697 | 304 | 43.62% |
| Tesla,_Inc. | 697 | 332 | 47.63% |

## 标签分布（按年份）

| 年份 | 样本数 | 上涨数 | 上涨比例 |
|---:|---:|---:|---:|
| 2024 | 1695 | 786 | 46.37% |
| 2025 | 1790 | 820 | 45.81% |

## 限制

- Wikimedia daily pageviews are a topic-attention proxy, not broad public opinion.
- The historical snapshot was fetched retrospectively; published_at/available_at are unavailable.
- This audit checks data integrity and temporal boundaries, not forecast validity.
