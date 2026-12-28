"""U4 只解析电网运营商发布的负荷侧披露，不将发电队列或负荷预测当作并网容量。"""

import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import urljoin

if __package__:
    from . import pulse_metrics as pm
else:
    import pulse_metrics as pm

OUTPUT = pm.OUTPUT_DIR / "grid_queue_metrics.json"
RELEASES = "https://www.ercot.com/news/releases"
ERCOT = "https://www.ercot.com/news/release/12102026-ercot-publishes-data"
PJM = "https://insidelines.pjm.com/pjm-kicks-off-annual-process-of-vetting-large-load-requests/"
TOPIC = re.compile(r"batch zero|large load|data cent(?:er|re)", re.I)


def plain(raw):
    raw = re.sub(r"<(script|style)\b.*?</\1>", " ", raw, flags=re.S | re.I)
    return " ".join(html.unescape(re.sub("<[^>]+>", " ", raw)).split())


def report_date(text):
    match = re.search(r"\b([A-Za-z]{3,9})\.? (\d{1,2}), (20\d\d)\b", text)
    if not match:
        raise ValueError("未识别官方报告日期")
    name, day, year = match.groups()
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    report = date(int(year), months.index(name[:3].lower())+1, int(day))
    if report > date.today():
        raise ValueError("报告日期在未来")
    return report.isoformat()


def capacity_progress(text, submitted, eligible):
    """只用明确说明同批次及已送电状态的容量，不能拿资格容量代替。"""
    def capacity(phrase):
        values = set()
        phrase = "(?:"+phrase+")"
        amount = r"([\d,]+(?:\.\d+)?)\s*(GW|MW)\b"
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            if not re.search(r"\bBatch Zero\b", sentence, re.I):
                continue
            if re.search(r"\b(?:forecast|expected|projected|could|may|not|by 20\d\d)\b", sentence, re.I):
                continue
            for pattern in (amount+r"(?: of (?:Batch Zero )?(?:large )?(?:load|capacity|demand))? "
                            r"(?:is |are |has been |have been |was |were )(?:already |currently )?"+phrase,
                            phrase+r"\s+(?:a total of )?"+amount):
                for number, unit in re.findall(pattern, sentence, re.I):
                    values.add(float(number.replace(",",""))/(1000 if unit.upper()=="MW" else 1))
        if len(values) == 1 and 0 <= next(iter(values)) <= submitted:
            return values.pop()

    approved = capacity(r"approved for energi[sz]ation|approved to energi[sz]e")
    actual = capacity(r"(?<!to be )energi[sz]ed\b")
    rate = round(100*actual/submitted,2) if actual is not None else None
    missing = [label for label,v in (("获批送电",approved),("实际通电",actual)) if v is None]
    summary = f"Batch Zero 申请 {submitted:g} GW，资格通过 {eligible:g} GW"
    if approved is not None:
        summary += f"，获批送电 {approved:g} GW"
    summary += (f"，已通电 {actual:g} GW，实际通电转化率 {rate:.2f}%" if rate is not None
                else "，实际通电转化率待披露")
    return dict(queue_gw=submitted, approved_gw=approved, energized_gw=actual, energization_rate_pct=rate,
                eligibility_rate_pct=round(100*eligible/submitted,2), summary_note=summary,
                source_error="未核实同批次"+"、".join(missing)+"容量" if missing else None)


def ercot_release(url):
    text = plain(pm.request(url, page=True))
    # 网页的 <title> 会重复标题，正文发布日期须与官方发布链接一致。
    dated = re.search(r"([A-Za-z]{3,9}\.? \d{1,2}, 20\d\d) ERCOT "
                      r"(?:Publishes|Releases|Announces|Updates) [^.]{0,160}?(?:Batch Zero|Large Load)", text, re.I)
    if not dated:
        raise ValueError("未识别大负荷报告日期与标题")
    day = report_date(dated[1])
    if "/release/" + date.fromisoformat(day).strftime("%m%d%Y-") not in url:
        raise ValueError("报告日期与发布链接不符")
    # 同一段必须包含通过数、通过容量、参审数、参审容量与准入语义。
    match = re.search(
        r"([\d,]+)\s*\(totaling ([\d,]+) MW\) of the ([\d,]+)\s*"
        r"\(overall peak demand capacity of ([\d,]+) MW\) proposed large load facilities "
        r"in the Batch Zero process met the criteria", text, re.I)
    if not match:
        raise ValueError("未识别同口径 Batch Zero 资格核验四项数值")
    passed, mw, total, total_mw = [int(n.replace(",", "")) for n in match.groups()]
    if not (0 <= passed <= total and 0 <= mw <= total_mw and total_mw > 0 and total > 0):
        raise ValueError("核验项目或容量超出参审范围")
    return dict(source_url=url, report_date=day, metric="batch_zero_eligible_gw",
                eligible_gw=mw/1000, submitted_gw=total_mw/1000,
                eligible_projects=passed, submitted_projects=total,
                scope="Batch Zero 大负荷资格核验，含非数据中心项目，尚不代表获准送电",
                **capacity_progress(text,total_mw/1000,mw/1000))


