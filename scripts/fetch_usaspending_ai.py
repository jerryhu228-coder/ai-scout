"""D10 · 按首次承诺日筛选联邦主合同，金额采用入选合同当前累计义务额。"""
import json
import re
from decimal import Decimal

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
VENDORS = ("PALANTIR", "SCALE AI", "ANDURIL")


def fetch(old, stamp):
    months = bm.months(stamp[:7],12)
    start, end = months[0]+"-01", stamp[:10]
    filters = {"time_period":[{"start_date":start,"end_date":end}],
               "award_type_codes":["A","B","C","D"], "recipient_search_text":list(VENDORS)}
    fields = ["Award ID","Recipient Name","Base Obligation Date","Award Amount"]
    seen, awards = set(), []
    for page in range(1,16):
        body = dict(filters=filters, fields=fields, page=page, limit=100,
                    sort="Award Amount", order="desc", subawards=False)
        data = json.loads(bm.pm.fetch_bytes(URL,"application/json",body), parse_float=Decimal)
        meta = data["page_metadata"]
        bm.check(meta["page"] == page and data["results"], "USAspending 空结果或分页异常")
        for row in data["results"]:
            identifier = row["generated_internal_id"]
            bm.check(identifier and identifier not in seen, "合同重复或缺少标识，停止汇总")
            seen.add(identifier)
            name = re.sub(r"[^A-Z0-9]+"," ",row["Recipient Name"].upper()).strip()
            vendor = next((v for v in VENDORS if name == v or name.startswith(v+" ")), None)
            if not vendor:
                continue
            day = bm.date.fromisoformat(row["Base Obligation Date"]).isoformat()
            if not start <= day <= end:
                continue
            cents = Decimal(str(row["Award Amount"]))*100
            bm.check(cents.is_finite() and cents == int(cents), "合同金额缺失或非美分精度")
            awards.append(dict(id=identifier,vendor=vendor,recipient=row["Recipient Name"],
                               base_obligation_date=day,amount_cents=int(cents)))
        if meta["hasNext"] is False:
            break
    else:
        raise ValueError("USAspending 分页未取全")
    bm.check(awards, "未核实目标企业的新签合同")
    totals = {m:0 for m in months}
    counts = {m:0 for m in months}
    vendors = {v:dict(contract_count=0,amount_cents=0) for v in VENDORS}
    for a in awards:
        m, v = a["base_obligation_date"][:7], a["vendor"]
        totals[m] += a["amount_cents"]
        counts[m] += 1
        vendors[v]["amount_cents"] += a["amount_cents"]
        vendors[v]["contract_count"] += 1
    usd = sum(totals.values())/100
    return dict(ym=months[-1], months=months, window_start=start, window_end=end,
                trend_series=[totals[m]/100 for m in months], count_series=list(counts.values()),
                contract_count=len(awards), total_usd=usd, vendors=vendors, awards=awards,
                basis="按首次义务日统计新签主合同（含本月），金额为当前累计义务额，含后续修订",
                value=f"${usd/1e8:.2f} 亿", summary_note=f"12 个月新签 {len(awards):,} 笔 · 累计承诺额")


if __name__ == "__main__":
    bm.collect("D10", URL, fetch)
