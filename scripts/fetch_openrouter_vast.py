"""抓取 OpenRouter 模型价格、周榜与 Vast.ai 可租 GPU 报价，合并至本地快照。"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from statistics import median
from urllib.error import HTTPError

if __package__:
    from .live_metrics import OUTPUT, fetch_bytes, save_metrics
else:
    from live_metrics import OUTPUT, fetch_bytes, save_metrics


MODELS = "https://openrouter.ai/api/v1/models"
RANKINGS = "https://openrouter.ai/rankings?view=week"
TASKS = "https://openrouter.ai/api/v1/classifications/task"
OFFERS = "https://console.vast.ai/api/v0/bundles/"
AUTHORS = ("OpenAI", "Anthropic", "Google", "DeepSeek", "MiniMax")
GPUS = ("H100_SXM", "H100_PCIE", "H200", "B200")


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def get_json(url, body=None):
    return json.loads(fetch_bytes(url, "application/json", body))


def error_text(exc):
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    return str(exc)[:160] or type(exc).__name__


def price(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number < float("inf") else None


def model_stats(payload):
    rows = payload["data"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("未取得在架模型")
    models = {m["id"]: m["pricing"] for m in rows}
    total = len(models)
    if payload.get("total_count", total) != total or (payload.get("links") or {}).get("next"):
        raise ValueError("模型列表不完整，无法计算全库占比")
    vendors = {name: 0 for name in AUTHORS}
    free = premium = unknown = 0
    for slug, rates in models.items():
        author = slug.partition("/")[0].lower()
        for name in vendors:
            vendors[name] += int(author == name.lower())
        prompt, completion = price(rates.get("prompt")), price(rates.get("completion"))
        # -1 为动态价格，不能算免费。输入单价单位是美元/token。
        unknown += int(prompt is None)
        free += int(prompt == completion == 0 and price(rates.get("request", 0)) == 0)
        premium += int(prompt is not None and prompt >= 2 / 1_000_000)
    if unknown == total:
        raise ValueError("无有效输入单价")
    share = round(100 * premium / total, 2)
    return {
        "total_models": total, "free_models": free, "high_price_models": premium,
        "high_price_pct": share, "unknown_prompt_prices": unknown, "vendor_counts": vendors,
        "signal_level": "normal",
        "summary_note": f"在架 {total} 个，免费 {free} 个；输入价 ≥ $2/百万 tokens 的模型"
                        f" {premium} 个（{share:.2f}%）。动态或缺失输入价 {unknown} 个。",
    }


def weekly_top(page):
    # 从官网公开的结构化榜单提取，不依赖页面样式或私有接口。
    for block in page.split('type="application/ld+json">')[1:]:
        try:
            info = json.loads(block.partition("</script>")[0])
        except ValueError:
            continue
        if not isinstance(info, dict) or info.get("@type") != "ItemList":
            continue
        if "weekly token" not in info.get("name", "").lower():
            continue
        entries = sorted(info["itemListElement"], key=lambda x: int(x["position"]))
        top = [item["name"] for item in entries[:3]]
        if top:
            date = page.partition("Usage data through")[2].partition('dateTime="')[2][:10]
            return {"top_models": top, "ranking_as_of": date or None}
    raise ValueError("周榜未公开可读取的模型排名")


def programming_share(payload):
    # 只接受明确标为 Programming 的整体 token 份额。语言占比和单个模型的份额不可代替。
    rows = payload.get("data", payload)
    if isinstance(rows, dict):
        rows = rows.get("classifications", [])
    for row in rows:
        if str(row.get("name") or row.get("classification")).casefold() == "programming":
            share = price(row.get("token_share"))
            if share is not None and share <= 1:
                return {"programming_share_pct": round(100 * share, 2),
                        "programming_as_of": payload.get("as_of")}
    raise ValueError("未披露 Programming 分类 token 份额")


def openrouter_metrics():
    result = {
        "total_models": None, "free_models": None, "high_price_models": None,
        "high_price_pct": None, "unknown_prompt_prices": None, "vendor_counts": {},
        "top_models": [], "ranking_as_of": None, "programming_share_pct": None,
        "programming_as_of": None, "signal_level": "unknown", "summary_note": "价格结构不可用",
        "sources": [MODELS, RANKINGS, TASKS],
    }
    errors = []
    for name, fetch in (
        ("模型价格", lambda: model_stats(get_json(MODELS))),
        ("模型周榜", lambda: weekly_top(fetch_bytes(RANKINGS, "text/html").decode())),
        ("Programming 份额", lambda: programming_share(get_json(TASKS))),
    ):
        try:
            result.update(fetch())
        except Exception as exc:
            errors.append(f"{name}不可用（{error_text(exc)}）")
    result["error"] = " / ".join(errors) or None
    return result


def gpu_quotes(payload, rented=False):
    """整机和拆卡可出现在同一搜索结果。以物理卡为单位取其最低可得折算报价。"""
    offers = payload["offers"]
    if not isinstance(offers, list) or not offers:
        raise ValueError("未返回报价")
    if (payload.get("truncated") or payload.get("next") or len(offers) >= 1000
            or (payload.get("total_count") or 0) > len(offers)):
        raise ValueError("结果被截断，无法确认完整样本")
    cards = {model: {} for model in GPUS}
    for item in offers:
        model = item["gpu_name"].strip().upper().replace(" ", "_")
        if model not in cards or item.get("rented") is not rented:
            continue
        if item.get("verification") != "verified" and item.get("verified") is not True:
            continue
        if not rented and item.get("rentable") is not True:
            continue
        count, ids = item["num_gpus"], item["gpu_ids"]
        if (not isinstance(ids, list) or not count or len(set(ids)) != len(ids) or len(ids) != count
                or item.get("machine_id") is None or None in ids):
            raise ValueError("缺少可核对的 GPU ID 或卡数")
        total = price(item.get("dph_total"))
        if not rented and not total:
            raise ValueError("缺少有效 dph_total")
        per_gpu = total / count if not rented else 0
        for gpu_id in ids:
            key = (item["machine_id"], gpu_id)
            cards[model][key] = min(per_gpu, cards[model].get(key, per_gpu))
    return cards


def quote_stats(values):
    if not values:
        return {"available_count": 0, "min_dph_usd": None, "median_dph_usd": None,
                "spread_dph_usd": None, "idle_rate_pct": None}
    floor, middle = min(values), median(values)
    return {"available_count": len(values), "min_dph_usd": round(floor, 4),
            "median_dph_usd": round(middle, 4), "spread_dph_usd": round(middle - floor, 4),
            "idle_rate_pct": None}


def h100_level(value):
    if value is None:
        return "unknown"
    return "high" if value < 2 else "elevated" if value <= 2.8 else "normal"


def vast_metrics():
    query = {"type": "on-demand", "limit": 1000, "verified": {"eq": True},
             "gpu_name": {"in": [name.replace("_", " ") for name in GPUS]},
             "disable_bundling": True}
    search = {**query, "rentable": {"eq": True}, "rented": {"eq": False}}
    cards = gpu_quotes(get_json(OFFERS, search))
    if not any(cards.values()):
        raise ValueError("没有符合条件的可租卡")
    stats = {name: quote_stats(list(pool.values())) for name, pool in cards.items()}
    h100 = [v for name in GPUS[:2] for v in cards[name].values()]
    aggregate = dict(quote_stats(h100), total_count=None, rented_count=None, rental_rate_pct=None)
    level = h100_level(median(h100) if h100 else None)
    errors = []
    missing = [name for name, pool in cards.items() if not pool]
    if missing:
        errors.append("无在架报价 · " + ", ".join(missing))
    idle = None
    try:
        rented = gpu_quotes(get_json(OFFERS, {**query, "rented": {"eq": True}}), rented=True)
        # 二次查询可能忽略 rented，或与第一次查询有重叠。禁止用空集合推断全部闲置。
        available_ids = set().union(*cards.values())
        rented_ids = set().union(*rented.values())
        if (available_ids & rented_ids or len(available_ids) != sum(map(len,cards.values()))
                or len(rented_ids) != sum(map(len,rented.values()))):
            raise ValueError("卡号重叠，无法对齐在架与已租样本")
        for name in GPUS:
            if rented[name] and cards[name]:
                stats[name]["idle_rate_pct"] = round(100*len(cards[name])/(len(cards[name])+len(rented[name])), 2)
        if all(rented.values()) and all(cards.values()):
            idle = round(100*len(available_ids)/(len(available_ids)+len(rented_ids)), 2)
        if not h100 or not any(rented[k] for k in GPUS[:2]):
            raise ValueError("未返回可核验的 H100 已租样本")
        busy = sum(len(rented[k]) for k in GPUS[:2])
        total = len(h100)+busy
        aggregate.update(total_count=total, rented_count=busy, idle_rate_pct=round(100*len(h100)/total, 2),
                         rental_rate_pct=round(100*busy/total, 2))
    except Exception as exc:
        errors.append(f"H100 在架总数及租用率不可用（{error_text(exc)}）")
    note = {"normal": "紧缺坚挺", "elevated": "偏松", "high": "过剩或降价预警", "unknown": "暂无报价"}[level]
    return {
        "gpus": stats, "h100": aggregate, "signal_level": level,
        "available_count": sum(map(len, cards.values())), "idle_rate_pct": idle,
        "summary_note": f"H100 {note}。按需挂牌价按 GPU ID 去重，每张卡采用最低折算时价。",
        "error": " / ".join(errors) or None, "source_error": " / ".join(errors) or None, "source": OFFERS,
    }


def collect(fetch):
    try:
        result = fetch()
    except Exception as exc:
        result = {"signal_level": "unknown", "summary_note": "暂时无法获取数据",
                  "error": error_text(exc)}
    result["updated_at"] = timestamp()
    if fetch is vast_metrics:
        result["source_error"] = result.get("error")
    return result


def main():
    if __package__:
        from .run_all_collectors import archive, midstream_point, observed_point, read
    else:
        from run_all_collectors import archive, midstream_point, observed_point, read
    updates = {}
    if "--vast-only" in sys.argv:
        vast = collect(vast_metrics)
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            router, vast = pool.map(collect, (openrouter_metrics, vast_metrics))
        updates["openrouter"] = router
    try:
        metric, values = midstream_point("vast_ai", vast)
    except ValueError as exc:
        previous = read(OUTPUT).get("vast_ai", {}) if OUTPUT.exists() else {}
        updates["vast_ai"] = dict(previous, stale=True, error=str(exc), source_error=str(exc))
        save_metrics(OUTPUT, timestamp(), **updates)
        print("M3 不可用，保留历史快照", exc)
        return
    snapshot = save_metrics(OUTPUT, timestamp(), **updates, vast_ai=vast)
    archive({metric:observed_point(vast["updated_at"], values, vast)}, OUTPUT.parent)
    print(f"{OUTPUT}  {snapshot['updated_at']}  保留状态页 {len(snapshot['status_pages'])} 家")
    for key, metrics in dict(updates, vast_ai=vast).items():
        title = "OpenRouter" if key == "openrouter" else "Vast.ai"
        print(f"\n{title} [{metrics['signal_level']}]  {metrics['summary_note']}")
        if title == "OpenRouter":
            print("厂商在架数", metrics.get("vendor_counts"))
            print("周榜", metrics.get("ranking_as_of"), metrics.get("top_models"))
            print("Programming 份额 (%)", metrics.get("programming_share_pct"))
        else:
            print("型号             可租卡数   最低价    中位数    价差  (USD/GPU·小时)")
            for key, row in {**metrics.get("gpus", {}), "H100 合并": metrics.get("h100", {})}.items():
                print(f"{key:<14}", *(str(row.get(k) if row.get(k) is not None else '—').rjust(8)
                      for k in ("available_count", "min_dph_usd", "median_dph_usd", "spread_dph_usd")))
            print("共计可租卡", metrics.get("available_count"), "空闲率 (%)", metrics.get("idle_rate_pct"))
            print("H100", metrics["h100"])
        if metrics.get("error"):
            print("提示", metrics["error"])


if __name__ == "__main__":
    main()
