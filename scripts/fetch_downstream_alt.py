"""下游周度指标。仅依赖标准库，两个来源各自保留最近一次完整快照。"""

import gzip
import json
import os
import re
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

OUTPUT_DIR = Path(os.environ.get("AI_SCOUT_OUTPUT_DIR", Path(__file__).resolve().parents[1] / "output"))
OUTPUT = OUTPUT_DIR / "downstream_metrics.json"
PACKAGES = ("openai", "@anthropic-ai/sdk", "@modelcontextprotocol/sdk", "langchain")
NPM = "https://api.npmjs.org/downloads"
NVD = "https://services.nvd.nist.gov/rest/json/cves/2.0"
GITHUB = "https://api.github.com/advisories"
ACCELERATION_PCT = 30
DAY = timedelta(days=1)
TLS = ssl.create_default_context()
if not TLS.cert_store_stats()["x509_ca"] and Path("/etc/ssl/cert.pem").is_file():
    TLS.load_verify_locations(cafile="/etc/ssl/cert.pem")


def request(url):
    headers = {"User-Agent": "AI-Scout/1.0", "Accept": "application/json", "Accept-Encoding": "gzip"}
    with urlopen(Request(url, headers=headers), timeout=30, context=TLS) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw), response.headers.get("Link", "")


def week_ends(end, n):
    return [str(end - DAY * (7 * i)) for i in reversed(range(n))]


def growth(current, previous):
    return round(100 * (current - previous) / previous, 2) if previous else None


def sdk_signal(series):
    a, b, c, d = series[-4:]
    if a > b > c > d:
        return "high"
    if (c and 100 * d > 105 * c) or b < c < d:
        return "normal"
    return "elevated"


def fetch_sdk(today):
    # 指定未来或尚未汇总的日期时，range 可能返回占位零。先查 npm 的可用日。
    ends, latest = {}, {}
    for name in PACKAGES:
        point, _ = request(f"{NPM}/point/last-day/{quote(name, safe='@')}")
        if point["package"] != name or point["start"] != point["end"]:
            raise ValueError(f"{name} 最新统计日异常")
        ends[name] = date.fromisoformat(point["end"])
        latest[name] = point["downloads"]
    end = min(ends.values())
    if max(ends.values()) >= today or end < today - 3 * DAY:
        raise ValueError(f"npm 统计日异常或滞后，最近共同日期 {end}")
    start = end - 55 * DAY
    days = [str(start + DAY * i) for i in range(56)]
    packages = {}
    for name in PACKAGES:
        url = f"{NPM}/range/{start}:{end}/{quote(name, safe='@')}"
        page, _ = request(url)
        if page["package"] != name or [r["day"] for r in page["downloads"]] != days:
            raise ValueError(f"{name} 缺少连续 56 天的下载明细")
        counts = [r["downloads"] for r in page["downloads"]]
        if any(type(v) is not int or v < 0 for v in counts):
            raise ValueError(f"{name} 下载量异常")
        if ends[name] == end and counts[-1] != latest[name]:
            raise ValueError(f"{name} 最新日与区间统计不一致")
        weeks = [sum(counts[i:i+7]) for i in range(0, 56, 7)]
        packages[name] = {"weekly_downloads": weeks[-1], "wow_pct": growth(weeks[-1], weeks[-2]),
                          "trend_series": weeks, "source_url": url}
    series = [sum(values) for values in zip(*(p["trend_series"] for p in packages.values()))]
    return {
        "source": "npm", "start_date": str(start), "end_date": str(end),
        "week_ends": week_ends(end, 8), "total_weekly_downloads": series[-1],
        "wow_pct": growth(series[-1], series[-2]), "packages": packages,
        "trend_series": series, "signal_level": sdk_signal(series),
    }


# 仅在公开公告标题和描述中筛选，排除 User-Agent、SSH Agent 等常见非 AI 用法。
KEYWORDS = re.compile(
    r"\b(?:AI|LLMs?|MCP|LangChain|prompt[ -]+injection|artificial intelligence|"
    r"large language models?|model context protocol|OpenAI|ChatGPT|Claude Code|agentic)\b", re.I)
