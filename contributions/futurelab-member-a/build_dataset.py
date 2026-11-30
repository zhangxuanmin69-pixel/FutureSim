"""FutureSim A - 下载真实 Wikimedia 日浏览量并制作 7 天趋势预测样本.

运行:
  python build_dataset.py download
  python build_dataset.py build
  python build_dataset.py contexts

不生成虚构真实数据。需网络和自定义 User-Agent。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RAW = DATA / "raw_pageviews.csv"
SAMPLES = DATA / "samples.csv"
PROJECT = "en.wikipedia.org"
TOPICS = ["ChatGPT", "Artificial_intelligence", "Bitcoin", "Nvidia", "Tesla,_Inc."]
START, END = "20240101", "20251231"
URL_BASE = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
NUM_FEATURES = ["last7_sum", "prev7_sum", "last28_mean", "last7_std", "momentum_7d", "weekday"]


def download() -> None:
    ua = os.getenv("WIKIMEDIA_USER_AGENT", "").strip()
    if not ua or "@" not in ua:
        raise SystemExit("请先设置 WIKIMEDIA_USER_AGENT，例如 FutureSimForecastLab/0.1 (you@example.com)")
    DATA.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers.update({"User-Agent": ua, "Accept": "application/json"})
    downloaded_at = datetime.now(timezone.utc).isoformat()
    rows, errors = [], []
    for title in TOPICS:
        url = (f"{URL_BASE}/{PROJECT}/all-access/user/"
               f"{quote(title, safe='')}/daily/{START}/{END}")
        response = None
        for retry in range(4):
            try:
                response = session.get(url, timeout=40)
                if response.status_code in (429, 500, 502, 503, 504):
                    time.sleep(min(2 ** retry + 1, 15))
                    continue
                response.raise_for_status()
                break
            except requests.RequestException as exc:
                if retry == 3:
                    errors.append(f"{title}: {exc}")
                time.sleep(min(2 ** retry + 1, 15))
        if response is None or not response.ok:
            errors.append(f"{title}: HTTP {getattr(response, 'status_code', 'no response')}")
            continue
        try:
            items = response.json()["items"]
            for item in items:
                rows.append({
                    "date": pd.to_datetime(item["timestamp"][:8], format="%Y%m%d").date().isoformat(),
                    "topic": title,
                    "views": int(item["views"]),
                    "source": "Wikimedia Pageviews API",
                    "fetched_at_utc": downloaded_at,
                })
            print(f"[OK] {title}: {len(items)} 条")
        except (KeyError, ValueError, TypeError) as exc:
            errors.append(f"{title}: 不符合预期的响应格式：{exc}")
        time.sleep(1.5)

    if errors:
        print("[WARN] 数据采集出现问题：\n" + "\n".join(errors))
    if not rows:
        raise SystemExit("没有获取到任何真实数据，未生成数据集")
    df = pd.DataFrame(rows).sort_values(["topic", "date"])
    df = df.drop_duplicates(["topic", "date"], keep="last")
    df.to_csv(RAW, index=False, encoding="utf-8-sig")
    digest = hashlib.sha256(RAW.read_bytes()).hexdigest()
    manifest = {
        "dataset": "futuresim-wikipedia-pageviews-v0.1",
        "source": "https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/examples/page-metrics.html",
        "project": PROJECT,
        "access": "all-access", "agent": "user", "granularity": "daily",
        "topics_requested": TOPICS, "topics_downloaded": sorted(df.topic.unique().tolist()),
        "start_date": START, "end_date": END,
        "fetched_at_utc": downloaded_at, "row_count": int(len(df)),
        "raw_sha256": digest,
        "publication_availability_note": "API 的历史浏览量记录并不提供当日数据确切发布时间；历史时点可获得性未得到严格验证。",
        "api_errors": errors,
    }
    (DATA / "dataset_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] {RAW} ({len(df)} 条); sha256={digest[:16]}...")


def make_samples() -> None:
    if not RAW.exists():
        raise SystemExit("请先执行 python build_dataset.py download")
    df = pd.read_csv(RAW, parse_dates=["date"])
    required = {"date", "topic", "views"}
    if not required.issubset(df.columns):
        raise SystemExit(f"原始数据字段不完整：{required - set(df.columns)}")
    DATA.mkdir(exist_ok=True)
    rows = []
    for topic, group in df.groupby("topic"):
        group = group.sort_values("date").drop_duplicates("date")
        if (group.views < 0).any():
            raise SystemExit(f"{topic} 存在负浏览量")
        s = group.set_index("date")["views"].astype(float)
        # 缺失日期保留 NA，不能假设该日真实浏览量为 0。
        calendar = pd.date_range(s.index.min(), s.index.max(), freq="D")
        s = s.reindex(calendar)
        for idx in range(27, len(s) - 7):
            history = s.iloc[idx - 27: idx + 1]  # 截止日及之前28日
            future = s.iloc[idx + 1: idx + 8]   # 截止日之后7日
            if history.isna().any() or future.isna().any():
                continue
            last7 = history.iloc[-7:]
            prev7 = history.iloc[-14:-7]
            last7_sum = float(last7.sum())
            prev7_sum = float(prev7.sum())
            future7_sum = float(future.sum())
            cutoff = calendar[idx]
            rows.append({
                "topic": topic,
                "cutoff_date": cutoff.date().isoformat(),
                "target_start": calendar[idx + 1].date().isoformat(),
                "target_end": calendar[idx + 7].date().isoformat(),
                "last7_sum": round(last7_sum, 2),
                "prev7_sum": round(prev7_sum, 2),
                "last28_mean": round(float(history.mean()), 4),
                "last7_std": round(float(last7.std(ddof=0)), 4),
                "momentum_7d": round((last7_sum - prev7_sum) / max(prev7_sum, 1.0), 6),
                "weekday": int(cutoff.weekday()),
                "future7_sum": round(future7_sum, 2),  # 仅评测/训练标签使用！不要发给 B 组。
                "label_up": int(future7_sum > last7_sum),
            })
    if not rows:
        raise SystemExit("连续数据不足，未生成样本")
    out = pd.DataFrame(rows).sort_values(["cutoff_date", "topic"])
    out.to_csv(SAMPLES, index=False, encoding="utf-8-sig")
    print(f"[DONE] {SAMPLES} ({len(out)} 条完整预测样本)")
    print("标签：未来7天浏览量总和 > 截止日及之前7天总和 -> 1，否则 -> 0")
    print("注意：future7_sum、label_up 是未来真值，禁止传入推理上下文或特征列表！")


def export_contexts() -> None:
    if not RAW.exists():
        raise SystemExit("请先下载真实数据")
    df = pd.read_csv(RAW, parse_dates=["date"])
    # 小规模仿真使用预先确定的历史时间点，不能根据测试结果挑选。
    cutoffs = ["2025-10-01", "2025-11-01", "2025-12-01"]
    outpath = DATA / "agent_contexts.jsonl"
    n = 0
    with outpath.open("w", encoding="utf-8") as f:
        for topic, group in df.groupby("topic"):
            s = group.set_index("date").sort_index()["views"]
            for cutoff in cutoffs:
                day = pd.Timestamp(cutoff)
                dates = pd.date_range(end=day, periods=28, freq="D")
                hist = s.reindex(dates)
                if hist.isna().any():
                    continue
                record = {
                    "experiment_id": f"wiki-{topic.lower().replace(',', '').replace('_', '-')}-{cutoff}",
                    "topic": topic,
                    "cutoff_date": cutoff,
                    "horizon_days": 7,
                    "target_definition": "next7_views_sum > last7_views_sum",
                    "history": [{"date": d.date().isoformat(), "views": int(v)} for d, v in hist.items()],
                    "data_source": "Wikimedia Pageviews API",
                    "note": "仅历史浏览量；不含未来标签、未来新闻或事后结果",
                }
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                n += 1
    print(f"[DONE] {outpath}: {n} 个 Agent 历史上下文（不含未来真值）")


def main() -> None:
    p = argparse.ArgumentParser(description="FutureSim 真实数据集 V0.1")
    p.add_argument("action", choices=["download", "build", "contexts", "all"])
    action = p.parse_args().action
    if action in ("download", "all"):
        download()
    if action in ("build", "all"):
        make_samples()
    if action in ("contexts", "all"):
        export_contexts()


if __name__ == "__main__":
    main()
