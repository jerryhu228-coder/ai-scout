"""M5 在招职位去重，M6 同模型、同计费单位比较。仅用公开招聘页和模型目录。"""

import html
import math
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from statistics import median
from time import monotonic
from urllib.parse import urlencode

if __package__:
    from . import pulse_metrics as pm
else:
    import pulse_metrics as pm

OUTPUT = pm.OUTPUT_DIR / "hyperscaler_metrics.json"
KEYWORDS = ("Data Center Electrical", "Data Center Cooling", "Data Center Construction", "Critical Environment")
SITES = {
    "AWS": "https://www.amazon.jobs/en/search.json",
    "Microsoft": "https://gcsservices.careers.microsoft.com/search/api/v1/search",
    "Google": "https://www.google.com/about/careers/applications/jobs/results/",
    "Meta": "https://www.metacareers.com/jobs",
    "CoreWeave": "https://boards-api.greenhouse.io/v1/boards/coreweave/jobs",
}
MS_NEW = "https://apply.careers.microsoft.com/api/pcsx/search"
MODELS = "https://openrouter.ai/api/v1/models"
BASKET = {
    "OpenAI": "openai/gpt-6.3-astra",
    "Anthropic": "anthropic/claude-opus-5.6",
    "Google": "google/gemini-helium",
    "DeepSeek": "deepseek/deepseek-v4-pro",
}


def infrastructure(title):
    # 检索命中可能只在 JD 提及关键词，最终只看岗位标题，兼容词序及英式拼写。
    if re.search(r"\b(?:accountant|accounting|financial|finance|recruiter|training|talent|human resources)\b",
                 title, re.I):
        return False
    return bool(re.search(r"\bcritical environments?\b", title, re.I) or (
        re.search(r"\b(?:data\s*cent(?:er|re)s?|DC|DCEO)\b", title, re.I) and
        re.search(r"\b(?:electrical|electrician|cooling|HVAC|mechanical|construction|commissioning|critical facilities)\b",
                  title, re.I)))


def search_page(vendor, base, term, offset, page):
    if vendor == "AWS":
        params = dict(base_query=f'"{term}"', offset=offset, result_limit=100)
    elif base == MS_NEW:
        params = dict(domain="microsoft.com", query=f'"{term}"', start=offset)
    elif vendor == "Microsoft":
        params = dict(q=term, pg=page, pgSz=50)
    else:
        params = dict(q=f'"{term}"', page=page)
    url = base + "?" + urlencode(params)
    if vendor in ("Google", "Meta"):
        raw = pm.request(url, page=True)
        # 仅接受服务端返回的可见岗位和可核对的结果总数，登录页/空壳不按零处理。
        jobs = []
        raw = re.sub(r"<(script|style)\b.*?</\1>", " ", raw, flags=re.S | re.I)
        for block in re.split(r"(?=<h[23]\b)", raw, flags=re.I):
            uid = re.search(r'href="[^"]*?jobs/(?:results/)?(\d+)(?:-([\w-]+))?', block)
            title = re.match(r"<h[23]\b[^>]*>(.*?)</h[23]>", block, re.I | re.S)
            if uid and title:
                label = html.unescape(re.sub("<[^>]+>", "", title[1])).strip()
                if vendor == "Google" and uid[2]:
                    # Google 的详情链接以职位编号和职位名组成，卡内可能还有任职要求等小标题。
                    label = uid[2].replace("-", " ")
                if not label or re.search(r"(?:qualifications|responsibilities|about the job)", label, re.I):
                    raise ValueError(f"{url} 未能核实岗位标题 {uid[0][:70]} {label[:35]}")
                jobs.append((uid[1], label))
        text = " ".join(html.unescape(re.sub("<[^>]+>", " ", raw)).split())
        total = re.search(r"([\d,]+) (?:jobs?|results?) (?:matched|found)", text, re.I)
        if not total:
            total = re.search(r"\bof ([\d,]+) (?:jobs?|results?)\b", text, re.I)
        if not total or not jobs:
            raise ValueError(f"{url} 职位与编号匹配 {len(jobs)} 条，结果总数"
                             f"{total[1] if total else '未披露'}，无法核验完整列表")
        return url, int(total[1].replace(",", "")), jobs
    data = pm.request(url)
    if vendor == "AWS":
        total, items = data["hits"], data["jobs"]
    elif base == MS_NEW:
        result = data["data"]
        total, items = result["count"], result["positions"]
    else:
        result = data.get("operationResult", data)
        result_list = result.get("result", result)
        total, items = result.get("totalJobs", result_list.get("totalJobs")), result_list["jobs"]
    rows = []
    for row in items:
        uid = row.get("id_icims") or row.get("jobId") or row.get("id")
        title = row.get("title") or row.get("name")
        if not uid or not title:
            raise ValueError(f"{url} 缺少职位编号或标题")
        rows.append((str(uid), html.unescape(title)))
    if type(total) is not int or total < 0 or bool(total) != bool(rows):
        raise ValueError(f"{url} 返回总数与岗位列表不符")
    return url, total, rows


