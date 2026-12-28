"""D9 · FDA 设备清单按最终决定日计数。试验登记为独立的备用口径。"""
import html
import re
from collections import Counter
from datetime import datetime
from urllib.parse import urlencode

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

FDA = "https://www.fda.gov/medical-devices/software-medical-device-samd/artificial-intelligence-enabled-medical-devices"
TRIALS = "https://clinicaltrials.gov/api/v2/studies"


def fda(stamp):
    page = bm.pm.request(FDA, page=True)
    table = next((t for t in re.findall(r"<table\b[^>]*>(.*?)</table>", page, re.S|re.I)
                  if "Date of Final Decision" in t and "Submission Number" in t and "Panel" in t), "")
    dates, panels = [], Counter()
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S|re.I):
        cells = [" ".join(html.unescape(re.sub("<[^>]*>", "", c)).split())
                 for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S|re.I)]
        if not cells or "Date of Final Decision" in cells[0]:
            continue
        bm.check(len(cells) >= 5 and cells[1] and cells[4], "FDA 表格缺列")
        dates.append(datetime.strptime(cells[0], "%m/%d/%Y").date().isoformat())
        panels[cells[4]] += 1
    bm.check(dates and min(dates)[:4] < max(dates)[:4] and max(dates) <= stamp[:10]
             and "Radiology" in panels, "FDA 清单缺失、分页截断或格式异常")
    monthly = Counter(d[:7] for d in dates)
    months = bm.months(max(monthly),12)
    total = len(dates)
    non_rad = total-panels["Radiology"]
    share = round(100*non_rad/total,2)
    return dict(source="FDA", source_url=FDA, total_devices=total, latest_decision=max(dates),
                annual_counts=dict(sorted(Counter(d[:4] for d in dates).items())), panel_counts=dict(panels),
                non_radiology_count=non_rad, non_radiology_pct=share,
                ym=months[-1], months=months, trend_series=[monthly[m] for m in months],
                value=f"{total:,} 项", summary_note=f"FDA 清单 · 非放射科 {share:.2f}%")


def trials(stamp):
    months = bm.months(stamp[:7],12)
    params = {"query.term":'"artificial intelligence"',
              "filter.advanced":f"AREA[StudyFirstPostDate]RANGE[{months[0]}-01, {stamp[:10]}]",
              "fields":"NCTId,StudyFirstPostDate", "pageSize":1000, "countTotal":"true"}
    url = TRIALS+"?"+urlencode(params)
    records, total = {}, None
    for _ in range(10):
        data = bm.pm.request(TRIALS+"?"+urlencode(params))
        if total is None:
            total = data["totalCount"]
        bm.check(data.get("totalCount",total)==total and data["studies"], "试验登记检索为空或跨页总数变化")
        for r in data["studies"]:
            p = r["protocolSection"]
            code = p["identificationModule"]["nctId"]
            day = p["statusModule"]["studyFirstPostDateStruct"]["date"]
            bm.check(code not in records and day[:7] in months and day <= stamp[:10], "试验登记重复或日期越界")
            records[code] = day[:7]
        if not data.get("nextPageToken"):
            break
        params["pageToken"] = data["nextPageToken"]
    bm.check(len(records) == total and not data.get("nextPageToken"), "试验登记分页未取全")
    counts = Counter(records.values())
    return dict(source="ClinicalTrials.gov", source_url=url, trials_12m=total,
                ym=months[-1], months=months, trend_series=[counts[m] for m in months],
                value=f"{total:,} 项", summary_note="ClinicalTrials.gov · 12 个月首次公示试验（含本月）")


def fetch(old, stamp):
    last = old if old.get("source") == "FDA" else old.get("last_fda", {})
    try:
        data = fda(stamp)
        bm.check(data["latest_decision"] >= last.get("latest_decision",""), "FDA 清单版本回退")
        return data
    except Exception as exc:
        error = bm.pm.reason(exc)
    try:
        data = trials(stamp)
    except Exception as exc:
        raise ValueError(f"FDA {error[:100]} / ClinicalTrials.gov {bm.pm.reason(exc)[:100]}") from exc
    if last:
        data["last_fda"] = last
    return dict(data, source_error={"FDA":error}, status="partial", signal_level="unknown")


if __name__ == "__main__":
    bm.collect("D9", FDA, fetch)
