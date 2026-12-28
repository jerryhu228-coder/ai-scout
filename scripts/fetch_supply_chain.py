"""U2/U3 月营收。交易所千元转新台币元，FinMind 按营收年月补历史。"""

import csv
import json
import os
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

if __package__:
    from .live_metrics import OUTPUT_DIR, fetch_bytes
else:
    from live_metrics import OUTPUT_DIR, fetch_bytes


OUTPUT = OUTPUT_DIR / "upstream_supply_chain.json"
TWSE = "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"
TPEX = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"
FINMIND = "https://api.finmindtrade.com/api/v4/data?"
GROUPS = {"liquid_cooling": {"3017": "奇鋐", "3324": "双鸿"}, "interconnect": {"2383": "台光电"}}


def month(ym, offset=0):
    year, m = map(int, ym.split("-"))
    date(year, m, 1)
    year, i = divmod(year * 12 + m - 1 + offset, 12)
    return f"{year:04d}-{i + 1:02d}"


def amount(value):
    value = int(str(value).strip().replace(",", ""))
    if value <= 0:
        raise ValueError("营收缺失或非正")
    return value


def official(rows, code):
    row, = [r for r in rows if str(r.get("公司代號", "")).strip() == code]
    digits = re.sub(r"[/ -]", "", row["資料年月"].strip())
    if not re.fullmatch(r"\d{5,6}", digits):
        raise ValueError("无法识别营收年月")
    year = int(digits[:-2]) + (1911 if len(digits) == 5 else 0)
    ym = month(f"{year}-{digits[-2:]}")
    return {month(ym, delta): 1000 * amount(row[f"營業收入-{field}"])
            for delta, field in ((0, "當月營收"), (-1, "上月營收"), (-12, "去年當月營收"))}


def exchange_table(source, accept, fetch):
    # 同一轮串行任务共享整表及失败状态，不跨日缓存。
    root = os.environ.get("AI_SCOUT_TW_CACHE")
    if not root:
        return fetch(source, accept)
    path = Path(root) / source.rsplit("/",1)[-1]
    error = path.with_name(path.name+".error")
    if error.exists():
        raise ValueError(error.read_text())
    if path.exists():
        return path.read_bytes()
    try:
        data = fetch(source, accept)
    except Exception as exc:
        error.write_text(str(exc)[:200])
        raise
    tmp = path.with_name(path.name+".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return data


def exchange(url, codes, fetch=fetch_bytes):
    """只抓一次整表。上柜英文栏位或 JSON 不可用时，读同一官方公开资料的 CSV。"""
    result, errors = {}, []
    market = url[-1]
    for source in (url, f"https://mopsfin.twse.com.tw/opendata/t187ap05_{market}.csv"):
        try:
            if source == url:
                rows = json.loads(exchange_table(source, "application/json", fetch))
            else:
                raw = exchange_table(source, "text/csv", fetch).decode("utf-8-sig")
                rows = list(csv.DictReader(raw.splitlines()))
            for code in codes:
                if code in result:
                    continue
                try:
                    result[code] = (official(rows, code), source, " / ".join(errors))
                except Exception as exc:
                    errors.append(f"{code} {exc}")
            if len(result) == len(codes):
                break
        except Exception as exc:
            errors.append(str(exc)[:140])
    return {code: result.get(code, ({}, None, " / ".join(errors))) for code in codes}


def history(code, current):
    url = FINMIND + urlencode(dict(dataset="TaiwanStockMonthRevenue", data_id=code,
                                   start_date=month(current, -25) + "-01"))
    data = json.loads(fetch_bytes(url, "application/json"))
    if data.get("status") != 200 or not data.get("data"):
        raise ValueError(data.get("msg") or "FinMind 无数据")
    rows = {month(f"{int(r['revenue_year'])}-{int(r['revenue_month']):02d}"): amount(r["revenue"])
            for r in data["data"] if str(r["stock_id"]) == code}
    if not rows:
        raise ValueError("未找到指定公司")
    return rows, url


def company(code, name, old, quote, current, stamp):
    values, source, warning = quote
    previous = dict(old.get("revenues_ntd", {}))
    hist_url = old.get("history_url")
    try:
        # 已有完整历史时不再请求补充源。交易所本月、上月及去年同月数据优先。
        if not values or len(previous) < 23:
            try:
                other, hist_url = history(code, current)
                if not values:
                    values, source = other, hist_url
                else:
                    previous = {**other, **previous}
            except Exception as exc:
                warning = " / ".join(filter(None, [warning, f"FinMind {exc}"]))
        if not values:
            raise ValueError(warning or "未返回营收")
        ym = max(values)
        if ym >= current or ym < max(month(current, -2), old.get("ym", "")):
            raise ValueError(f"营收月份异常或早于已有快照 {ym}")
        previous.update(values)
        revenues = {k: v for k, v in previous.items() if month(ym, -23) <= k <= ym}
        now = revenues[ym]
        yoy, mom = [round(100 * (now / revenues[month(ym, d)] - 1), 2) for d in (-12, -1)]
        # 不跨过缺失月份连线。即使补充源失败，官方上月与当月仍可画图。
        months = []
        for i in range(12):
            key = month(ym, -i)
            if key not in revenues:
                break
            months.insert(0, key)
        return dict(name=name, ym=ym, revenue_ntd=now, yoy_pct=yoy, mom_pct=mom,
                    revenues_ntd=revenues, months=months,
                    trend_series=[revenues[k] / 1e8 for k in months],
                    signal_level="high" if yoy < 0 else "elevated" if mom < 0 else "normal",
                    source_url=source, history_url=hist_url, fetched_at=stamp, stale=False,
                    error=warning or None)
    except Exception as exc:
        return {**old, "name": name, "stale": bool(old.get("fetched_at")), "error": str(exc)[:450]}


def main():
    data = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    current = now.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m")
    with ThreadPoolExecutor(max_workers=4) as pool:
        twse = pool.submit(exchange, TWSE, ("3017", "2383"))
        tpex = pool.submit(exchange, TPEX, ("3324",))
        quotes = {**twse.result(), **tpex.result()}
        jobs = {}
        for key, group in GROUPS.items():
            old = data.get(key, {}).get("companies", {})
            for code, name in group.items():
                jobs[code] = pool.submit(company, code, name, old.get(code, {}), quotes[code], current, stamp)
        for key, group in GROUPS.items():
            companies = {code: jobs[code].result() for code in group}
            errors = [f"{k} {v['error']}" for k, v in companies.items() if v.get("error")]
            data[key] = {"companies": companies, "error": " / ".join(errors) or None}
            for code, item in companies.items():
                print(code, item["name"], item.get("ym"), item.get("revenue_ntd"),
                      item.get("yoy_pct"), item.get("mom_pct"), item["error"] or "OK")
    data["updated_at"] = stamp
    OUTPUT.parent.mkdir(exist_ok=True)
    temp = OUTPUT.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)


if __name__ == "__main__":
    main()
