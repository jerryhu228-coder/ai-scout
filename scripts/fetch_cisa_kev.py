"""D8 · CISA KEV 按目录收录日统计，非漏洞披露或攻击发生日期。"""
from collections import Counter
from datetime import date, datetime, timedelta

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"


def fetch(old, stamp):
    feed = bm.pm.request(URL)
    rows = feed["vulnerabilities"]
    bm.check(len(rows) == feed["count"] == len({r["cveID"] for r in rows}) and len(rows) >= 10,
             "KEV 目录不完整或有重复编号")
    today = datetime.fromisoformat(stamp).date()
    first = today-timedelta(days=29)
    dates = [date.fromisoformat(r["dateAdded"]) for r in rows]
    bm.check(max(dates) <= today and feed["dateReleased"] >= old.get("date_released",""), "KEV 日期或版本异常")
    totals = Counter(d.strftime("%Y-%m") for d in dates)
    ym = today.strftime("%Y-%m")
    months = bm.months(ym,12)
    count = sum(d >= first for d in dates)
    fields = ("cveID","dateAdded","vendorProject","product","vulnerabilityName","dueDate","knownRansomwareCampaignUse")
    recent = sorted(rows, key=lambda r:(r["dateAdded"],r["cveID"]), reverse=True)[:10]
    return dict(ym=ym, months=months, trend_series=[totals[m] for m in months],
                catalog_version=feed["catalogVersion"], date_released=feed["dateReleased"],
                catalog_count=len(rows), window_start=str(first), window_end=str(today),
                last_30d_count=count, latest=[{k:r.get(k) for k in fields} for r in recent],
                value=f"{count} 条", summary_note="近 30 天新增 · 本月尚未结束")


if __name__ == "__main__":
    bm.collect("D8", URL, fetch)