def keyword_results(vendor, base, term, deadline):
    # 翻页期间排名可能变化。只在总数与唯一编号不一致时再核一次，绝不拼接两轮结果。
    for attempt in range(2):
        jobs, offset = {}, 0
        for page in range(1, 11):
            if monotonic() >= deadline:
                raise TimeoutError(f"{vendor} {term} 翻页超过时限")
            url, total, batch = search_page(vendor, base, term, offset, page)
            if page == 1:
                expected, first_url = total, url
            before = len(jobs)
            jobs.update(batch)
            offset += len(batch)
            if offset >= total or len(jobs) == before:
                break
        if len(jobs) == expected == total:
            return first_url, jobs
        if offset < total:
            break
    raise ValueError(f"{term} 返回 {len(jobs)}/{expected} 个不同编号，无法核验完整列表")


def search_vendor(vendor, base, deadline):
    matches, hits, urls = {}, {}, {}
    for term in KEYWORDS:
        urls[term], rows = keyword_results(vendor, base, term, deadline)
        hits[term] = len(rows)
        matches.update({uid: title for uid, title in rows.items() if infrastructure(title)})
    return dict(count=len(matches), keyword_hits=hits, searches=urls, positions=matches,
                source_url=base, method="按招聘编号去重并筛选基建岗标题")


def jobs_for(name):
    if name == "CoreWeave":
        jobs = pm.request(SITES[name])["jobs"]
        if not jobs:
            raise ValueError("Greenhouse 岗位列表为空")
        positions = {str(r["id"]): r["title"] for r in jobs if infrastructure(r["title"])}
        return dict(count=len(positions), positions=positions, method="Greenhouse 全量标题筛选")
    deadline = monotonic() + 210
    try:
        return search_vendor(name, SITES[name], deadline)
    except Exception as exc:
        if name != "Microsoft":
            raise
        first = pm.reason(exc)
    try:
        row = search_vendor(name, MS_NEW, deadline)
        return dict(row, source_error=f"原微软接口 {first}，已切换微软招聘站")
    except Exception as exc:
        raise ValueError(f"原接口 {first} / 微软招聘站 {pm.reason(exc)}") from exc


def hiring(old):
    with ThreadPoolExecutor(max_workers=len(SITES)) as pool:
        tasks = {k: pool.submit(pm.observe, lambda name=k: jobs_for(name),
                                old.get("vendors", {}).get(k, {}), url) for k, url in SITES.items()}
        vendors = {k: job.result() for k, job in tasks.items()}
    errors = {k: v["source_error"] for k, v in vendors.items() if v.get("source_error")}
    counts = {k: v["count"] for k, v in vendors.items() if k != "CoreWeave" and v["status"] == "ok"}
    if not counts:
        return {**pm.unavailable(old, errors), "vendors": vendors}
    total = sum(counts.values())
    base_day, prior = next(pm.prior_days("M5"), (None, {}))
    same = counts.keys() == prior.get("counts", {}).keys()
    diff = total - prior["total_jobs"] if same else None
    delta = round(100 * diff / prior["total_jobs"], 2) if same and prior["total_jobs"] else None
    return dict(vendors=vendors, counts=counts, total_jobs=total, previous_day=base_day,
                change=diff, change_pct=delta, coverage_changed=bool(prior and not same),
                status="ok" if len(counts) == 4 else "partial", fetched_at=pm.timestamp(), stale=False,
                source_error=errors or None, signal_level="elevated" if len(counts) < 4 or (diff or 0) < 0 else "normal")


