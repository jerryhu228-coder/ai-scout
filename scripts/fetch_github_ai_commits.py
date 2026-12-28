"""D7 · 公开 PR 的作者与提交说明分开检索。仅归档成功的查询。"""
import json
from datetime import datetime, timedelta
from urllib.parse import urlencode

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://api.github.com/search/"


def search(endpoint, query_text, first, end):
    address = search_url(endpoint, query_text, first, 7)
    data = json.loads(bm.pm.fetch_bytes(address, "application/vnd.github+json"))
    bm.check(bm.count(data.get("total_count")), data.get("message") or "GitHub 缺少计数")
    bm.check(data.get("incomplete_results") is False, "GitHub 检索结果不完整")
    return dict(count=data["total_count"], incomplete_results=False,
                window_start=first.isoformat().replace("+00:00","Z"), window_end=end)


def search_url(endpoint, query_text, first, days):
    until = first+timedelta(days=days)-timedelta(seconds=1)
    period = (first.isoformat()+".."+until.isoformat()).replace("+00:00","Z")
    return URL+endpoint+"?"+urlencode({"q":query_text+period, "per_page":1})


def fetch(old, stamp):
    end = datetime.fromisoformat(stamp)
    first = end-timedelta(days=7)
    start = first.isoformat().replace("+00:00","Z")
    queries = {
        "copilot_pr": ("issues", "is:pr is:public author:app/copilot-swe-agent created:"),
        "devin_pr": ("issues", "is:pr is:public author:app/devin-ai-integration created:"),
        "claude_commits": ("commits", '"Co-Authored-By: Claude" is:public committer-date:'),
    }
    results, errors, stopped = {}, {}, None
    for key, (endpoint, q) in queries.items():
        url = search_url(endpoint, q, first, 7)
        saved = old.get("searches",{}).get(key,{})
        if stopped:
            row = bm.pm.unavailable(saved, stopped, url)
        else:
            try:
                row = dict(search(endpoint,q,first,stamp), status="ok", stale=False,
                           source_error=None, source_url=url, fetched_at=stamp)
            except Exception as exc:
                row = bm.pm.unavailable(saved, bm.pm.reason(exc), url)
                if bm.stop_source(exc):
                    stopped = "停止同源查询 · "+row["source_error"]
        if row["status"] != "ok":
            errors[key] = row["source_error"]
        results[key] = row
    bm.check(len(errors) < len(queries), str(errors))
    pr = None if "copilot_pr" in errors or "devin_pr" in errors else sum(results[k]["count"] for k in bm.SEARCHES[:2])
    if pr is not None:
        value, note = f"{pr:,} PR", "Copilot + Devin"
    else:
        key = next(k for k in bm.SEARCHES if k not in errors)
        note = {"copilot_pr":"Copilot PR","devin_pr":"Devin PR","claude_commits":"Claude 提交"}[key]
        value = f"{results[key]['count']:,} "+("提交" if key=="claude_commits" else "PR")
    # 只比较相邻本地自然日，滚动窗口净变化不等于当天新建量。
    yesterday = (end.astimezone().date()-timedelta(days=1)).isoformat()
    prior = bm.pm.read(bm.pm.OUTPUT_DIR/"history_snapshots.json").get(yesterday, {}).get("D7", {}).get("total_pr")
    delta = pr-prior if pr is not None and bm.count(prior) else None
    return dict(window_start=start, window_end=stamp, searches=results, total_pr=pr, rolling_pr_change_1d=delta,
                status="partial" if errors else "ok", source_error=errors or None,
                value=value, summary_note="近 7 天 · "+note)


if __name__ == "__main__":
    bm.collect_daily("D7", URL, fetch)
