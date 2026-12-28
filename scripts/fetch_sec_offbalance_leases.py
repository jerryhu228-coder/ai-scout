"""M10 · EDGAR 最新定期报告。未起租租赁按原披露范围保留，禁止将混合口径拆估成纯机房金额。"""
import json
import os
import re
from datetime import date
from decimal import Decimal
from html import unescape

if __package__:
    from . import batch_metrics as bm
    from .fetch_sec_capex_ocf import AGENT
else:
    import batch_metrics as bm
    from fetch_sec_capex_ocf import AGENT

ROOT = "https://data.sec.gov/submissions/"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/"
FACT = re.compile(r"<ix:nonfraction\b([^>]*)>(.*?)</ix:nonfraction>", re.I|re.S)
MARKER = re.compile(r"\bleases?\b[^.;$]{0,150}?\bnot (?:yet )?commenced\b", re.I)
MONEY = re.compile(r"\$?\s*([\d,]+(?:\.\d+)?)\s+(million|billion|trillion)\b",re.I)


def text(s):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", s)).split())


def read(url, accept):
    raw = bm.pm.fetch_bytes(url,accept,user_agent=os.getenv("SEC_USER_AGENT") or AGENT,timeout=15)
    if re.search(rb"undeclared automated tool|access denied|request rate threshold exceeded",raw[:4000],re.I):
        raise PermissionError("SEC 限制访问，停止本轮请求")
    return raw


def latest(cik):
    data = json.loads(read(ROOT+"CIK"+cik+".json","application/json"))
    bm.check(int(data["cik"])==int(cik), "SEC CIK 不匹配")
    reports = data["filings"]["recent"]
    indices = [i for i,f in enumerate(reports["form"]) if f in ("10-Q","10-K")]
    bm.check(indices,"未找到 10-Q 或 10-K")
    i = max(indices,key=lambda j:(reports["reportDate"][j],reports["filingDate"][j]))
    doc, acc = reports["primaryDocument"][i], reports["accessionNumber"][i]
    bm.check(re.fullmatch(r"[\w.-]+\.html?",doc,re.I) and re.fullmatch(r"\d{10}-\d{2}-\d{6}",acc),
             "主文件名或 accession 异常")
    url = f"{ARCHIVE}{int(cik)}/{acc.replace('-','')}/{doc}"
    return dict(cik=cik,form=reports["form"][i],report_date=reports["reportDate"][i],
                filed=reports["filingDate"][i],accession=acc,source_url=url)


