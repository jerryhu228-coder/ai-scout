"""U7 · Census HS 847150，两地必须使用相同报告月。"""
import json
import os
from datetime import date
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://api.census.gov/data/timeseries/intltrade/imports/hs"


def country(code, start, end, key):
    params = dict(get="GEN_VAL_MO,CTY_NAME", I_COMMODITY="847150", CTY_CODE=code,
                  time=f"from {start} to {end}")
    if key:
        params["key"] = key
    # 不输出带密钥的请求地址。
    try:
        body = bm.pm.fetch_bytes(URL+"?"+urlencode(params), "application/json")
        if b"key" in body[:1500].lower() and not body.lstrip().startswith(b"["):
            raise ValueError("Census API Key 缺失或无效")
        table = json.loads(body)
    except HTTPError as exc:
        raise ValueError(f"Census HTTP {exc.code}，请核查 API Key 或配额") from None
    except json.JSONDecodeError:
        raise ValueError("Census 未返回 JSON，请核查 CENSUS_API_KEY") from None
    except Exception as exc:
        raise ValueError(str(exc).replace(key, "***") if key else str(exc)) from None
    values = {}
    for line in table[1:]:
        row = dict(zip(table[0], line, strict=True))
        ym = row["time"]
        bm.check(str(row["CTY_CODE"]) == code and str(row["I_COMMODITY"]) == "847150"
                 and start <= ym <= end and ym not in values and str(row["GEN_VAL_MO"]).isdigit(),
                 "进口国别、商品或金额异常")
        values[ym] = int(row["GEN_VAL_MO"])
    bm.check(values, "Census 未返回该地区月报")
    return values


def fetch(old, stamp):
    private = Path.home()/".config"/"ai_scout"/"census_api_key"
    key = os.getenv("CENSUS_API_KEY","").strip()
    if not key and private.is_file():
        key = private.read_text().strip()
    current = date.today().strftime("%Y-%m")
    start, end = bm.month(current,-18), bm.month(current,-1)
    mx, tw = [country(code,start,end,key) for code in ("2010","5830")]
    ym = max(mx.keys() & tw.keys())
    rows = [dict(ym=m, mexico_usd=mx[m], taiwan_usd=tw[m], total_usd=mx[m]+tw[m])
            for m in bm.months(ym,13)]
    vals = [r["total_usd"] for r in rows]
    return dict(ym=ym, months=bm.months(ym,12), trend_series=vals[1:], monthly=rows[1:],
                commodity="847150", country_codes={"mexico":"2010","taiwan":"5830"},
                total_usd=vals[-1], year_ago_usd=vals[0], yoy_pct=bm.change(vals[-1], vals[0]),
                mom_pct=bm.change(vals[-1], vals[-2]), value=f"${vals[-1]/1e8:.2f} 亿",
                summary_note=f"{ym} · 墨西哥及台湾进口合计")


if __name__ == "__main__":
    bm.collect("U7", URL, fetch)
