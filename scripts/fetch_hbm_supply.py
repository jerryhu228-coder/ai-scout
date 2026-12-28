"""U10 · 韩国 HS 8542 出口代理与台湾存储、封测月报。"""
from urllib.error import HTTPError
from urllib.parse import urlencode

if __package__:
    from . import batch_metrics as bm, fetch_tw_cowos_asic as taiwan
else:
    import batch_metrics as bm
    import fetch_tw_cowos_asic as taiwan

URL = "https://comtradeapi.un.org/public/v1/preview/C/M/HS"


def exports(url, periods):
    try:
        data = bm.pm.request(url)
    except HTTPError as exc:
        if exc.code != 400:
            raise
        # 仅在长查询参数被拒绝时改用短窗口，403、限流、格式错误均直接降级。
        periods = dict(list(periods.items())[-3:])
        url = URL+"?period="+",".join(periods)+"&reporterCode=410&partnerCode=490&cmdCode=8542&flowCode=X"
        try:
            data = bm.pm.request(url)
        except Exception as fallback:
            raise ValueError("12 个月 HTTP 400，3 个月 "+bm.pm.reason(fallback)) from fallback
    values = {}
    for row in data["data"]:
        ym = str(row["period"])
        value = row["primaryValue"]
        bm.check(ym in periods and ym not in values and str(row["reporterCode"]) == "410"
                 and str(row["partnerCode"]) == "490" and row["flowCode"] == "X"
                 and str(row["cmdCode"]) == "8542" and row.get("isReported") is not False
                 and str(row.get("partner2Code",0)) == "0" and str(row.get("motCode",0)) == "0"
                 and row.get("customsCode","C00") == "C00"
                 and type(value) in (int,float) and value >= 0, "Comtrade 月份、口径或金额异常")
        values[ym] = value
    bm.check(len(values) >= 2, "Comtrade 未返回可比月度出口数据")
    months = [periods[m] for m in sorted(values)]
    amounts = [values[m] for m in sorted(values)]
    bm.check(months == bm.months(months[-1], len(months)), "Comtrade 月度序列不连续")
    value = f"${amounts[-1]/1e8:.2f} 亿"
    return dict(source_url=url, report_date=months[-1]+"-01", ym=months[-1], months=months, trend_series=amounts,
                hs="8542", reporter="韩国", partner="Other Asia, nes (490)，台湾代理口径",
                export_usd=amounts[-1], value=value, summary_note=f"{months[-1]} 韩国 IC 出口代理 {value}")


def fetch(old, stamp):
    periods = {m.replace("-",""):m for m in bm.months(bm.month(stamp[:7],-1),12)}
    url = URL+"?"+urlencode(dict(period=",".join(periods), reporterCode=410, partnerCode=490,
                                 cmdCode="8542", flowCode="X", partner2Code=0, customsCode="C00", motCode=0))
    return taiwan.paired("U10", old, stamp, url, lambda: exports(url,periods))


if __name__ == "__main__":
    bm.collect("U10", taiwan.tw.TWSE, fetch)
