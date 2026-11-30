# FutureSim A 数据目录说明

## 原始快照

文件：raw_pageviews.csv
数据版本：futuresim-wikipedia-pageviews-v0.1
来源：Wikimedia Pageviews API
站点：en.wikipedia.org
粒度：daily
时间范围：2024-01-01 至 2025-12-31
主题：Artificial_intelligence、Bitcoin、ChatGPT、Nvidia、Tesla,_Inc.
记录数：3,655（5 个主题 × 731 天）
SHA256：ed87341cd1b5148bd9ec35c5d2738e877f7490340193300ab951a9cf947314e1

主要字段：
- date：观测日期，不是发布时间。
- topic：页面主题。
- views：当日页面浏览量。
- source：数据来源。
- fetched_at_utc：本次下载时间，不得作为历史 available_at。

dataset_manifest.json 保存数据版本、原始文件哈希、下载时间和发布时间限制说明。

## 现有团队任务口径

samples.csv 的标签定义为未来 7 日浏览量总和是否大于过去 7 日浏览量总和：

next7_views_sum > last7_views_sum

该数据用于当前团队 A/B/C 协作契约，禁止与 spec_v01 的标签混合。

## 原始 A 任务书补充实验

spec_v01/ 使用原始任务书定义：

value_at_t_plus_7_days > value_at_cutoff_day_t

目录包含：
- validation_predictions.csv：2024 年滚动验证逐条预测。
- exploratory_2025_predictions.csv：2025 年探索性回测逐条预测。
- selection.json：仅依据 2024 验证集选择的模型。
- metrics.json：指标、校准分箱、分主题结果和限制。
- forecast_report.md：实验报告。

## 数据时点边界

Wikimedia 历史日浏览量接口未提供每条记录在历史时点的 published_at / available_at。现有数据只能按观测日期做回顾式切片，不能声称严格证明了当时可获得性。

不要将 fetched_at_utc 复制到 available_at 或 published_at。若后续引入有历史发布时间的数据源，应创建新的数据版本与独立实验，不得覆盖此快照。
