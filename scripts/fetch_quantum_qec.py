"""D13 · quant-ph 量子纠错，按首次提交时间（UTC）去重计数。"""
from datetime import date, datetime, timedelta
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
import re
import time

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://export.arxiv.org/api/query"
QUERY = 'cat:quant-ph AND (all:"error correction" OR all:"logical qubit" OR all:"fault-tolerant")'
ATOM = "{http://www.w3.org/2005/Atom}"
AGENT = "AI-Scout/1.0 (quant-ph monthly research monitor; Python urllib)"
PAGE_SIZE = 500


def request_page(url):
    for attempt in range(3):
        try:
            raw = bm.pm.fetch_bytes(url, "application/atom+xml", user_agent=AGENT, timeout=30)
            return ET.fromstring(raw)
        except (URLError, TimeoutError, ConnectionError, IncompleteRead, ET.ParseError) as exc:
            if attempt == 2 or (isinstance(exc, HTTPError) and exc.code not in (408, 429, 500, 502, 503, 504)):
                raise
            delay = 4 * (2 ** attempt)
            if isinstance(exc, HTTPError):
                retry = (exc.headers or {}).get("Retry-After", "")
                if retry.isdigit():
                    delay = max(delay, int(retry))
            time.sleep(delay)


def fetch(old, stamp):
    today = date.fromisoformat(stamp[:10])
    months = bm.months(stamp[:7],6)
    start = months[0].replace("-","")+"010000"
    end = today.strftime("%Y%m%d2359")
    params = dict(search_query=f"{QUERY} AND submittedDate:[{start} TO {end}]",
                  sortBy="submittedDate", sortOrder="descending", max_results=PAGE_SIZE)
    records, total, offset = {}, None, 0
    while total is None or offset < total:
        if offset:
            time.sleep(3.1)
        url = URL+"?"+urlencode(dict(params,start=offset))
        root = request_page(url)
        found = int(root.findtext("{*}totalResults"))
        if total is None:
            total = found
        entries = root.findall(ATOM+"entry")
        bm.check(total == found and entries, "arXiv 检索为空或跨页总数变化")
        for entry in entries:
            link = entry.findtext(ATOM+"id").replace("http://arxiv.org/", "https://arxiv.org/", 1)
            title = " ".join(entry.findtext(ATOM+"title").split())
            published = entry.findtext(ATOM+"published")
            day = datetime.fromisoformat(published).date()
            bm.check(title and link.startswith("https://arxiv.org/abs/") and day<=today and published[:7] in months,
                     "arXiv 标题、链接或日期异常")
            paper_id = re.sub(r"v\d+$", "", link)
            records[paper_id] = dict(title=title,published=published,url=link)
        offset += len(entries)
        bm.check(len(records) == offset, "arXiv 跨页出现重复论文")
    bm.check(len(records)==total and total>=5, "arXiv 检索未覆盖完整时间窗")
    papers = sorted(records.values(),key=lambda r:r["published"],reverse=True)
    dates = [date.fromisoformat(r["published"][:10]) for r in papers]
    series = [sum(str(d)[:7]==m for d in dates) for m in months]
    first = today-timedelta(days=29)
    recent = sum(d>=first for d in dates)
    previous = sum(first-timedelta(days=30)<=d<first for d in dates)
    return dict(source_url=URL+"?"+urlencode(params), query=QUERY, ym=months[-1], months=months,
                trend_series=series,total_6m=total,latest=papers[:5],window_start=str(first),window_end=str(today),
                last_30d_count=recent,previous_30d_count=previous,change_30d_pct=bm.change(recent,previous),
                mom_pct=bm.change(series[-1],series[-2]),complete_month_mom_pct=bm.change(series[-2],series[-3]),
                value=f"{recent:,} 篇", summary_note="近 30 天量子纠错论文 · 本月未完")


if __name__ == "__main__":
    bm.collect("D13",URL,fetch)
