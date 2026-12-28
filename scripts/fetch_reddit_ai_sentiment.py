"""M9 · 每日采样热帖，按帖子 ID 去重。只存计数，不存作者及正文。"""
import json
import re
from html import unescape
from xml.etree import ElementTree
from urllib.error import HTTPError

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

BASE = "https://www.reddit.com/r/"
GROUPS = ("ClaudeAI", "OpenAI", "cursor")
UA = "script:ai-scout.community-trends:v1.0 (daily aggregate research; Python urllib)"
LIMIT = re.compile(r"\b(?:(?:rate[ -]?)?limits?|rate[ -]?limited|usage[ -]?caps?|throttl(?:e[ds]?|ing)|out of (?:credits|quota))\b", re.I)
CANCEL = re.compile(r"\b(?:cancel(?:s|le?d|ed|l?ing|lations?)?|unsubscrib(?:e[ds]?|ing)|downgrad(?:e[ds]?|ing)|switching)\b", re.I)


def posts(group):
    root = BASE+group+"/hot"
    url = root+".json?limit=100&raw_json=1"
    try:
        data = json.loads(bm.pm.fetch_bytes(url, "application/json", user_agent=UA))
        rows = [p["data"] for p in data["data"]["children"] if p.get("kind") == "t3"]
        bm.check(rows, "未返回热帖")
        return url, [(r["id"], r["title"]+" "+(r.get("selftext") or "")) for r in rows
                     if not r.get("stickied") and not r.get("promoted")], None
    except (HTTPError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, HTTPError) and exc.code not in (403, 404):
            raise
        reason = bm.pm.reason(exc)
    # 公开 JSON 不可用时只尝试一次 Atom，限流和超时不补查。
    url = BASE+group+"/.rss?limit=100"
    try:
        feed = ElementTree.fromstring(bm.pm.fetch_bytes(url, "application/atom+xml", user_agent=UA))
        rows = []
        for entry in feed.findall("{*}entry"):
            text = entry.findtext("{*}content", "")
            body = re.sub(r"<[^>]+>", " ", text.split("<!-- SC_ON -->")[-1].split("<!-- SC_OFF -->")[0])
            rows.append((entry.findtext("{*}id","").removeprefix("t3_"),
                         entry.findtext("{*}title","")+" "+unescape(body)))
        return url, rows, reason
    except Exception as exc:
        exc.add_note("JSON: "+reason)
        raise


def fetch(old, stamp):
    groups, seen, errors = {}, set(), {}
    fields = ("post_count","limit_count","cancel_count","overlap_count")
    for group in GROUPS:
        try:
            url, rows, fallback = posts(group)
            counts = dict.fromkeys(fields, 0)
            for post_id, text in rows:
                if not post_id or post_id in seen or not text.strip():
                    continue
                seen.add(post_id)
                limit, cancel = bool(LIMIT.search(text)), bool(CANCEL.search(text))
                counts["post_count"] += 1
                counts["limit_count"] += limit
                counts["cancel_count"] += cancel
                counts["overlap_count"] += limit and cancel
            bm.check(counts["post_count"], "未取得有效热帖")
            groups[group] = dict(counts, source_url=url, source_error=fallback)
            if fallback:
                errors[group] = fallback+"，已使用 RSS"
        except Exception as exc:
            errors[group] = " / ".join([*getattr(exc, "__notes__", []), bm.pm.reason(exc)])
            if bm.stop_source(exc):
                break
    bm.check(groups, str(errors))
    totals = {k:sum(r[k] for r in groups.values()) for k in fields}
    limit, cancel = totals["limit_count"], totals["cancel_count"]
    ratio = round(limit/cancel, 4) if cancel else None
    return dict(totals, communities=groups, limit_cancel_ratio=ratio,
                status="partial" if errors else "ok", source_error=errors or None,
                value=f"{limit} / {cancel} 帖",
                summary_note=f"限流 / 退订 · 比值 {ratio if cancel else '无分母'} · {len(groups)}/3 个社区")


if __name__ == "__main__":
    bm.collect_daily("M9", BASE, fetch)
