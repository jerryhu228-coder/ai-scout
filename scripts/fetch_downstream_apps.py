"""美区畅销榜与 VS Code 插件。两个完整样本分别发布，失败不补零。"""

import gzip
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

if __package__:
    from .live_metrics import OUTPUT_DIR, fetch_bytes
    from .fetch_downstream_alt import refresh, timestamp
else:
    from live_metrics import OUTPUT_DIR, fetch_bytes
    from fetch_downstream_alt import refresh, timestamp


OUTPUT = OUTPUT_DIR / "downstream_metrics.json"
APPLE = "https://itunes.apple.com/us/rss/topgrossingapplications/limit=100/json"
GALLERY = "https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery"
# 按美区 Apple ID 匹配，避免同名套壳应用、标题换季或营销词误计。
APPS = {
    "6448311069": "ChatGPT", "6473753684": "Claude", "1668000334": "Perplexity",
    "6670324846": "Grok", "6446376937": "niji・journey (Midjourney)",
    "1671705818": "Character.AI", "1640745955": "Poe", "6480136315": "Suno",
    "1500855883": "CapCut", "6477489729": "Google Gemini",
}
PLUGINS = {
    "GitHub.copilot": "GitHub Copilot", "saoudrizwan.claude-dev": "Cline",
    "RooVeterinaryInc.roo-cline": "Roo Code", "Continue.continue": "Continue",
    "Codeium.codeium": "Windsurf (Codeium)",
}


def app_store():
    raw = fetch_bytes(APPLE, "application/json")
    feed = json.loads(gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw)["feed"]
    updated = datetime.fromisoformat(feed["updated"]["label"].replace("Z", "+00:00"))
    age = datetime.now(timezone.utc) - updated
    if not -timedelta(hours=1) <= age <= timedelta(days=2):
        raise ValueError(f"榜单时间异常 {updated.isoformat()}")
    entries = feed["entry"]
    ids = [str(row["id"]["attributes"]["im:id"]) for row in entries]
    if len(ids) != 100 or len(set(ids)) != 100 or not all(i.isdecimal() for i in ids):
        raise ValueError("美区畅销榜缺项或重复，需 100 个不同应用")
    ranked = [{"rank": rank, "app_id": key, "name": APPS[key], "title": row["im:name"]["label"]}
              for rank, (key, row) in enumerate(zip(ids, entries), 1) if key in APPS]
    return dict(source="Apple iTunes RSS", source_url=APPLE, feed_updated_at=updated.isoformat(),
                end_date=updated.date().isoformat(), sample=APPS, apps=ranked,
                seats=len(ranked), best_rank=ranked[0]["rank"] if ranked else None,
                signal_level="normal" if ranked else "elevated")


def vscode():
    # 7 = ExtensionName，256 = IncludeStatistics。只用 install，不混入 update 或下载次数。
    criteria = [{"filterType": 7, "value": key} for key in PLUGINS]
    body = {"filters": [{"criteria": criteria, "pageNumber": 1, "pageSize": len(PLUGINS)}],
            "flags": 256}
    raw = fetch_bytes(GALLERY, "application/json;api-version=3.0-preview.1", body)
    found = {}
    for result in json.loads(raw)["results"]:
        for ext in result["extensions"]:
            key = ext["publisher"]["publisherName"] + "." + ext["extensionName"]
            found[key.lower()] = {s["statisticName"]: s["value"] for s in ext["statistics"]}
    plugins = {}
    for key, name in PLUGINS.items():
        stats = found.get(key.lower(), {})
        installs, rating = stats.get("install"), stats.get("averagerating")
        if (type(installs) not in (float, int) or installs < 0 or int(installs) != installs or
                type(rating) not in (float, int) or not 0 <= rating <= 5):
            raise ValueError(f"{key} 缺少有效的安装量或评分")
        plugins[key] = dict(name=name, installs=int(installs), rating=rating)
    return dict(source="VS Code Marketplace", source_url=GALLERY, plugins=plugins,
                end_date=timestamp()[:10], total_installs=sum(p["installs"] for p in plugins.values()),
                signal_level="normal")


def main():
    data = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {key: pool.submit(refresh, data.get(key, {}), fetch)
                for key, fetch in (("app_store", app_store), ("vscode", vscode))}
        for key, job in jobs.items():
            data[key] = job.result()
    data["updated_at"] = timestamp()
    OUTPUT.parent.mkdir(exist_ok=True)
    temp = OUTPUT.with_suffix(".apps.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)
    for key in jobs:
        item = data[key]
        print(key, item.get("error") or "OK", item.get("seats", item.get("total_installs", "暂无快照")))


if __name__ == "__main__":
    main()
