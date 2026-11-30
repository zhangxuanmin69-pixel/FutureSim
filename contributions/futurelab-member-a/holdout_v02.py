"""Frozen 2026 retrospective out-of-period evaluation.
prepare -> download -> evaluate. No model selection on 2026.
Requires an identifying Wikimedia User-Agent configured by the operator.
"""
import argparse
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from urllib.parse import quote
import pandas as pd
import requests
from threadpoolctl import threadpool_limits
import forecast_v02 as f

OUT=f.OUT/"holdout_2026"
PROTOCOL=OUT/"protocol.json"
EXTRA=OUT/"raw_2026.csv"
META=OUT/"manifest.json"
START, END="20260101","20261104"
DATES=pd.date_range("2026-01-07","2026-10-28",freq="7D")

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def write_json(path,value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")

def prepare():
    OUT.mkdir(parents=True,exist_ok=True)
    if PROTOCOL.exists():
        print("Protocol already frozen:",PROTOCOL)
        return
    selection=read_json(f.OUT/"selection.json")
    protocol=dict(frozen_at_utc=datetime.now(timezone.utc).isoformat(),
        model_id=selection["model_id"],reference=f.BASE,primary_metric="Brier score",
        selected_by="2024 rolling validation only",selection_sha256=digest(f.OUT/"selection.json"),
        forecast_code_sha256=digest(f.ROOT/"forecast_v02.py"),
        holdout_code_sha256=digest(f.ROOT/"holdout_v02.py"),
        initial_snapshot_sha256=selection["dataset_sha256"],
        raw_date_range=[START,END],cutoff_dates=[d.date().isoformat() for d in DATES],
        topics=f.TOPICS,horizon_days=7,training_rule="target_end < cutoff_date",
        block_bootstrap_weeks=4,
        notes=["Do not modify model/feature parameters or select model on this holdout.",
               "2026 is out-of-period relative to 2024/2025 development, not a prospective live experiment.",
               "Retrospective publication availability remains unknown."])
    write_json(PROTOCOL,protocol)
    print("Frozen:",PROTOCOL,"model:",protocol["model_id"],"cutoffs:",len(DATES))

def protocol_checked():
    p=read_json(PROTOCOL)
    if p["selection_sha256"]!=digest(f.OUT/"selection.json") or p["forecast_code_sha256"]!=digest(f.ROOT/"forecast_v02.py") or p["holdout_code_sha256"]!=digest(f.ROOT/"holdout_v02.py"):
        raise ValueError("Frozen source/selection changed; do not run this holdout")
    if p["initial_snapshot_sha256"]!=digest(f.DATA/"raw_pageviews.csv"):
        raise ValueError("Original snapshot changed")
    return p

def download():
    p=protocol_checked()
    if EXTRA.exists() or META.exists():
        raise ValueError("Holdout snapshot already exists (or partial files); preserve and inspect, do not overwrite")
    ua=os.getenv("WIKIMEDIA_USER_AGENT","").strip()
    if not ua or "@" not in ua or "example.com" in ua:
        raise SystemExit("Set WIKIMEDIA_USER_AGENT with your valid contact email before download.")
    session=requests.Session()
    session.headers.update({"User-Agent":ua,"Accept":"application/json"})
    rows=[]
    expected={x.date().isoformat() for x in pd.date_range("2026-01-01","2026-11-04",freq="D")}
    fetched=datetime.now(timezone.utc).isoformat()
    for topic in p["topics"]:
        url=("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
             "en.wikipedia.org/all-access/user/"+quote(topic,safe="")+"/daily/"+START+"/"+END)
        for retry in range(3):
            res=session.get(url,timeout=40)
            if res.status_code in (429,500,502,503,504) and retry<2:
                time.sleep(3*(retry+1));continue
            res.raise_for_status();break
        items=res.json()["items"]
        part=[dict(date=pd.to_datetime(x["timestamp"][:8],format="%Y%m%d").date().isoformat(),
                   topic=topic,views=int(x["views"]),source="Wikimedia Pageviews API",
                   fetched_at_utc=fetched) for x in items]
        if len(part)!=len(expected) or {x["date"] for x in part}!=expected or any(x["views"]<0 for x in part):
            raise ValueError("Incomplete or invalid data for "+topic)
        rows.extend(part)
        print("Downloaded",topic,len(part),flush=True)
        time.sleep(1.5)
    df=pd.DataFrame(rows).sort_values(["topic","date"])
    df.to_csv(EXTRA,index=False,encoding="utf-8-sig")
    write_json(META,dict(source="Wikimedia Pageviews API",fetched_at_utc=fetched,
              raw_sha256=digest(EXTRA),row_count=len(df),topics=p["topics"],published_at=None,
              available_at=None,protocol_sha256=digest(PROTOCOL)))
    print("Frozen 2026 snapshot:",len(df),"rows",flush=True)

def full_samples():
    meta=read_json(META)
    if meta["raw_sha256"]!=digest(EXTRA) or meta["protocol_sha256"]!=digest(PROTOCOL):
        raise ValueError("Holdout snapshot hash mismatch")
    raw=pd.concat([pd.read_csv(f.DATA/"raw_pageviews.csv",parse_dates=["date"]),
                   pd.read_csv(EXTRA,parse_dates=["date"])],ignore_index=True)
    if raw.duplicated(["topic","date"]).any():
        raise ValueError("Duplicate observation")
    rows=[]
    for topic,group in raw.groupby("topic"):
        s=group.set_index("date").views.sort_index()
        s=s.reindex(pd.date_range(s.index.min(),s.index.max(),freq="D"))
        for i in range(27,len(s)-7):
            h,future=s.iloc[i-27:i+1],s.iloc[i+1:i+8]
            if h.isna().any() or future.isna().any():
                continue
            cutoff=pd.Timestamp(s.index[i])
            rows.append(dict(topic=topic,cutoff_date=cutoff,
                        target_end=cutoff+pd.Timedelta(days=7),
                        label_up=int(future.sum()>h.iloc[-7:].sum()),
                        **f.features(h.to_numpy(),topic,cutoff)))
    return pd.DataFrame(rows).sort_values(["cutoff_date","topic"]).reset_index(drop=True)

def evaluate():
    p=protocol_checked()
    if not EXTRA.exists() or not META.exists():
        raise SystemExit("Holdout data not yet downloaded. Run download first.")
    result_path=OUT/"metrics.json"
    if result_path.exists():
        raise SystemExit("Holdout results already exist; do not overwrite or use to tune this experiment.")
    df=full_samples()
    model=p["model_id"]
    ids=list(dict.fromkeys([f.BASE,model]))
    pred=f.rolling(df,pd.DatetimeIndex(p["cutoff_dates"]),ids)
    scores=f.scores(pred)
    result=dict(model_id=model,reference=f.BASE,cutoffs=len(DATES),
                scores=scores,paired_comparison=f.block_comparison(pred,model),
                protocol_sha256=digest(PROTOCOL),data_sha256=digest(EXTRA),
                interpretation="Out-of-period retrospective validation; not proof of live forecasting capability.")
    pred.to_csv(OUT/"predictions.csv",index=False,encoding="utf-8-sig")
    write_json(result_path,result)
    print(json.dumps(result,indent=2),flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["prepare","download","evaluate"])
    args=parser.parse_args()
    with threadpool_limits(limits=2):
        {"prepare":prepare,"download":download,"evaluate":evaluate}[args.action]()
