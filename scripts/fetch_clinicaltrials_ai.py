"""D14 · ClinicalTrials.gov 首次公示，按 NCT 编号去重，最多两页。"""
from datetime import date
from urllib.parse import urlencode

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://clinicaltrials.gov/api/v2/studies"
QUERY = '"artificial intelligence" OR "machine learning" OR "large language model"'


def fetch(old, stamp):
    months = bm.months(stamp[:7],12)
    start,end = months[0]+"-01",stamp[:10]
    params = {"query.term":QUERY,"filter.advanced":f"AREA[StudyFirstPostDate]RANGE[{start}, {end}]",
              "sort":"StudyFirstPostDate:desc","fields":"NCTId,StudyFirstPostDate",
              "format":"json","pageSize":1000,"countTotal":"true"}
    url = URL+"?"+urlencode(params)
    dates, total = {}, None
    for _ in range(2):
        data = bm.pm.request(URL+"?"+urlencode(params))
        if total is None:
            total = data["totalCount"]
        bm.check(bm.count(total) and data.get("totalCount",total)==total and data["studies"],
                 "ClinicalTrials 检索为空或总数变化")
        for row in data["studies"]:
            p = row["protocolSection"]
            code = p["identificationModule"]["nctId"]
            d = date.fromisoformat(p["statusModule"]["studyFirstPostDateStruct"]["date"]).isoformat()
            bm.check(code.startswith("NCT") and code not in dates and start<=d<=end,"试验重复或日期越界")
            dates[code] = d
        if not data.get("nextPageToken"):
            break
        params["pageToken"] = data["nextPageToken"]
    bm.check(len(dates)<=total and list(dates.values())==sorted(dates.values(),reverse=True),
             "ClinicalTrials 计数或排序异常")
    oldest = min(dates.values())[:7]
    incomplete = len(dates)<total
    bm.check(not incomplete or data.get("nextPageToken"),"ClinicalTrials 分页缺失")
    series = [None if incomplete and m<=oldest else sum(d[:7]==m for d in dates.values()) for m in months]
    if series.count(None)==1:
        series[0] = total-sum(series[1:])
    missing = series.count(None)
    return dict(source_url=url,query=QUERY,window_start=start,window_end=end,ym=months[-1],months=months,
                trend_series=series,trials_12m=total,records_read=len(dates),status="partial" if missing else "ok",
                source_error=f"两页上限，最早 {missing} 个月不完整，逐月留空" if missing else None,
                value=f"{total:,} 项",summary_note="12 个月首次公示 AI 试验 · 含当月")


if __name__ == "__main__":
    bm.collect("D14",URL,fetch)
