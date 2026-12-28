"""抓取模型厂商状态页。直接运行一次，更新 output/live_metrics.json。"""

import json
from datetime import datetime, timedelta, timezone
from http.client import HTTPException

if __package__:
    from .live_metrics import OUTPUT, fetch_bytes, save_metrics
else:
    from live_metrics import OUTPUT, fetch_bytes, save_metrics

VENDORS = {
    "OpenAI": "https://status.openai.com/api/v2",
    "Anthropic": "https://status.anthropic.com/api/v2",
}
OPENAI_HISTORY = "https://status.openai.com/history"
KEYWORDS = (
    "rate limit", "degraded", "latency", "capacity", "overload", "elevated error",
    "outage", "timeout", "502", "503", "429",
)
REQUEST_ERRORS = (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError)


def fetch_json(url):
    return json.loads(fetch_bytes(url, "application/json"))


def created_at(event):
    stamp = datetime.fromisoformat(event["created_at"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("事件时间缺少时区")
    return stamp.astimezone(timezone.utc)


def load_hit(event):
    fields = ("name", "title", "body", "content", "description", "message")
    parts = [event, *(event.get("incident_updates") or [])]
    text = "\n".join(str(part.get(k) or "") for part in parts for k in fields).casefold()
    return any(keyword in text for keyword in KEYWORDS)


def openai_archive():
    """只解码官网历史页的内嵌 JSON，不执行网页脚本。"""
    page = fetch_bytes(OPENAI_HISTORY, "text/html").decode("utf-8")
    decoder = json.JSONDecoder()
    chunks = []
    for part in page.split("self.__next_f.push(")[1:]:
        block, _ = decoder.raw_decode(part)
        if len(block) >= 2 and block[0] == 1 and isinstance(block[1], str):
            chunks.append(block[1])
    content = "".join(chunks)
    start = '{"affected_components":'
    index = content.find(start)
    events = {}
    while index >= 0:
        item, _ = decoder.raw_decode(content, index)
        index = content.find(start, index + len(start))
        if "published_at" not in item or "updates" not in item:
            continue
        if item.get("type") in ("maintenance", "scheduled_maintenance", "notice"):
            continue
        event = {
            "id": item["id"], "name": item["name"], "created_at": item["published_at"],
            "incident_updates": [{"body": u["message_string"]} for u in item["updates"]],
        }
        events[event["id"]] = (created_at(event), event)
    return events


def history(base, now):
    """按 ID 去重。OpenAI 的公开接口只返回最近 25 条，缺口用官方历史页补齐。"""
    url = f"{base}/incidents.json"
    batch = fetch_json(url)["incidents"]
    if not isinstance(batch, list):
        raise ValueError("incidents 不是数组")
    events = {e["id"]: (created_at(e), e) for e in batch}
    cutoff = now - timedelta(days=30)
    added = 0
    error = None
    warning = None
    if events and min(t for t, _ in events.values()) > cutoff:
        try:
            if base == VENDORS["OpenAI"]:
                older = openai_archive()
                if not events.keys() & older.keys():
                    raise ValueError("官网历史与 API 没有可核对的共同事件")
            else:
                older = {e["id"]: (created_at(e), e)
                         for e in fetch_json(f"{url}?page=2")["incidents"]}
            for uid, (timestamp, event) in older.items():
                if uid not in events:
                    added += int(cutoff <= timestamp <= now)
                    events[uid] = (timestamp, event)
        except REQUEST_ERRORS as exc:
            error = f"history: {exc}"
        if min(t for t, _ in events.values()) > cutoff:
            warning = "未覆盖完整 30 天，事件与命中数仅为下限"
    return list(events.values()), added, warning, error


def statistics(events, now):
    start7 = now - timedelta(days=7)
    start30 = now - timedelta(days=30)
    recent = sorted(((t, e) for t, e in events if t <= now), key=lambda item: item[0], reverse=True)
    month = [(t, load_hit(e)) for t, e in recent if t >= start30]
    hits7 = sum(hit for t, hit in month if t >= start7)
    latest = None
    if recent:
        timestamp, event = recent[0]
        latest = {"title": event.get("name") or event["title"], "date": timestamp.date().isoformat()}
    return {
        "incidents_7d": sum(t >= start7 for t, _ in month),
        "incidents_30d": len(month),
        "api_load_hits_7d": hits7,
        "api_load_hits_30d": sum(hit for _, hit in month),
        "latest_incident": latest,
        "signal_level": "high" if hits7 >= 3 else "elevated" if hits7 else "normal",
        "oldest_fetched_at": recent[-1][0].isoformat() if recent else None,
    }


def snapshot(vendor, base, now):
    # 两个请求独立处理。无法获取的计数为 null，避免错误显示绿灯。
    result = {
        "vendor": vendor, "current_status": None,
        "incidents_7d": None, "incidents_30d": None,
        "api_load_hits_7d": None, "api_load_hits_30d": None,
        "latest_incident": None, "signal_level": "unknown",
        "oldest_fetched_at": None, "history_added_30d": None,
        "coverage_warning": None, "error": None,
    }
    errors = []
    try:
        status = fetch_json(f"{base}/summary.json")["status"]
        if not status["indicator"] or not status["description"]:
            raise ValueError("缺少整体状态")
        result["current_status"] = {k: status[k] for k in ("indicator", "description")}
    except REQUEST_ERRORS as exc:
        errors.append(f"summary: {exc}")
    try:
        events, added, warning, error = history(base, now)
        result.update(statistics(events, now))
        result["history_added_30d"] = added
        result["coverage_warning"] = warning
        if error:
            errors.append(error)
    except REQUEST_ERRORS as exc:
        errors.append(f"incidents: {exc}")
    result["error"] = " | ".join(errors) or None
    return result


def main():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    pages = [snapshot(name, base, now) for name, base in VENDORS.items()]
    data = save_metrics(OUTPUT, now.isoformat().replace("+00:00", "Z"), status_pages=pages)
    print(f"{OUTPUT}   {data['updated_at']}")
    print("厂商          7天事件  30天事件  7天命中  30天命中  负载预警  当前状态")
    for item in data["status_pages"]:
        status = item["current_status"] or {}
        values = [item[k] for k in ("incidents_7d", "incidents_30d", "api_load_hits_7d", "api_load_hits_30d")]
        counts = "".join(f"{n if n is not None else '—':>9}" for n in values)
        print(f"{item['vendor']:<11}{counts}  {item['signal_level']:<9} "
              f"{status.get('indicator', '—')} / {status.get('description', '—')}")
    print(OUTPUT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