def unit_price(raw):
    try:
        value = float(Decimal(str(raw))*1000000)
        if math.isfinite(value) and value >= 0:
            return value
    except (ValueError, ArithmeticError):
        pass
    return None


def prices(quotes):
    payload = pm.request(MODELS)
    models = {m["id"]:m for m in payload["data"]}
    if (not models or len(models) != len(payload["data"]) or payload.get("total_count",len(models)) != len(models)
            or (payload.get("links") or {}).get("next")):
        raise ValueError("模型目录为空、重复或分页不完整")
    free = 0
    for slug, model in models.items():
        price = model.get("pricing") or {}
        pin, pout = unit_price(price.get("prompt")), unit_price(price.get("completion"))
        if pin == pout == 0 and unit_price(price.get("request", 0)) == 0:
            free += 1
        if slug in BASKET.values() and None not in (pin, pout):
            quotes[slug] = dict(name=model.get("name") or slug, input_usd=pin, output_usd=pout)
    missing = set(BASKET.values()) - quotes.keys()
    if missing:
        raise ValueError("固定样本缺失或动态计价 " + ", ".join(sorted(missing)))
    quotes = {k: quotes[k] for k in BASKET.values()}
    inputs = [r["input_usd"] for r in quotes.values()]
    outputs = [r["output_usd"] for r in quotes.values()]
    base_day, prior = next(pm.prior_days("M6"), (None, {}))
    previous = prior.get("prices", {})
    changes = {}
    for slug, row in quotes.items():
        if slug in previous:
            changes[slug] = {k:round(row[k]-previous[slug][k], 8) for k in ("input_usd","output_usd")}
    up = sum(v > 0 for diff in changes.values() for v in diff.values())
    down = sum(v < 0 for diff in changes.values() for v in diff.values())
    direction = None if not changes else "有涨有降" if up and down else "降价" if down else "涨价" if up else "持平"
    return dict(prices=quotes, input_mean_usd=round(sum(inputs)/len(inputs),8),
                output_mean_usd=round(sum(outputs)/len(outputs),8),
                input_median_usd=round(median(inputs),8), output_median_usd=round(median(outputs),8),
                total_models=len(models), free_models=free, free_pct=round(100*free/len(models), 2),
                free_change=free-prior["free_models"] if "free_models" in prior else None,
                previous_day=base_day, changes=changes, direction=direction,
                changed_models=sum(any(diff.values()) for diff in changes.values()) if changes else None,
                price_cuts=down if changes else None, price_hikes=up if changes else None,
                signal_level="elevated" if down else "normal")


def pricing_snapshot(old):
    # 单个型号下架时单列本轮有效报价，均价、调价数及日归档仍只使用完整固定样本。
    available = {}
    result = pm.observe(lambda: prices(available), old, MODELS)
    if result["status"] != "ok" and available:
        result["partial_quotes"] = {"fetched_at": pm.timestamp(), "prices": available}
    return result


def main():
    data = pm.read(OUTPUT)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pricing = pool.submit(pricing_snapshot, data.get("api_pricing", {}))
        data["hiring"] = hiring(data.get("hiring", {}))
        data["api_pricing"] = pricing.result()
    data["updated_at"] = pm.timestamp()
    pm.publish(OUTPUT, data)
    for key in ("hiring","api_pricing"):
        row = data[key]
        print(key, row["status"], row.get("total_jobs", row.get("input_mean_usd")), row["source_error"])


if __name__ == "__main__":
    main()
