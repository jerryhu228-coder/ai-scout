"""D15 · 固定样本的企业域名验证覆盖。只保留厂商归属，不保存 TXT 内容或验证令牌。"""
import json
import re

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://dns.google/resolve"
# 固定样本，非指数全量。成分参考 https://stockanalysis.com/list/sp-500-stocks/
SAMPLE = {
    "银行与金融": "JPM:jpmorganchase.com BAC:bankofamerica.com WFC:wellsfargo.com GS:goldmansachs.com MS:morganstanley.com",
    "保险与资管": "BRK.B:berkshirehathaway.com PGR:progressive.com CB:chubb.com UNH:unitedhealthgroup.com BLK:blackrock.com",
    "零售": "WMT:walmart.com COST:costco.com HD:homedepot.com TJX:tjx.com AMZN:amazon.com",
    "消费": "PG:pg.com KO:coca-cola.com PEP:pepsico.com MCD:mcdonalds.com DIS:disney.com",
    "医药": "LLY:lilly.com JNJ:jnj.com ABBV:abbvie.com MRK:merck.com PFE:pfizer.com",
    "制造": "CAT:cat.com DE:deere.com GE:geaerospace.com RTX:rtx.com TSLA:tesla.com",
    "能源与公用事业": "XOM:exxonmobil.com CVX:chevron.com COP:conocophillips.com NEE:nexteraenergy.com GEV:gevernova.com",
    "平台与软件": "MSFT:microsoft.com GOOGL:google.com META:meta.com ORCL:oracle.com IBM:ibm.com",
    "半导体": "NVDA:nvidia.com AMD:amd.com INTC:intel.com QCOM:qualcomm.com AVGO:broadcom.com",
    "硬件与网络": "AAPL:apple.com CSCO:cisco.com ANET:arista.com PANW:paloaltonetworks.com CRWD:crowdstrike.com",
}
DOMAINS = {pair.split(":")[1]: (pair.split(":")[0], sector)
           for sector, pairs in SAMPLE.items() for pair in pairs.split()}
MARKERS = {
    "OpenAI": r"openai-domain-verification",
    "Anthropic": r"anthropic-domain-verification",
    "Cursor": r"cursor(?:\.com)?(?:-(?:domain-|site-)?verification|-verify)?",
}


def query(domain):
    raw = bm.pm.fetch_bytes(f"{URL}?name={domain}&type=TXT", "application/dns-json", timeout=2.5)
    data = json.loads(raw)
    bm.check(data.get("Status") == 0 and not data.get("TC"), f"DNS Status={data.get('Status')} 或应答截断")
    questions = data.get("Question", [])
    bm.check(any(q["type"] == 16 and q["name"].rstrip(".").lower() == domain for q in questions),
             "DNS 应答域名或类型不匹配")
    values = [re.sub(r'"\s*"', '', row["data"].strip()).strip('"') for row in data.get("Answer", [])
              if row["type"] == 16 and row["name"].rstrip(".").lower() == domain]
    return [name for name, marker in MARKERS.items()
            if any(re.match(r"^"+marker+r"\s*[:=]\s*\S+", v, re.I) for v in values)]


def fetch(old, stamp):
    bm.check(len(DOMAINS) == len(set(t for t,_ in DOMAINS.values())) == 50, "样本必须为 50 家不同企业")
    checked, matches, errors = [], [], {}
    for domain, (ticker, sector) in DOMAINS.items():
        try:
            vendors = query(domain)
        except Exception as exc:
            errors[domain] = bm.pm.reason(exc)
            if bm.stop_source(exc):
                errors["stopped"] = "本轮停止查询其余域名"
                break
            continue
        checked.append(domain)
        if vendors:
            matches.append(dict(ticker=ticker, sector=sector, domain=domain, vendors=vendors))
    n = len(checked)
    bm.check(n, str(errors))
    counts = {v:sum(v in m["vendors"] for m in matches) for v in MARKERS}
    return dict(sample_size=len(DOMAINS), queried_domains=checked, queried_count=n,
                matched_count=len(matches), matches=matches, vendor_counts=counts,
                coverage_pct={v:round(100*c/n, 2) for v,c in counts.items()},
                status="partial" if errors else "ok", source_error=errors or None,
                value=f"{len(matches)} 家", summary_note=f"有效查询 {n}/50 家 · 厂商覆盖率按有效样本计算")


if __name__ == "__main__":
    bm.collect_daily("D15", URL, fetch)