def ercot(old):
    errors, links = [], []
    try:
        index = pm.request(RELEASES, page=True)
        for href, body in re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', index, re.I | re.S):
            url = urljoin(RELEASES, html.unescape(href))
            if url.startswith("https://www.ercot.com/news/release/") and TOPIC.search(plain(body)):
                links.append(url)
        if not links:
            raise ValueError("发布索引没有大负荷相关链接")
    except Exception as exc:
        errors.append(f"{RELEASES} {pm.reason(exc)}")
    # 索引按最新在前排列。只比较同一批次同一阶段的读数。
    previous = old.get("source_url") or ERCOT
    for url in dict.fromkeys(links[:1] + [previous]):
        if not url.startswith("https://www.ercot.com/news/release/"):
            continue
        try:
            row = ercot_release(url)
            if errors:
                row["source_error"] = " | ".join(filter(None, errors+[row.get("source_error")]))
            return row
        except Exception as exc:
            errors.append(f"{url} {pm.reason(exc)}")
    raise ValueError(" | ".join(errors))


def pjm():
    text = plain(pm.request(PJM, page=True))
    title = "PJM Kicks Off Annual Process of Vetting Large Load Requests"
    if title not in text or not re.search(r"PJM does not have a load interconnection queue", text, re.I):
        raise ValueError("未核实 PJM 负荷调整申报口径")
    body = text.rsplit(title, 1)[1]
    day = report_date(body[:100])
    count = re.search(r"(\d+) utilities presented their proposals to PJM", body)
    year = re.search(r"(20\d\d) Long-Term Load Forecast", body)
    if not count or not year:
        raise ValueError("未找到申报单位数或预测年度")
    return dict(report_date=day, metric="forecast_submitting_utilities",
                utilities=int(count[1]), forecast_year=int(year[1]),
                scope="无独立负荷并网队列，仅列年度预测调整申报单位，不能换算为项目数或容量")


def collect(old):
    prior = old.get("grids", {})
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {name: pool.submit(pm.observe, fn, prior.get(name, {}), url)
                for name, fn, url in (("ERCOT", lambda: ercot(prior.get("ERCOT", {})), ERCOT),
                                      ("PJM", pjm, PJM))}
        rows = {name: job.result() for name, job in jobs.items()}
    e = rows["ERCOT"]
    if e.get("submitted_gw") and "queue_gw" not in e:
        error = e.get("source_error")
        e.update(capacity_progress("",e["submitted_gw"],e["eligible_gw"]))
        e["source_error"] = " / ".join(filter(None,[error,e["source_error"]]))
    errors = {k:r["source_error"] for k,r in rows.items() if r.get("source_error")}
    current = [k for k,r in rows.items() if r["status"] == "ok"]
    if not current:
        return {**pm.unavailable(old, errors), "grids": rows}
    return dict(grids=rows, fetched_at=pm.timestamp(), stale=False, source_error=errors or None,
                summary_note=e.get("summary_note"), status="ok" if len(current)==2 and not errors else "partial",
                signal_level="normal" if "ERCOT" in current else "elevated")


def main():
    data = pm.read(OUTPUT)
    row = collect(data.get("grid_queue", {}))
    pm.publish(OUTPUT, {**data, "updated_at": pm.timestamp(), "grid_queue": row})
    for name, grid in row["grids"].items():
        print("U4", name, grid)


if __name__ == "__main__":
    main()
