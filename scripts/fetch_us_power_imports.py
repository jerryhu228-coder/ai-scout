"""U14 · Census 全美进口，不叠加国别分项。两个税号在同一最新月份与上年同期比较。"""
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
CODES = ("850422","850423")
KEY_PATH = Path.home()/".config"/"ai_scout"/"census_api_key"


def series(code, start, end, key):
    params = dict(get="GEN_VAL_MO",I_COMMODITY=code,time=f"from {start} to {end}")
    if key:
        params["key"] = key
    # 不将带 key 的完整 URL 或错误响应写入日志或 GitHub。
    try:
        raw = bm.pm.fetch_bytes(URL+"?"+urlencode(params),"application/json")
        table = json.loads(raw)
    except HTTPError as exc:
        raise ValueError(f"Census HTTP {exc.code}，请核查配额或 CENSUS_API_KEY / ~/.config/ai_scout/census_api_key") from None
    except json.JSONDecodeError:
        raise ValueError("Census 未返回 JSON，请核查访问权限或 CENSUS_API_KEY") from None
    except Exception as exc:
        raise ValueError(f"Census 请求失败 · {type(exc).__name__}") from None
    bm.check(isinstance(table,list) and len(table)>1 and "CTY_CODE" not in table[0],"Census 无有效全国月度总额")
    values = {}
    for line in table[1:]:
        r = dict(zip(table[0],line,strict=True))
        ym = r["time"]
        date.fromisoformat(ym+"-01")
        bm.check(r["I_COMMODITY"]==code and start<=ym<=end and ym not in values and str(r["GEN_VAL_MO"]).isdigit(),
                 "Census 月份、税号或金额异常")
        values[ym] = int(r["GEN_VAL_MO"])
    return values


def fetch(old, stamp):
    key = os.getenv("CENSUS_API_KEY","").strip()
    if not key and KEY_PATH.is_file():
        key = KEY_PATH.read_text().strip()
    current = date.today().strftime("%Y-%m")
    data = {k:series(k,bm.month(current,-18),bm.month(current,-1),key) for k in CODES}
    ym = max(max(v) for v in data.values())
    prior = bm.month(ym,-12)
    bm.check(all(ym in v and prior in v for v in data.values()),"两税号最新月份或上年同期未对齐")
    by_hs = {k:dict(total_usd=v[ym],year_ago_usd=v[prior],yoy_pct=bm.change(v[ym],v[prior])) for k,v in data.items()}
    total, base = (sum(v[m] for v in data.values()) for m in (ym,prior))
    yoy = bm.change(total,base)
    note = f"同比 {yoy:+.2f}%" if yoy is not None else "上年基数为零"
    return dict(ym=ym,by_hs=by_hs,total_usd=total,year_ago_usd=base,yoy_pct=yoy,
                value=f"{total/1e8:.2f} 亿美元",summary_note=f"{ym} · {note}")


if __name__ == "__main__":
    bm.collect_daily("U14",URL,fetch)
