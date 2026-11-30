"""Read-only V0.2 dataset and artifact audit. Does not alter frozen model/protocol."""
import hashlib, json
from pathlib import Path
import pandas as pd

ROOT=Path(__file__).resolve().parent
DATA=ROOT/"data"
REPORT=ROOT/"reports"/"data_quality_v02.md"
OUT=DATA/"v02"/"data_quality.json"

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def main():
    raw_path=DATA/"raw_pageviews.csv"
    manifest=json.loads((DATA/"dataset_manifest.json").read_text(encoding="utf-8-sig"))
    raw_hash=sha(raw_path)
    if raw_hash!=manifest["raw_sha256"]:
        raise SystemExit("FAIL: raw data SHA256 differs from manifest")
    raw=pd.read_csv(raw_path,parse_dates=["date"])
    required={"date","topic","views","source","fetched_at_utc"}
    if not required.issubset(raw.columns):
        raise SystemExit(f"FAIL: missing raw columns: {required-set(raw.columns)}")
    if raw.duplicated(["topic","date"]).any():
        raise SystemExit("FAIL: duplicate topic/date observations")
    if raw["views"].isna().any() or (raw["views"]<0).any():
        raise SystemExit("FAIL: null or negative pageviews")
    topics=[]
    for topic,g in raw.groupby("topic"):
        dates=pd.date_range(g.date.min(),g.date.max(),freq="D")
        missing=sorted(set(dates.date)-set(g.date.dt.date))
        topics.append(dict(topic=topic,rows=len(g),start=g.date.min().date().isoformat(),
                           end=g.date.max().date().isoformat(),missing_days=len(missing),
                           zero_view_days=int((g.views==0).sum()),
                           mean_views=float(g.views.mean()),median_views=float(g.views.median())))
    samples=pd.read_csv(DATA/"samples.csv",parse_dates=["cutoff_date","target_end"])
    if not {"topic","cutoff_date","target_end","label_up"}.issubset(samples.columns):
        raise SystemExit("FAIL: samples missing target columns")
    if not set(samples.label_up.unique()).issubset({0,1}):
        raise SystemExit("FAIL: labels are not binary")
    label_by_topic=[]
    for topic,g in samples.groupby("topic"):
        label_by_topic.append(dict(topic=topic,n=len(g),up_count=int(g.label_up.sum()),
                                   up_rate=float(g.label_up.mean())))
    label_by_year=[]
    samples["year"]=samples.cutoff_date.dt.year
    for year,g in samples.groupby("year"):
        label_by_year.append(dict(year=int(year),n=len(g),up_count=int(g.label_up.sum()),
                                  up_rate=float(g.label_up.mean())))
    bundles=json.loads((DATA/"context_bundle_20_real.json").read_text(encoding="utf-8"))
    preds=[json.loads(x) for x in (DATA/"v02"/"context_predictions.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(bundles)!=20 or len(preds)!=20:
        raise SystemExit("FAIL: expected exactly 20 ContextBundles and 20 baseline predictions")
    for b in bundles:
        if len(b["history"])!=28:
            raise SystemExit("FAIL: ContextBundle history length is not 28")
        cutoff=pd.Timestamp(b["cutoff_date"])
        obs=[pd.Timestamp(x["timestamp"][:10]) for x in b["history"]]
        if obs[-1]!=cutoff or any(x>cutoff for x in obs):
            raise SystemExit("FAIL: ContextBundle contains post-cutoff observation")
        if any(x["available_at"] is not None or x["published_at"] is not None for x in b["history"]):
            raise SystemExit("FAIL: unexpected timestamp provenance")
    if {x["experiment_id"] for x in bundles}!={x["experiment_id"] for x in preds}:
        raise SystemExit("FAIL: prediction experiment IDs do not match ContextBundles")
    if any({"actual_label","future7_sum","label_up","actual_outcome"} & set(x) for x in preds):
        raise SystemExit("FAIL: baseline prediction output contains truth")
    result=dict(status="PASS",raw_sha256=raw_hash,raw_rows=len(raw),
        raw_topics=topics,sample_rows=len(samples),sample_label_up_rate=float(samples.label_up.mean()),
        labels_by_topic=label_by_topic,labels_by_year=label_by_year,
        context_bundle_count=len(bundles),context_observations=sum(len(x["history"]) for x in bundles),
        context_predictions=len(preds),
        limitations=["Wikimedia daily pageviews are a topic-attention proxy, not broad public opinion.",
                     "The historical snapshot was fetched retrospectively; published_at/available_at are unavailable.",
                     "This audit checks data integrity and temporal boundaries, not forecast validity."])
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    lines=["# FutureSim A · V0.2 数据质量审计","",
        f"- 状态：**{result['status']}**",
        f"- 原始记录：{len(raw):,}",
        f"- 原始 SHA256：{raw_hash}",
        f"- 训练样本：{len(samples):,}",
        f"- 标签上涨比例：{samples.label_up.mean():.2%}",
        f"- ContextBundle：{len(bundles)} 份 / {sum(len(x['history']) for x in bundles)} 条历史观测",
        f"- 对应基线预测：{len(preds)} 条",
        "","## 原始数据分主题"]
    lines += ["| 主题 | 记录数 | 日期范围 | 缺失日 | 零浏览日 | 均值 | 中位数 |",
              "|---|---:|---|---:|---:|---:|---:|"]
    for x in topics:
        lines.append(f"| {x['topic']} | {x['rows']} | {x['start']} 至 {x['end']} | {x['missing_days']} | {x['zero_view_days']} | {x['mean_views']:.1f} | {x['median_views']:.1f} |")
    lines += ["","## 标签分布（按主题）","",
              "| 主题 | 样本数 | 上涨数 | 上涨比例 |","|---|---:|---:|---:|"]
    for x in label_by_topic:
        lines.append(f"| {x['topic']} | {x['n']} | {x['up_count']} | {x['up_rate']:.2%} |")
    lines += ["","## 标签分布（按年份）","",
              "| 年份 | 样本数 | 上涨数 | 上涨比例 |","|---:|---:|---:|---:|"]
    for x in label_by_year:
        lines.append(f"| {x['year']} | {x['n']} | {x['up_count']} | {x['up_rate']:.2%} |")
    lines += ["","## 限制",""]+["- "+x for x in result["limitations"]]
    REPORT.write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k not in ("raw_topics","labels_by_topic","labels_by_year")},ensure_ascii=False,indent=2))
    print("Saved:",REPORT)
    print("Saved:",OUT)

if __name__=="__main__":
    main()
