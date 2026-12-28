"""抓取台积电最近六个已披露月份的合并营收，独立保存上游快照。"""

import json
import re
from datetime import datetime, timedelta, timezone

# 复用项目的 urllib 请求和 macOS 系统证书校验，不调用中游快照写入逻辑。
if __package__:
    from .live_metrics import OUTPUT_DIR, fetch_bytes
else:
    from live_metrics import OUTPUT_DIR, fetch_bytes


OUTPUT = OUTPUT_DIR / "upstream_metrics.json"
SOURCE = "https://investor.tsmc.com/english/monthly-revenue/{}"
CHINESE_SOURCE = "https://investor.tsmc.com/chinese/monthly-revenue/{}"
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
CHINESE_MONTHS = "一月 二月 三月 四月 五月 六月 七月 八月 九月 十月 十一月 十二月".split()


def plain(fragment):
    text = re.sub(r"<[^>]*>", " ", fragment)
    return " ".join(text.replace("&nbsp;", " ").replace("&#160;", " ").split())


def parse_year(page, year):
    """以年月为键，保留官网的百万新台币整数及已披露同比。"""
    chinese = f"{year}年每月營業額報告" in page and "新台幣百萬元" in page
    if not chinese and (not re.search(rf"\b{year}\s+Monthly Revenue\b", page, re.I)
                        or not re.search(r"Millions of New Taiwan Dollars", page, re.I)):
        raise ValueError(f"{year} 年份或新台币百万元单位未确认")
    header = "合併營收 營收金額 年度增(減)比率" if chinese else "Consolidated Net Revenue YoY Change"
    months = CHINESE_MONTHS if chinese else MONTHS
    for table in re.findall(r"<table\b[^>]*>(.*?)</table>", page, re.I | re.S):
        if header.lower() not in plain(table).lower():
            continue
        rows = {}
        for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.I | re.S):
            cells = [plain(c) for c in re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.I | re.S)]
            if not cells or cells[0][:3].lower() not in months:
                continue
            month = months.index(cells[0][:3].lower()) + 1
            ym = f"{year}-{month:02d}"
            if len(cells) != 3:
                raise ValueError(f"{ym} 营收表列数异常")
            amount, yoy = cells[1:]
            if amount in ("", "-", "—") and yoy in ("", "-", "—"):
                continue  # 未披露的月份留空，不按零收入处理。
            yoy = yoy.replace("−", "-").replace("&minus;", "-").replace(" ", "")
            if yoy.startswith("(") and yoy.endswith(")"):
                yoy = "-" + yoy[1:-1]
            if (not re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d+", amount)
                    or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?%", yoy) or ym in rows):
                raise ValueError(f"{ym} 营收或同比格式异常")
            revenue = int(amount.replace(",", ""))
            if revenue <= 0:
                raise ValueError(f"{ym} 营收无效")
            rows[ym] = (revenue, float(yoy[:-1]))
        return rows
    raise ValueError(f"{year} 未找到合并营收表")


def fetch_monthly(today, source=SOURCE):
    # 多读一个月以便计算首月环比。年初按需回溯上一年度。
    end = today.replace(day=1) - timedelta(days=1)
    rows = {}
    for year in (end.year, end.year - 1):
        page = fetch_bytes(source.format(year), "text/html").decode("utf-8")
        rows.update(parse_year(page, year))
        months = sorted(ym for ym in rows if ym <= end.strftime("%Y-%m"))
        if len(months) >= 7:
            break
    if len(months) < 7:
        raise ValueError("已披露月份不足，无法计算完整六个月环比")
    months = months[-7:]
    if months[-1] < (end.replace(day=1) - timedelta(days=1)).strftime("%Y-%m"):
        raise ValueError(f"官网数据仅到 {months[-1]}，请核对更新进度")
    result = []
    for previous, ym in zip(months, months[1:]):
        if (datetime.strptime(ym, "%Y-%m") - timedelta(days=1)).strftime("%Y-%m") != previous:
            raise ValueError(f"{ym} 前一个月数据缺失")
        amount, yoy = rows[ym]
        result.append({
            "ym": ym,
            "revenue_ntd_billion": amount / 1000,
            "yoy_pct": yoy,
            "mom_pct": round(100 * (amount / rows[previous][0] - 1), 2),
        })
    return result


def signal(monthly):
    """红灯优先。高增速区间允许单月回落，连续两次走平或回落转黄。"""
    yoy = [r["yoy_pct"] for r in monthly[-3:]]
    mom = [r["mom_pct"] for r in monthly[-3:]]
    if yoy[-1] < 10:
        return "high", "同比低于 10%"
    if yoy[0] >= yoy[1] >= yoy[2]:
        return "elevated", "同比增速连续两个月走平或回落"
    if mom[-2] <= 0 and mom[-1] <= 0:
        return "elevated", "月度营收连续两个月持平或下降"
    if mom[0] >= mom[1] >= mom[2]:
        return "elevated", "环比增速连续两个月走平或回落"
    if yoy[-1] >= 30:
        return "normal", "同比达到 30% 且未连续两个月走弱"
    return "elevated", "同比在 10% 至 30% 之间"


def main():
    data = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    old = data.get("tsmc") or {}
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        today = now.astimezone(timezone(timedelta(hours=8))).date()
        source = SOURCE
        try:
            monthly = fetch_monthly(today)
        except (OSError, ValueError) as exc:
            print(f"英文月报不可用，改查台积电中文月报 · {exc}")
            source = CHINESE_SOURCE
            monthly = fetch_monthly(today, source)
        if old.get("monthly") and old["monthly"][-1]["ym"] > monthly[-1]["ym"]:
            raise ValueError("官网返回的月份早于上次快照")
        level, reason = signal(monthly)
        tsmc = {
            "fetched_at": stamp,
            "source_url": source.format(monthly[-1]["ym"][:4]),
            "monthly": monthly,
            "trend_series": [r["yoy_pct"] for r in monthly],
            "signal_level": level,
            "signal_reason": reason,
            "error": None,
        }
    except Exception as exc:
        # 保留最后一次成功快照及其时间，前端会明确标记缓存状态。
        tsmc = old or {"monthly": [], "trend_series": [], "signal_level": "unknown"}
        tsmc["error"] = (str(exc) or type(exc).__name__)[:240]
        print(f"TSMC 抓取异常 · {tsmc['error']}")
        if tsmc.get("monthly"):
            print("沿用历史快照", tsmc.get("fetched_at"))
    data.update(updated_at=stamp, tsmc=tsmc)
    OUTPUT.parent.mkdir(exist_ok=True)
    temp = OUTPUT.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")
    temp.replace(OUTPUT)

    if tsmc.get("monthly"):
        print("TSMC 合并营收 ·", tsmc["source_url"])
        print("月份       营收 (NT$B)     YoY      MoM (计算)")
        for r in tsmc["monthly"]:
            print(f"{r['ym']}  {r['revenue_ntd_billion']:>11,.3f}  "
                  f"{r['yoy_pct']:>+7.1f}%  {r['mom_pct']:>+8.2f}%")
        print("信号", tsmc["signal_level"], "·", tsmc["signal_reason"])
    print("已写入", OUTPUT)


if __name__ == "__main__":
    main()
