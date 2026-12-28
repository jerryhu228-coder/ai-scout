"""新指标共用的公开请求、单来源降级与原子发布。"""

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .live_metrics import OUTPUT_DIR, fetch_bytes
else:
    from live_metrics import OUTPUT_DIR, fetch_bytes


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def request(url, *, page=False):
    raw = fetch_bytes(url, "text/html" if page else "application/json")
    if raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    return raw.decode("utf-8-sig") if page else json.loads(raw)


def read(path):
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 不是 JSON 对象，保留原件")
    return data


def publish(path, data):
    raw = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        f.write(raw + "\n")
    Path(f.name).replace(path)


def reason(exc):
    return f"{type(exc).__name__}: {exc}"[:260]


def unavailable(old, error, url=None):
    saved = bool(old.get("fetched_at"))
    return {**old, "source_url": old.get("source_url", url), "status": "unavailable",
            "stale": saved, "source_error": error}


def observe(fetch, old, url):
    try:
        new = fetch()
        if new.get("report_date", "") < old.get("report_date", ""):
            raise ValueError("报告日期早于已保存快照")
        return {"status": "ok", "source_error": None, "source_url": url, **new,
                "stale": False, "fetched_at": timestamp()}
    except Exception as exc:
        return unavailable(old, reason(exc), url)


def prior_days(metric):
    history = read(OUTPUT_DIR / "history_snapshots.json")
    today = datetime.now().date().isoformat()
    for day in sorted(history, reverse=True):
        if day < today and metric in history[day]:
            yield day, history[day][metric]
