"""U11 · 高速互连台厂的合并月营收，分公司保留成功快照。"""
if __package__:
    from . import fetch_tw_cowos_asic as taiwan, batch_metrics as bm
else:
    import fetch_tw_cowos_asic as taiwan
    import batch_metrics as bm

tw = taiwan.tw


def fetch(old, stamp):
    quotes = {**tw.exchange(tw.TWSE, ("2345","2368"), taiwan.exchange_bytes),
              **tw.exchange(tw.TPEX, ("3081","3163"), taiwan.exchange_bytes)}
    companies, errors, fresh = taiwan.company_rows(old, stamp, bm.INTERCONNECT, quotes)
    bm.check(fresh, str(errors))
    warnings = {k:r["error"] for k,r in companies.items() if r.get("error")}
    up = sum(companies[k]["yoy_pct"] > 0 for k in fresh)
    return dict(companies=companies, status="partial" if errors else "ok", source_error=warnings or None,
                value=f"{up}/{len(fresh)} 家", summary_note="当次月报营收同比增长")


if __name__ == "__main__":
    bm.collect("U11", tw.TWSE, fetch)
