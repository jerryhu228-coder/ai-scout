"""U13 · PJM 已结算实时小时价。用美东交易日配对，区分节点总价差与纯拥堵项。"""
import json
import os
import ssl
from datetime import datetime, time, timedelta, timezone
from math import isfinite
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://api.pjm.com/api/v1/rt_hrl_lmps"
NODES = {35010337:"DOMINION HUB", 51288:"WESTERN HUB"}
ET = ZoneInfo("America/New_York")
KEY_FILE = Path.home()/".config"/"ai_scout"/"pjm_api_key"


def prices(node, start, end, key):
    params = dict(pnode_id=node, rowCount=500, startRow=1, row_is_current="true",
                  datetime_beginning_ept=f"{start:%m/%d/%Y} 00:00to{end:%m/%d/%Y} 23:59")
    req = Request(URL+"?"+urlencode(params), headers={"Accept":"application/json","User-Agent":"AI-Scout/1.0"})
    if key:
        req.add_unredirected_header("Ocp-Apim-Subscription-Key",key)
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats()["x509_ca"] and Path("/etc/ssl/cert.pem").is_file():
        ctx.load_verify_locations(cafile="/etc/ssl/cert.pem")
    try:
        with urlopen(req, context=ctx, timeout=15) as response:
            data = json.load(response)
    except HTTPError as exc:
        hint = "，请检查 PJM_API_KEY 或 ~/.config/ai_scout/pjm_api_key" if exc.code in (401,403) else ""
        raise ValueError(f"PJM HTTP {exc.code}{hint}") from None
    except json.JSONDecodeError:
        raise ValueError("PJM 未返回 JSON，请核查访问权限或 PJM_API_KEY") from None
    except Exception as exc:
        raise ValueError(f"PJM 请求失败：{type(exc).__name__}") from None
    items = data.get("items")
    bm.check(items and len(items) == int(data["totalRows"]), "PJM 小时数据为空或分页不完整")
    result = {}
    for row in items:
        bm.check(int(row["pnode_id"]) == node and row["pnode_name"].strip().upper() == NODES[node],
                 "PJM 节点名称或编号不符")
        if str(row.get("row_is_current", True)).lower() not in ("true","1"):
            continue
        t = datetime.fromisoformat(row["datetime_beginning_utc"])
        t = t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)
        point = [float(row[k]) for k in ("total_lmp_rt","congestion_price_rt")]
        bm.check(not (t.minute or t.second or t.microsecond) and t not in result and all(map(isfinite,point)),
                 "PJM 重复时点或电价无效")
        result[t] = point
    return result


def fetch(old, stamp):
    key = os.getenv("PJM_API_KEY","").strip()
    if not key and KEY_FILE.is_file():
        key = KEY_FILE.read_text().strip()
    end = datetime.fromisoformat(stamp).astimezone(ET).date()-timedelta(days=1)
    # 每个节点一次请求，不补页。使用 UTC 唯一键，夏令时切换日保留实际 23/25 小时。
    region, hub = (prices(node,end-timedelta(days=6),end,key) for node in NODES)
    for i in range(7):
        day = end-timedelta(days=i)
        midnight = datetime.combine(day,time.min,ET)
        first = midnight.astimezone(timezone.utc)
        n = int(((midnight+timedelta(days=1)).astimezone(timezone.utc)-first).total_seconds()/3600)
        times = [first+timedelta(hours=j) for j in range(n)]
        if all(t in region and t in hub for t in times):
            break
    else:
        raise ValueError("近七个美东交易日均未取得两节点同日完整小时数据")
    bm.check(str(day) >= old.get("market_date",""), "节点电价日期早于已保存快照")
    hourly = [dict(utc=t.isoformat(),region_lmp=region[t][0],hub_lmp=hub[t][0],
                   region_congestion=region[t][1],hub_congestion=hub[t][1]) for t in times]
    spread = round(sum(r["region_lmp"]-r["hub_lmp"] for r in hourly)/n, 5)
    congestion = round(sum(r["region_congestion"]-r["hub_congestion"] for r in hourly)/n, 5)
    return dict(market_date=str(day),region="DOMINION HUB",benchmark="WESTERN HUB",hours=n,hourly=hourly,
                lmp_spread_usd_mwh=spread,congestion_spread_usd_mwh=congestion,
                value=f"{spread:+.2f} $/MWh",summary_note=f"{day} 美东 · {n} 小时 · 其中拥堵分量 {congestion:+.2f} $/MWh",
                status="partial" if i else "ok",source_error=f"最近完整披露日较目标日期滞后 {i} 天" if i else None)


if __name__ == "__main__":
    bm.collect_daily("U13", URL, fetch)
