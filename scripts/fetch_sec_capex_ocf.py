"""M7 · SEC Company Facts，按财年起点拆分 10-Q / 10-K 累计现金流，美元。"""
from datetime import date, timedelta
import json

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

ROOT = "https://data.sec.gov/api/xbrl/companyfacts/"
AGENT = "AIScoutResearch/1.0 (research@aiscout.local)"
CAPEX = "PaymentsToAcquirePropertyPlantAndEquipment"
PRODUCTIVE = "PaymentsToAcquireProductiveAssets"
OCF = "NetCashProvidedByUsedInOperatingActivities"


def fiscal_flows(rows):
    # 按期间选择最新披露的比较值。只取累计期，绝不把两份 YTD 直接相加。
    cumulative = {}
    for r in rows:
        if r.get("form") not in ("10-Q","10-Q/A","10-K","10-K/A") or not r.get("start"):
            continue
        start, end = map(date.fromisoformat,(r["start"], r["end"]))
        days = (end-start).days+1
        n = round(days/91.25)
        if not 1 <= n <= 4 or abs(days-n*91.25)>12 or (n==4) != r["form"].startswith("10-K"):
            continue
        key = (start,n)
        if key not in cumulative or (r["filed"],r["accn"]) > (cumulative[key]["filed"],cumulative[key]["accn"]):
            cumulative[key] = r
    quarters = {}
    for (start,n),r in cumulative.items():
        prev = cumulative.get((start,n-1))
        if n>1 and not prev:
            continue
        begin = date.fromisoformat(prev["end"])+timedelta(days=1) if prev else start
        end = date.fromisoformat(r["end"])
        if 78 <= (end-begin).days+1 <= 105:
            quarters[(begin,end)] = (r["val"]-(prev["val"] if prev else 0),r["accn"],prev["accn"] if prev else None)
    return quarters


def check_reported_ttm(data, tag, rows, value):
    # AMZN 的 10-Q 同时披露本季、年初至今和滚动十二个月，后者只用于复核。
    reported = [r for r in data[tag]["units"]["USD"]
                if r.get("form") in ("10-Q","10-Q/A","10-K","10-K/A")
                and r.get("start") == rows[-4]["start"] and r["end"] == rows[-1]["end"]]
    if reported:
        latest = max(reported, key=lambda r: (r["filed"], r["accn"]))
        bm.check(latest["val"] == value, f"{tag} 四季合计与 SEC 同期披露值不符")


def company(url, cik):
    facts = json.loads(bm.pm.fetch_bytes(url,"application/json",user_agent=AGENT,timeout=30))
    bm.check(int(facts["cik"]) == int(cik), "SEC CIK 不符")
    data = facts["facts"]["us-gaap"]
    ocf = fiscal_flows(data[OCF]["units"]["USD"])
    # AMZN 的固定资产标签止于 2017Q1，近年使用生产性资产标签。逐季择一，不相加。
    capex, tags = {}, {}
    for tag in (CAPEX,PRODUCTIVE):
        for period, flow in fiscal_flows(data.get(tag,{}).get("units",{}).get("USD",[])).items():
            if period not in capex:
                capex[period], tags[period] = flow, tag
    periods = sorted(capex.keys() & ocf.keys(),reverse=True)
    bm.check(periods and periods[0][1] == max(end for _,end in capex) == max(end for _,end in ocf),
             "最新季度的两个现金流字段未对齐")
    rows = []
    for key in periods[:8]:
        start,end = key
        if rows and str(end+timedelta(days=1)) != rows[0]["start"]:
            break
        c,filing,base = capex[key]
        o,other,prior = ocf[key]
        bm.check(c>=0, "资本开支符号异常")
        rows.insert(0,dict(start=str(start),end=str(end),capex_tag=tags[key],capex_usd=c,ocf_usd=o,fcf_usd=o-c,
                           accessions=sorted({filing,other,base,prior}-{None})))
    bm.check(len(rows)>=4, "可核验的连续季度不足四季")
    c,o = (sum(r[k] for r in rows[-4:]) for k in ("capex_usd","ocf_usd"))
    bm.check(o>0, "TTM 经营现金流非正")
    check_reported_ttm(data, OCF, rows, o)
    if len({r["capex_tag"] for r in rows[-4:]}) == 1:
        check_reported_ttm(data, rows[-1]["capex_tag"], rows, c)
    return dict(cik=cik,name=facts["entityName"],report_date=rows[-1]["end"],ttm_start=rows[-4]["start"],
                capex_tag=rows[-1]["capex_tag"],ocf_tag=OCF,quarters=rows,ttm_capex_usd=c,ttm_ocf_usd=o,
                capex_ocf_pct=round(c*100/o,2),ttm_fcf_usd=o-c)


def fetch(old, stamp):
    firms, errors, fresh = {}, {}, []
    for ticker,cik in bm.CIKS.items():
        url = ROOT+"CIK"+cik+".json"
        row = bm.pm.observe(lambda:company(url,cik),old.get("vendors",{}).get(ticker,{}),url)
        firms[ticker] = row
        if row["status"]=="ok":
            fresh.append(ticker)
        else:
            errors[ticker] = row["source_error"]
    bm.check(fresh,str(errors))
    return dict(vendors=firms, status="partial" if errors else "ok", source_error=errors or None,
                value=f"{len(fresh)}/4 家", summary_note="TTM 资本开支与经营现金流 · 美元")


if __name__ == "__main__":
    bm.collect("M7",ROOT,fetch)
