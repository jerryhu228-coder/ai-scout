"""U12 · DEQ 数据中心已发空气许可。按登记号去重项目，修订批文单独计数。"""
import re
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://www.deq.virginia.gov/news-info/shortcuts/permits/air/issued-air-permits-for-data-centers"


class PermitTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row, self.links = [], []
        elif tag in ("td","th"):
            self.cell = []
        elif tag == "a" and self.cell is not None:
            link = urljoin(URL,dict(attrs).get("href") or "")
            if link.startswith("https://"):
                self.links.append(link)

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if tag in ("td","th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row:
            self.rows.append((self.row,self.links))


def parse(page, today):
    bm.check("data center" in page.lower() and "</table>" in page.lower(),
             "DEQ 未提供可解析的数据中心许可表，可能受访问权限或页面结构限制")
    parser = PermitTable()
    parser.feed(page)
    permits = {}
    for cells, links in parser.rows:
        if len(cells)<2 or not re.fullmatch(r"\d{4,8}(?:-\d+)?",cells[1]):
            continue
        bm.check(len(cells)>=4 and cells[0], "DEQ 批文缺少项目名称或许可类别")
        number = cells[1]
        issued = datetime.strptime(cells[2],"%m/%d/%Y").date()
        bm.check(issued <= today, "DEQ 批文日期晚于采集日")
        row = dict(facility=cells[0],registration=number.split("-")[0],permit_id=number,issued=str(issued),
                   permit_type=cells[3],locality=cells[4] if len(cells)>4 else "",url=links[0] if links else URL)
        bm.check(permits.setdefault((number,issued),row)==row,"DEQ 同号同日批文信息冲突")
    bm.check(permits,"DEQ 未识别到已发批文，检查表头、权限或日期格式")
    return sorted(permits.values(),key=lambda r:(r["issued"],r["permit_id"]),reverse=True)


def fetch(old, stamp):
    today = datetime.fromisoformat(stamp).astimezone(ZoneInfo("America/New_York")).date()
    rows = parse(bm.pm.request(URL,page=True),today)
    bm.check(rows[0]["issued"] >= old.get("latest_issue_date",""), "DEQ 最新发证日期回退")
    since = str(today-timedelta(days=89))
    recent = [r for r in rows if r["issued"] >= since]
    projects = len({r["registration"] for r in rows})
    recent_projects = len({r["registration"] for r in recent})
    months = bm.months(str(today)[:7],12)
    series = [sum(r["issued"][:7] == m for r in rows) for m in months]
    return dict(as_of=str(today),project_count=projects,permit_count=len(rows),latest_issue_date=rows[0]["issued"],
                latest=rows[:10],window_start=since,recent_permits=recent,recent_project_count=recent_projects,
                recent_permit_count=len(recent),months=months,trend_series=series,
                value=f"{recent_projects} 个项目",summary_note=f"近 90 天发证 {len(recent)} 份 · 清单共 {projects} 个项目")


if __name__ == "__main__":
    bm.collect_daily("U12", URL, fetch)