def extract(page, report_date):
    """先匹配未起租语境，再核对内联 XBRL 金额、币种和期末日期。"""
    contexts = {m[1]:text(m[2]) for m in re.finditer(
        r'<xbrli:context\b[^>]*\bid="([^"]+)"[^>]*>(.*?)</xbrli:context>',page,re.I|re.S)}
    results = {}
    for fact in FACT.finditer(page):
        attr = {k.lower():v for k,v in re.findall(r'(\w+)="([^"]*)"',fact[1])}
        tag = attr.get("name","").split(":")[-1]
        if not (tag=="UnrecordedUnconditionalPurchaseObligationBalanceSheetAmount"
                or re.search(r"Lease\w*NotYetCommenced\w*(Amount|Payments)$",tag,re.I)):
            continue
        context = contexts.get(attr.get("contextref"),"")
        if not context.endswith(report_date) or "usd" not in attr.get("unitref","").lower():
            continue
        if attr.get("sign") == "-" or not attr.get("id"):
            continue
        start, end = fact.span()
        before = text(page[max(0,start-14000):start])[-390:]
        marker = list(MARKER.finditer(before))
        if not marker:
            continue
        tail = before[marker[-1].end():]
        # 只取未起租句中的金额。排除预付租金、已起租负债及下一段的其他承诺。
        number = Decimal(text(fact[2]).replace(",",""))
        usd = number * 10**int(attr.get("scale","0"))
        if not usd.is_finite() or usd <= 0 or usd != int(usd):
            continue
        if re.fullmatch(r"(?:\s+[\d,]+){2,}\s*",tail):
            # Amazon 的披露为分年付款矩阵。须在同一行、含 Total 表头，且分项之和等于末列。
            left = page.rfind("<tr",0,start)
            top = page.rfind("<table",0,left)
            head = text(page[max(0,top-2500):left])
            row = text(page[left:page.find("</tr>",end)])
            if not (left>top>=0 and re.search(r"\bTotal\b",head,re.I)
                    and re.search(r"in millions",head,re.I) and MARKER.search(row)
                    and sum(Decimal(s.replace(",","")) for s in tail.split())*10**6 == usd):
                continue
            excerpt, method = row+" (in millions)", "table_total"
        else:
            if not re.fullmatch(r"(?:\s+(?:as of [A-Za-z]+ \d{1,2}, \d{4}\.\s+These lease obligations were"
                                r"|with future lease payments of|of|totaling|totalling|approximately|amounting to))*\s*\$",
                                tail,re.I):
                continue
            after = text(page[start:end+2400])
            amount = MONEY.match(after)
            if not amount or Decimal(amount[1].replace(",",""))*10**{"million":6,"billion":9,"trillion":12}[amount[2].lower()] != usd:
                continue
            excerpt = before[marker[-1].start():]+re.split(r"\.\s+(?=[A-Z])",after,maxsplit=1)[0][:220]
            method = "lease_note"
        results[int(usd)] = dict(amount_usd=int(usd),amount_usd_100m=float(usd/10**8),
                                 fact_id=attr["id"],excerpt=excerpt,method=method)
    bm.check(len(results)==1, "未能唯一核对未起租租赁金额、报告期和单位")
    return next(iter(results.values()))


def company(cik, prior):
    filing = latest(cik)
    bm.check(date.fromisoformat(filing["report_date"])<=date.fromisoformat(filing["filed"])
             and filing["report_date"] >= prior.get("report_date",""),"SEC 报告期异常或回退")
    if prior.get("accession")==filing["accession"] and prior.get("amount_usd"):
        return {**prior,**filing}
    page = read(filing["source_url"],"text/html").decode("utf-8")
    row = extract(page, filing["report_date"])
    excerpt = row["excerpt"].lower()
    if "energy" in excerpt or "network infrastructure" in excerpt:
        scope = "含数据中心及其他基础设施，未单列数据中心金额"
    elif re.search(r"primarily (?:for|related to) data\s*centers",excerpt):
        scope = "以数据中心为主，未单列数据中心金额"
    else:
        scope = "未起租租赁总额，未单列数据中心金额"
    return dict(filing,**row,scope=scope,excerpt_url=filing["source_url"]+"#"+row["fact_id"])


def fetch(old, stamp):
    vendors, errors, fresh = {}, {}, []
    stopped = None
    for ticker,cik in bm.CIKS.items():
        prior = old.get("vendors",{}).get(ticker,{})
        try:
            if stopped:
                raise ValueError(stopped)
            row = company(cik,prior)
            vendors[ticker] = dict(row,status="ok",stale=False,source_error=None,fetched_at=stamp)
            fresh.append(ticker)
        except Exception as exc:
            errors[ticker] = bm.pm.reason(exc)
            vendors[ticker] = bm.pm.unavailable(prior,errors[ticker],ROOT+"CIK"+cik+".json")
            if bm.stop_source(exc):
                stopped = "SEC 限流或连接受限，本轮停止同源请求"
    bm.check(fresh,str(errors))
    return dict(vendors=vendors,status="partial" if errors else "ok",source_error=errors or None,
                value=f"{len(fresh)}/4 家",summary_note="未起租租赁承诺 · 亿美元 · 按各公司披露范围")


if __name__ == "__main__":
    bm.collect_daily("M10",ROOT,fetch)
