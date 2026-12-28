"""U8 · 只使用交易所 OpenAPI 和同口径官方 CSV，按公司降级。"""
import ssl
from datetime import datetime, timedelta, timezone
from urllib.error import URLError
from urllib.request import Request, urlopen

if __package__:
    from . import batch_metrics as bm, fetch_supply_chain as tw
else:
    import batch_metrics as bm
    import fetch_supply_chain as tw


def exchange_bytes(url, accept):
    try:
        return bm.pm.fetch_bytes(url, accept)
    except URLError as exc:
        # 部分交易所中间证书缺少 SKI。仅对该错误采用 Python 3.12 的客户端策略，
        # 仍由系统信任链验证证书有效期、签名及主机名。
        if not (isinstance(exc.reason, ssl.SSLCertVerificationError)
                and exc.reason.verify_message == "Missing Subject Key Identifier"):
            raise
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_default_certs()
    if not ctx.cert_store_stats()["x509_ca"]:
        ctx.load_verify_locations("/etc/ssl/cert.pem")
    req = Request(url, headers={"User-Agent":"AI-Scout/1.0", "Accept":accept})
    with urlopen(req, context=ctx, timeout=12) as response:
        return response.read()


def company_rows(old, stamp, codes, quotes):
    current = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m")
    companies, errors, fresh = {}, {}, []
    for code, name in codes.items():
        prev = old.get("companies",{}).get(code,{})
        values, source, warning = quotes[code]
        try:
            bm.check(values, warning or "未返回月报")
            ym = max(values)
            bm.check(max(bm.month(current,-2),prev.get("ym","")) <= ym < current, f"报告月异常 {ym}")
            rev = {**prev.get("revenues_ntd",{}), **values}
            dates = [ym]
            while len(dates) < 12 and bm.month(dates[0],-1) in rev:
                dates.insert(0, bm.month(dates[0],-1))
            yoy, mom = (bm.change(rev[ym],rev[bm.month(ym,delta)]) for delta in (-12,-1))
            companies[code] = dict(name=name, ym=ym, revenue_ntd=rev[ym], yoy_pct=yoy, mom_pct=mom,
                revenues_ntd={m:v for m,v in rev.items() if m >= bm.month(ym,-23)},
                months=dates, trend_series=[rev[m]/1e8 for m in dates], fetched_at=stamp,
                signal_level="high" if yoy < 0 else "elevated" if mom < 0 else "normal",
                stale=False, source_url=source, error=warning or None)
            fresh.append(code)
        except Exception as exc:
            errors[code] = bm.pm.reason(exc)
            companies[code] = dict(prev, name=name, error=errors[code], stale=bool(prev.get("fetched_at")))
    return companies, errors, fresh


def paired(key, old, stamp, url, query):
    field, codes = bm.PAIRED[key]
    other = bm.pm.observe(query, old.get(field, {}), url)
    quotes = tw.exchange(tw.TWSE, tuple(codes), exchange_bytes)
    companies, errors, fresh = company_rows(old, stamp, codes, quotes)
    if other["status"] != "ok":
        errors[field] = other["source_error"]
    bm.check(fresh or field not in errors, str(errors))
    changes = [f"{companies[k]['yoy_pct']:+.2f}%" for k in fresh]
    note = " / ".join(codes[k] for k in fresh) + " 营收同比" if fresh else ""
    if field not in errors:
        note = " · ".join(filter(None, (note, other["summary_note"])))
    return {field:other, "companies":companies, "status":"partial" if errors else "ok",
            "source_error":errors or None, "value":" / ".join(changes) if fresh else other["value"],
            "summary_note":note}


def fetch(old, stamp):
    quotes = {**tw.exchange(tw.TWSE, ("3583","3661"), exchange_bytes),
              **tw.exchange(tw.TPEX, ("3131","6187"), exchange_bytes)}
    companies, errors, fresh = company_rows(old, stamp, bm.CODES, quotes)
    bm.check(fresh, " / ".join(dict.fromkeys(errors.values())))
    return dict(companies=companies, status="partial" if errors else "ok", source_error=errors or None,
                value=f"{len(fresh)}/4 家", summary_note="月营收 · 设备三家与 ASIC 分列")


if __name__ == "__main__":
    bm.collect("U8", tw.TWSE, fetch)
