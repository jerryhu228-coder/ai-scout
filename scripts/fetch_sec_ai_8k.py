"""D16 · 与 D17 各查一次 SEC EFTS，单次取 90 天，从同一组公告切出近 30 天。"""
import json
import os
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

if __package__:
    from . import batch_metrics as bm
    from .fetch_sec_capex_ocf import AGENT
else:
    import batch_metrics as bm
    from fetch_sec_capex_ocf import AGENT

URL = "https://efts.sec.gov/LATEST/search-index"
QUERY = '"AI agent" OR "artificial intelligence"'


def search(query, stamp, *, cyber=False):
    end = datetime.fromisoformat(stamp).astimezone(ZoneInfo("America/New_York")).date()
    start = end-timedelta(days=89)
    url = URL+"?"+urlencode(dict(q=query, forms="8-K", dateRange="custom",
                                 startdt=str(start), enddt=str(end), size=10000))
    try:
        raw = bm.pm.fetch_bytes(url, "application/json", user_agent=os.getenv("SEC_USER_AGENT") or AGENT, timeout=20)
        data = json.loads(raw)
    except Exception as exc:
        if bm.stop_source(exc) or isinstance(exc,json.JSONDecodeError):
            raise ValueError("SEC 停止同源请求 · "+bm.pm.reason(exc)) from None
        raise
    bm.check(not data.get("error") and "hits" in data, "SEC 停止同源请求 · 未取得搜索结果")
    hits = data["hits"]
    total = hits["total"]
    exact = not isinstance(total,dict) or total.get("relation")=="eq"
    total = total["value"] if isinstance(total,dict) else total
    rows = hits["hits"]
    bm.check(bm.count(total) and isinstance(rows,list) and (not total or rows), "EFTS 命中元数据不完整")
    records, unknown, checked = {}, set(), set()
    for hit in rows:
        doc = hit["_source"]
        filed = date.fromisoformat(doc["file_date"])
        if doc["form"] == "8-K/A":
            continue  # EFTS 按 root_forms 筛选，原公告与修订件不可重复计数。
        bm.check(start <= filed <= end and doc["form"] == "8-K","SEC 表单或披露日期越界")
        acc = doc.get("adsh") or hit["_id"].split(":")[0]
        bm.check(re.fullmatch(r"\d{10}-\d{2}-\d{6}",acc),"SEC 公告编号不合法")
        checked.add(acc)
        names = doc.get("display_names") or []
        name = next((n for n in names if re.search(r"\([A-Z][A-Z0-9., -]{0,48}\)\s*\(CIK \d+\)",n)),None)
        if cyber:
            if not doc.get("items"):
                unknown.add(acc)
                continue
            if not any(str(item).removeprefix("Item ").strip()=="1.05" for item in doc["items"]):
                continue
        elif not name:
            unknown.add(acc)
            continue
        cik = int(doc["ciks"][0])
        link = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-','')}/{acc}-index.html"
        records[acc] = dict(company=name or names[0], date=str(filed), accession=acc, url=link)
    issues = []
    if len(rows)<total or not exact or data.get("timed_out") or data.get("_shards",{}).get("failed"):
        issues.append(f"EFTS 返回 {len(rows)}/{total} 份命中文档，未确认全量")
    if unknown-records.keys():
        issues.append(f"{len(unknown-records.keys())} 份公告缺少可核对的"+("事项编号" if cyber else "股票代码"))
    bm.check(not (issues and not records), " / ".join(issues))
    daily = {}
    for r in records.values():
        daily[r["date"]] = daily.get(r["date"],0)+1
    last = str(end-timedelta(days=29))
    short = sum(n for day,n in daily.items() if day>=last)
    long = len(records)
    prefix = "≥" if issues else ""
    return dict(source_url=url, query=query, window_start=str(start), window_end=str(end),
                document_hits=total, documents_read=len(rows), unique_filings_read=len(checked),
                count_30d=short, count_90d=long, lower_bound=bool(issues), daily_counts=dict(sorted(daily.items())),
                latest=sorted(records.values(),key=lambda r:(r["date"],r["accession"]),reverse=True)[:10],
                status="partial" if issues else "ok",source_error=" / ".join(issues) or None,
                value=f"{prefix}{short} 份", summary_note=f"近 30 天 · 近 90 天 {prefix}{long} 份")


def fetch(old, stamp):
    return search(QUERY,stamp)


if __name__ == "__main__":
    bm.collect_daily("D16",URL,fetch)