AGENT = re.compile(r"\bagents?\b", re.I)
AGENT_CONTEXT = re.compile(r"\b(?:prompts?|chatbots?|inference|tool[ -]call(?:ing|s)?|"
                           r"autonomous|generative|copilot|Claude|Gemini|GPT|OpenClaw)\b", re.I)


def matches(text):
    return bool(KEYWORDS.search(text) or (AGENT.search(text) and AGENT_CONTEXT.search(text)))


def severity(metrics):
    for key in ("cvssMetricV40", "cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
        for row in sorted(metrics.get(key, []), key=lambda r: r.get("type") != "Primary"):
            rating = row["cvssData"].get("baseSeverity") or row.get("baseSeverity")
            if rating:
                return rating.upper()
    return "UNKNOWN"


def nvd_url(start, end):
    params = {"pubStartDate": f"{start}T00:00:00.000Z", "pubEndDate": f"{end}T23:59:59.999Z",
              "resultsPerPage": 2000}
    return f"{NVD}?{urlencode(params)}&noRejected"


def nvd_entries(start, end):
    # 固定时间范围并核实每页进度，任一页缺失则放弃整轮聚合。
    offset, total = 0, None
    while total is None or offset < total:
        if offset:
            time.sleep(6.1)
        page, _ = request(f"{nvd_url(start, end)}&startIndex={offset}")
        if total is None:
            total = page["totalResults"]
        rows = page["vulnerabilities"]
        if (not rows or page["startIndex"] != offset or page["totalResults"] != total
                or len(rows) != page["resultsPerPage"] or offset + len(rows) > total):
            raise ValueError("NVD 公告分页缺失或总数变化")
        for row in rows:
            cve = row["cve"]
            if cve.get("vulnStatus", "").lower() in ("rejected", "reject"):
                continue
            desc = " ".join(d["value"] for d in cve["descriptions"] if d["lang"] == "en")
            yield cve["id"], cve["published"], desc, severity(cve.get("metrics", {}))
        offset += len(rows)


def github_entries(start, end):
    params = {"published": f"{start}..{end}", "type": "reviewed", "per_page": 100}
    url = f"{GITHUB}?{urlencode(params)}"
    visited = set()
    while url:
        if not url.startswith(GITHUB + "?") or url in visited:
            raise ValueError("GitHub 分页链接异常")
        visited.add(url)
        page, links = request(url)
        if not isinstance(page, list) or not page:
            raise ValueError("GitHub 公告页为空")
        for row in page:
            if row.get("cve_id") and not row.get("withdrawn_at"):
                text = (row.get("summary") or "") + " " + (row.get("description") or "")
                yield row["cve_id"], row["published_at"], text, (row.get("severity") or "unknown").upper()
        link = re.search(r'<([^>]+)>;\s*rel="next"', links)
        url = link[1] if link else None


def aggregate_cves(entries, start, end):
    found = {}
    for cve_id, published, description, rating in entries:
        if not matches(description):
            continue
        day = date.fromisoformat(published[:10])
        if not start <= day <= end or not re.fullmatch(r"CVE-\d{4}-\d{4,}", cve_id):
            raise ValueError("公告日期或 CVE 编号异常")
        if cve_id in found and published >= found[cve_id]["published"]:
            continue
        text = re.split(r"(?<=[.!?])\s+", " ".join(description.split()), maxsplit=1)[0]
        found[cve_id] = {"id": cve_id, "published": published, "severity": rating,
                         "summary": text if len(text) <= 200 else text[:199] + "…"}
    ordered = sorted(found.values(), key=lambda r: (r["published"], r["id"]), reverse=True)
    # 前两天只进入 30 日总数，不混入四个完整的 7 天窗口。
    series = [0] * 4
    for row in ordered:
        age = (end - date.fromisoformat(row["published"][:10])).days
        if age < 28:
            series[3 - age // 7] += 1
    severe = [r for r in ordered if r["severity"] in ("HIGH", "CRITICAL")]
    high = len(severe)
    high_7d = sum(r["published"][:10] >= str(end - 6 * DAY) for r in severe)
    prior = sum(series[:3])
    accelerated = prior > 0 and series[-1] * 300 >= prior * (100 + ACCELERATION_PCT)
    return {
        "start_date": str(start), "end_date": str(end), "week_ends": week_ends(end, 4),
        "last_7d_count": series[-1], "last_30d_count": len(ordered),
        "high_critical_7d_count": high_7d,
        "high_critical_count": high, "high_critical_pct": round(high * 100 / len(ordered), 2) if ordered else None,
        "unrated_count": sum(r["severity"] == "UNKNOWN" for r in ordered),
        "previous_3w_avg": round(prior / 3, 2), "growth_pct": growth(series[-1] * 3, prior),
        "acceleration_threshold_pct": ACCELERATION_PCT, "latest": ordered[:3],
        "trend_series": series, "signal_level": "elevated" if accelerated else "normal",
    }


def reason(exc):
    return (str(exc) or type(exc).__name__)[:200]


def fetch_cves(today, previous_source):
    start, end = today - 30 * DAY, today - DAY
    try:
        data = aggregate_cves(nvd_entries(start, end), start, end)
        return dict(data, source="NVD", source_url=nvd_url(start, end))
    except Exception as exc:
        # 已有 NVD 快照时维持同源可比性，首次接入失败时才用 GitHub 的独立完整窗口。
        error = f"NVD · {reason(exc)}"
        if previous_source == "NVD":
            raise ValueError(error) from exc
    try:
        data = aggregate_cves(github_entries(start, end), start, end)
        return dict(data, source="GitHub Reviewed", source_url=GITHUB, error=error)
    except Exception as exc:
        raise ValueError(f"{error} · GitHub · {reason(exc)}") from exc


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def refresh(old, fetch, *args):
    try:
        item = fetch(*args)
        if old.get("end_date", "") > item["end_date"]:
            raise ValueError("数据截止日早于已有快照")
        return {"error": None, **item, "fetched_at": timestamp(), "stale": False}
    except Exception as exc:
        empty = {"fetched_at": None, "trend_series": [], "signal_level": "unknown"}
        return {**(old or empty), "stale": bool(old.get("fetched_at")), "error": reason(exc)}


def report(name, item):
    def percent(value):
        return f"{value:.2f}%" if value is not None else "无可比基数"

    if item["error"]:
        print(name, item["error"], "· 沿用历史快照" if item["stale"] else "")
    if not item["fetched_at"]:
        print(name, "暂无可用快照")
        return
    print(name, item["source"], item["start_date"], "至", item["end_date"], "UTC ·", item["signal_level"])
    if name == "D1":
        print(f"  最新周下载 {item['total_weekly_downloads']:,} 次，周环比 {percent(item['wow_pct'])}")
        for package, p in item["packages"].items():
            print(f"  {package:<28} {p['weekly_downloads']:>12,}")
    else:
        print(f"  近 7 天 {item['last_7d_count']} 条，较前三周均值 {percent(item['growth_pct'])}，"
              f"其中高危/严重 {item.get('high_critical_7d_count', '—')} 条")
        print(f"  近 30 天 {item['last_30d_count']} 条，高危/严重 {item['high_critical_count']} 条"
              f"（{percent(item['high_critical_pct'])}），未评级 {item['unrated_count']} 条")
        print("  最新公告", " ".join(row["id"] for row in item["latest"]))
    print("  周序列", item["trend_series"])


def main():
    old = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    today = datetime.now(timezone.utc).date()
    previous = old.get("ai_cves", {})
    with ThreadPoolExecutor(max_workers=2) as pool:
        d1 = pool.submit(refresh, old.get("sdk_downloads", {}), fetch_sdk, today)
        d2 = pool.submit(refresh, previous, fetch_cves, today, previous.get("source"))
        sdk = d1.result()
        report("D1", sdk)
        cves = d2.result()
        report("D2", cves)
    data = {**old, "updated_at": timestamp(), "sdk_downloads": sdk, "ai_cves": cves}
    OUTPUT.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile("w", dir=OUTPUT.parent, encoding="utf-8", delete=False) as temp:
        json.dump(data, temp, ensure_ascii=False, indent=2, allow_nan=False)
        temp.write("\n")
    Path(temp.name).replace(OUTPUT)
    print("已写入", OUTPUT)


if __name__ == "__main__":
    main()
