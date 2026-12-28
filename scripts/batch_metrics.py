"""扩展指标的来源、归档和发布校验。缺测不等于 0。"""
from datetime import date, datetime, timedelta
from math import isfinite

if __package__:
    from . import pulse_metrics as pm
    from .fetch_supply_chain import month
else:
    import pulse_metrics as pm
    from fetch_supply_chain import month

SOURCES = {
    "D16":"sec_ai_8k", "D17":"sec_cyber_105", "M11":"hf_open_models", "U14":"us_power_imports",
    "U12":"va_deq_permits", "U13":"grid_lmp_spread", "M10":"sec_offbalance_leases",
    "D15":"sp500_dns_ai", "M8":"peeringdb_bandwidth", "M9":"reddit_ai_sentiment",
    "D12":"agent_mcp_velocity", "D13":"quantum_qec", "U11":"tw_interconnect_cluster",
    "M7":"sec_capex_ocf", "D14":"clinicaltrials_ai",
    "D9":"fda_ai_devices", "D10":"usaspending_ai", "D11":"robotics_alt", "U10":"hbm_supply",
    "U7": "us_server_imports", "U8": "tw_cowos_asic", "U9": "fred_transformer_ppi",
    "D7": "github_ai_commits", "D8": "cisa_kev",
}
CODES = {"3131": "弘塑", "3583": "辛耘", "6187": "万润", "3661": "世芯-KY"}
INTERCONNECT = {"2345":"智邦", "2368":"金像电", "3081":"联亚", "3163":"波若威"}
CIKS = {"MSFT":"0000789019","GOOGL":"0001652044","META":"0001326801","AMZN":"0001018724"}
AGENTS = ("@modelcontextprotocol/sdk","mcp","langgraph","crewai","openai-agents")
PAIRED = {"D11": ("lerobot", {"2049":"上银", "1597":"直得"}),
          "U10": ("exports", {"2408":"南亚科", "6239":"力成"})}
SEARCHES = ("copilot_pr", "devin_pr", "claude_commits")
SEC_WINDOWS = ("window_start","window_end","count_30d","count_90d","lower_bound","document_hits","documents_read")
PROBES = {
    "D16":SEC_WINDOWS, "D17":SEC_WINDOWS,
    "M11":("top25_downloads","family_downloads","base_downloads","recent_finetunes","likes","likes_change",
           "prior_day","comparable_models","model_likes","families"),
    "U14":("ym","total_usd","year_ago_usd","yoy_pct","by_hs"),
    "U12": ("as_of","project_count","permit_count","latest_issue_date","window_start","recent_project_count",
            "recent_permit_count","months","trend_series"),
    "U13": ("market_date","region","benchmark","hours","lmp_spread_usd_mwh","congestion_spread_usd_mwh"),
    "M10": ("vendors",),
    "D15": ("sample_size", "queried_count", "matched_count", "vendor_counts", "coverage_pct", "matches", "queried_domains"),
    "M8": ("port_count", "total_tbps", "networks", "observed_asns"),
    "M9": ("post_count", "limit_count", "cancel_count", "overlap_count", "limit_cancel_ratio", "communities"),
}


def change(value, base):
    return round(100 * (value / base - 1), 2) if base else None


def months(end, n):
    return [month(end, i) for i in range(1-n, 1)]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def count(v):
    return type(v) is int and v >= 0


def stop_source(exc):
    """遇限流、超时或整站连接错误时停止同源后续查询。"""
    code = getattr(exc, "code", None)
    return code in (401, 403, 408, 429) or (code is not None and code >= 500) or (
        code is None and isinstance(exc, OSError))


def validate(key, item):
    """同一套规则用于采集发布与独立复核，未取得首份快照时只接受显式缺测。"""
    status = item["status"]
    check(status in ("ok", "partial", "unavailable"), key+" 状态不合法")
    check(status != "partial" or key in ("U8", "D7", "D9", "D12", "D14", "U11", "M7", *PAIRED, *PROBES),
          key+" 不接受单边更新")
    if status != "ok":
        check(bool(item.get("source_error")), key+" 缺少异常说明")
    if not item.get("fetched_at"):
        check(status == "unavailable" and item.get("stale") is False and not item.get("trend_series")
              and not any(k in item for k in ("value", "total_usd", "index", "last_30d_count", "total_pr",
                                              "monthly", "companies", "searches", "latest", "lerobot", "exports",
                                              "total_devices", "trials_12m", "contract_count", "awards",
                                              "vendors", "packages", "total_weekly_downloads", "total_6m")),
              key+" 无来源的读数")
        check(not any(k in item for k in PROBES.get(key, ())), key+" 缺测时不应有业务数字")
        return
    check(datetime.fromisoformat(item["fetched_at"]).tzinfo and item["stale"] == (status == "unavailable"),
          key+" 快照时间或降级标记错误")
    if key in PROBES:
        validate_probe(key, item)
        return
    if key in ("D12","D13","D14","M7"):
        validate_expansion(key, item)
        return
    if key in ("D9","D10"):
        series = item["trend_series"]
        check(len(series)==12 and item["months"]==months(item["ym"],12), key+" 月份不连续")
        if key == "D9":
            check(all(count(v) for v in series), "D9 月计数异常")
            if item["source"] == "FDA":
                n = item["total_devices"]
                panels = item["panel_counts"]
                check(n > 0 and sum(series) <= n == sum(panels.values()) == sum(item["annual_counts"].values())
                      and n-panels["Radiology"] == item["non_radiology_count"]
                      and item["non_radiology_pct"] == round(100*item["non_radiology_count"]/n,2),
                      "D9 FDA 分项不一致")
            else:
                check(item["source"] == "ClinicalTrials.gov" and item.get("source_error")
                      and sum(series)==item["trials_12m"] > 0, "D9 试验备用源口径异常")
        else:
            awards = item["awards"]
            check(item["contract_count"] == len(awards) == len({r["id"] for r in awards}) > 0
                  and all(item["window_start"] <= a["base_obligation_date"] <= item["window_end"]
                          and a["vendor"] in item["vendors"] and type(a["amount_cents"]) is int for a in awards)
                  and item["total_usd"] == sum(a["amount_cents"] for a in awards)/100, "D10 合同总计异常")
            for i,m in enumerate(item["months"]):
                amounts = [a["amount_cents"] for a in awards if a["base_obligation_date"][:7] == m]
                check(len(amounts)==item["count_series"][i] and sum(amounts)/100==series[i], "D10 月度汇总异常")
            for v,row in item["vendors"].items():
                amounts = [a["amount_cents"] for a in awards if a["vendor"] == v]
                check(len(amounts)==row["contract_count"] and sum(amounts)==row["amount_cents"], "D10 企业汇总异常")
        return
    if key in ("U8","U11") or key in PAIRED:
        issuers = item["companies"]
        field, codes = PAIRED.get(key,(None,INTERCONNECT if key=="U11" else CODES))
        check(set(issuers) == set(codes), key+" 公司范围错误")
        fresh = {k for k,r in issuers.items() if r.get("fetched_at") and not r.get("stale")}
        if field:
            extra = item[field]
            if extra["status"] == "ok":
                check(extra["fetched_at"] and not extra["stale"], key+" 二级来源状态错误")
                fresh.add(field)
            else:
                check(extra.get("source_error"), key+" 二级来源缺少异常说明")
            if extra.get("fetched_at"):
                if key == "D11":
                    check(count(extra["active_models_30d"]) and extra["active_models_30d"] <=
                          extra["public_models"] <= extra["sample_size"] <= 1000, "D11 模型统计异常")
                else:
                    vals = extra["trend_series"]
                    check(extra["hs"] == "8542" and len(vals) >= 2 and extra["months"]==months(extra["ym"],len(vals))
                          and all(isfinite(v) and v>=0 for v in vals) and vals[-1]==extra["export_usd"], "U10 贸易序列异常")
        check((status == "ok") == (len(fresh) == len(codes)+bool(field)) and
              (status == "unavailable") == (not fresh), key+" 公司状态不一致")
        for code, row in issuers.items():
            if not row.get("fetched_at"):
                check(status != "ok" and row.get("error"), code+" 未标注缺失")
                continue
            ym, r = row["ym"], row["revenues_ntd"]
            check(row["revenue_ntd"] == r[ym] > 0 and 2 <= len(row["months"]) <= 12
                  and row["months"] == months(ym, len(row["trend_series"]))
                  and row["trend_series"] == [r[m]/1e8 for m in row["months"]]
                  and row["yoy_pct"] == change(r[ym], r[month(ym,-12)])
                  and row["mom_pct"] == change(r[ym], r[month(ym,-1)])
                  and row["source_url"].startswith("https://"), code+" 月报异常")
        return
    if key == "D7":
        data = item["searches"]
        check(set(data) == set(SEARCHES), "D7 查询范围错误")
        check(datetime.fromisoformat(item["window_end"])-datetime.fromisoformat(item["window_start"])
              == timedelta(days=7), "D7 不是滚动 7 天")
        fresh = {k for k,r in data.items() if r["status"] == "ok"}
        check((status == "ok") == (len(fresh) == len(SEARCHES)) and
              (status == "unavailable") == (not fresh), "D7 查询状态不一致")
        if status != "unavailable":
            check((item.get("total_pr") is not None) == set(SEARCHES[:2]).issubset(fresh),
                  "D7 不可跨窗口加总")
        for r in data.values():
            if not r.get("fetched_at"):
                check(status != "ok" and r.get("source_error"), "D7 查询缺失")
                continue
            check(count(r["count"]) and r["incomplete_results"] is False and r["source_url"].startswith("https://api.github.com/search/")
                  and (r["stale"] or (r["window_start"], r["window_end"]) == (item["window_start"], item["window_end"])),
                  "D7 检索未完成")
        if item.get("total_pr") is not None:
            check(item["total_pr"] == data["copilot_pr"]["count"] + data["devin_pr"]["count"]
                  and data["copilot_pr"]["window_end"] == data["devin_pr"]["window_end"], "D7 PR 口径不一致")
        return
    n = 24 if key == "U9" else 12
    series = item["trend_series"]
    check(len(series) == n and item["months"] == months(item["ym"], n)
          and all(type(v) in (int, float) and isfinite(v) and v >= 0 for v in series), key+" 月序列异常")
    if key == "D8":
        dates = [date.fromisoformat(v["dateAdded"]) for v in item["latest"]]
        end = date.fromisoformat(item["window_end"])
        check(count(item["last_30d_count"]) and item["last_30d_count"] <= sum(series[-3:])
              and end-date.fromisoformat(item["window_start"]) == timedelta(days=29)
              and len(dates) == 10 and dates == sorted(dates, reverse=True) and dates[0] <= end
              and len({v["cveID"] for v in item["latest"]}) == 10 and all(count(v) for v in series)
              and sum(series) <= item["catalog_count"], "D8 条目或计数不一致")
        return
    if key == "U7":
        rows = item["monthly"]
        check(item["country_codes"] == {"mexico":"2010","taiwan":"5830"} and item["commodity"] == "847150"
              and count(item["year_ago_usd"]) and len(rows) == 12 and [r["ym"] for r in rows] == item["months"]
              and all(count(r["mexico_usd"]) and count(r["taiwan_usd"])
                      and r["mexico_usd"] + r["taiwan_usd"] == r["total_usd"] == v
                      for r,v in zip(rows,series)) and item["total_usd"] == series[-1], "U7 进口金额不一致")
        base = item["year_ago_usd"]
    else:
        check(item["series_id"] == "PCU335311335311" and item["index"] == series[-1]
              and min(series) > 0, "U9 指数异常")
        base = series[-13]
    check(item["yoy_pct"] == change(series[-1],base) and item["mom_pct"] == change(series[-1],series[-2]),
          key+" 同比或环比不一致")


def failed(old, error):
    item = pm.unavailable(old, error)
    item["signal_level"] = "unknown"
    if "companies" in item:
        item["companies"] = {k: dict(r, stale=bool(r.get("fetched_at")), error=error)
                             for k,r in item["companies"].items()}
    for field in ("searches","vendors","packages"):
        if field in item:
            item[field] = {k: pm.unavailable(r, error) for k,r in item[field].items()}
    for field,_ in PAIRED.values():
        if field in item:
            item[field] = pm.unavailable(item[field], error)
    return item


def collect(key, url, fetch):
    name = SOURCES[key]
    path = pm.OUTPUT_DIR / (name+".json")
    data = pm.read(path)
    old = data.get(name, {})
    stamp = pm.timestamp()
    try:
        item = dict(status="ok", source_error=None, source_url=url, fetched_at=stamp,
                    stale=False, signal_level="normal")
        item.update(fetch(old, stamp))
        if item.get("source") == old.get("source"):
            check(item.get("ym","") >= old.get("ym",""), "数据期早于已保存快照")
        validate(key, item)
    except Exception as exc:
        item = failed(old, pm.reason(exc))
        item["source_url"] = old.get("source_url") or url
    pm.publish(path, {**data, name:item, "updated_at":stamp})
    print(key, item["status"], item.get("value","—"), item.get("summary_note",""), item.get("source_error") or "")
    return item


def robotics_point(item):
    row = item.get("lerobot", {})
    if item["status"] == "unavailable" or row.get("status") != "ok" or row.get("stale"):
        return {}
    return dict(lerobot_active_30d=row["active_models_30d"], observed_at=row["fetched_at"],
                lower_bound=row["lower_bound"], sample_size=row["sample_size"])


def github_point(item):
    if item["status"] == "unavailable":
        return {}
    point = {k:r["count"] for k,r in item["searches"].items() if r["status"] == "ok"}
    if item.get("total_pr") is not None:
        point["total_pr"] = item["total_pr"]
        if "rolling_pr_change_1d" in item:
            point["rolling_pr_change_1d"] = item["rolling_pr_change_1d"]
    return dict(point, observed_at=item["fetched_at"], window_start=item["window_start"],
                window_end=item["window_end"]) if point else {}


def validate_expansion(key, item):
    if key in ("D13","D14"):
        n = 6 if key=="D13" else 12
        series = item["trend_series"]
        check(len(series)==n and item["months"]==months(item["ym"],n),key+" 月序列异常")
        if key=="D13":
            latest = item["latest"]
            check(all(count(v) for v in series) and sum(series)==item["total_6m"]
                  and len(latest)==len({r["url"] for r in latest})==5 and all(r["title"] for r in latest)
                  and count(item["last_30d_count"]) and item["last_30d_count"]<=sum(series[-3:])
                  and item["mom_pct"]==change(series[-1],series[-2])
                  and item["change_30d_pct"]==change(item["last_30d_count"],item["previous_30d_count"]),
                  "D13 论文计数或环比异常")
        else:
            missing = series.count(None)
            check(series[:missing]==[None]*missing and all(count(v) for v in series[missing:])
                  and count(item["trials_12m"]) and item["records_read"]<=item["trials_12m"]
                  and (sum(series[missing:])<=item["records_read"] and item["status"]!="ok" if missing
                       else sum(series)==item["trials_12m"]), "D14 试验总数与月份不一致")
        return
    agents = key == "D12"
    rows = item["packages" if agents else "vendors"]
    check(set(rows)==set(AGENTS if agents else CIKS),key+" 样本范围不符")
    active = []
    for name, row in rows.items():
        if row["status"]=="ok":
            check(row.get("fetched_at") and not row["stale"],name+" 快照时间错误")
            active.append(row)
        else:
            check(row.get("source_error") and row["stale"]==bool(row.get("fetched_at")),name+" 降级异常")
            if not row.get("fetched_at"):
                continue
        if agents:
            check(count(row["weekly_downloads"]) and count(row["downloads_30d"])
                  and (row["previous_week"] is None or count(row["previous_week"]))
                  and row["wow_pct"]==change(row["weekly_downloads"],row["previous_week"]),name+" 周下载量异常")
        else:
            qs = row["quarters"]
            check(4<=len(qs)<=8 and row["cik"]==CIKS[name] and row["report_date"]==qs[-1]["end"]
                  and row["ttm_start"]==qs[-4]["start"],name+" 季度范围错误")
            for i,q in enumerate(qs):
                start,end = date.fromisoformat(q["start"]),date.fromisoformat(q["end"])
                check(78<=(end-start).days+1<=105 and (not i or str(start-timedelta(days=1))==qs[i-1]["end"])
                      and q["capex_usd"]>=0 and q["ocf_usd"]-q["capex_usd"]==q["fcf_usd"] and q["accessions"],
                      name+" 季度不连续或自由现金流异常")
            c,o = (sum(q[k] for q in qs[-4:]) for k in ("capex_usd","ocf_usd"))
            check(o>0 and c==row["ttm_capex_usd"] and o==row["ttm_ocf_usd"] and
                  row["ttm_fcf_usd"]==o-c and row["capex_ocf_pct"]==round(100*c/o,2),name+" TTM 复算不一致")
    check((not active)==(item["status"]=="unavailable") and (item["status"]!="ok" or len(active)==len(rows)),
          key+" 来源状态不一致")
    if agents and active:
        subtotal = sum(r["weekly_downloads"] for r in active)
        total = subtotal if len(active)==len(AGENTS) else None
        prior = sum(r["previous_week"] for r in active) if total is not None and item["window_end"] else None
        check(subtotal==item["weekly_subtotal"] and total==item["total_weekly_downloads"]
              and prior==item["previous_week"] and item["wow_pct"]==change(total,prior)
              and (not item["window_end"] or all(r["window_end"]==item["window_end"] for r in active)),
              "D12 合计与分项不一致")


def agent_point(item):
    if item["status"]=="unavailable":
        return {}
    packages = {name:{k:row.get(k) for k in ("weekly_downloads","downloads_30d","previous_week","wow_pct",
                                               "window_end","month_end")}
                for name,row in item["packages"].items() if row["status"]=="ok"}
    return dict(observed_at=item["fetched_at"],packages=packages,weekly_subtotal=item["weekly_subtotal"],
                total_weekly_downloads=item["total_weekly_downloads"],wow_pct=item["wow_pct"])


def validate_probe(key, item):
    check(all(k in item for k in PROBES[key]) and item["value"] and item["summary_note"], key+" 缺少读数")
    if key in ("D16","D17"):
        start, end = (date.fromisoformat(item[k]) for k in ("window_start","window_end"))
        days = {date.fromisoformat(d):n for d,n in item["daily_counts"].items()}
        check(end-start==timedelta(days=89) and all(start<=d<=end and count(n) for d,n in days.items())
              and sum(days.values())==item["count_90d"]<=item["unique_filings_read"]<=item["documents_read"]
              and sum(n for d,n in days.items() if (end-d).days<30)==item["count_30d"]
              and len({r["accession"] for r in item["latest"]})==len(item["latest"])==min(10,item["count_90d"])
              and all(date.fromisoformat(r["date"]) in days and r["company"] and
                      r["url"].startswith("https://www.sec.gov/Archives/edgar/data/") for r in item["latest"])
              and (item["status"]=="unavailable" or item["lower_bound"]==(item["status"]=="partial"))
              and (item["lower_bound"] or item["document_hits"]==item["documents_read"]),key+" 披露计数或覆盖范围异常")
    elif key == "M11":
        rows, groups, likes = item["models"], item["families"], item["model_likes"]
        check(len(item["top25"])==25 and all(count(n) for n in item["top25"].values())
              and sum(item["top25"].values())==item["top25_downloads"]
              and 0<len(rows)==len(likes)<=item["ranked_size"]<=1000
              and {r["id"]:r["likes"] for r in rows}==likes
              and all(count(r["downloads"]) and count(r["likes"]) for r in rows)
              and set(groups)=={r["family"] for r in rows} <= {"DeepSeek","Qwen","Llama"}
              and item["family_downloads"]==sum(r["downloads"] for r in rows)
              and item["base_downloads"]==sum(r["downloads"] for r in rows if r["kind"]=="base")
              and item["recent_finetunes"]==sum(r["recent"] for r in rows)
              and item["likes"]==sum(likes.values()),"M11 模型覆盖或汇总异常")
        n = item["comparable_models"]
        check(count(n) and n<=len(rows) and (item["likes_change"] is None if not n else
              type(item["likes_change"]) is int and item["prior_day"] is not None),"M11 点赞变化缺少同模型基准")
    elif key == "U14":
        date.fromisoformat(item["ym"]+"-01")
        codes = item["by_hs"]
        check(set(codes)=={"850422","850423"} and all(item[k]==sum(r[k] for r in codes.values())
              for k in ("total_usd","year_ago_usd")),"U14 税号或合计异常")
        for r in [item,*codes.values()]:
            check(count(r["total_usd"]) and count(r["year_ago_usd"])
                  and r["yoy_pct"]==change(r["total_usd"],r["year_ago_usd"]),"U14 进口金额或同比异常")
    elif key == "U12":
        latest, recent = item["latest"], item["recent_permits"]
        end = date.fromisoformat(item["as_of"])
        check(0 < item["project_count"] <= item["permit_count"] and
              len(latest) == min(10,item["permit_count"]) and latest[0]["issued"] == item["latest_issue_date"]
              and item["window_start"] == str(end-timedelta(days=89))
              and len(recent) == item["recent_permit_count"] == len({(p["permit_id"],p["issued"]) for p in recent})
              and len({p["registration"] for p in recent}) == item["recent_project_count"]
              and all(item["window_start"] <= p["issued"] <= item["as_of"] for p in recent)
              and item["months"] == months(str(end)[:7],12) and len(item["trend_series"]) == 12
              and all(count(v) for v in item["trend_series"])
              and len(recent) <= sum(item["trend_series"]) <= item["permit_count"], "U12 许可日期或计数异常")
    elif key == "U13":
        from zoneinfo import ZoneInfo
        day = date.fromisoformat(item["market_date"])
        midnight = datetime(day.year,day.month,day.day,tzinfo=ZoneInfo("America/New_York"))
        points = item["hourly"]
        n = item["hours"]
        check(item["region"] == "DOMINION HUB" and item["benchmark"] == "WESTERN HUB"
              and n == len(points) == ((midnight+timedelta(days=1)).timestamp()-midnight.timestamp())/3600
              and all(datetime.fromisoformat(r["utc"]).timestamp() == midnight.timestamp()+i*3600
                      for i,r in enumerate(points)), "U13 节点或交易小时未对齐")
        for field in ("lmp","congestion"):
            spread = sum(r["region_"+field]-r["hub_"+field] for r in points)/n
            check(isfinite(spread) and round(spread,5)==item[field+"_spread_usd_mwh"],"U13 价差与小时明细不符")
    elif key == "M10":
        vendors = item["vendors"]
        check(vendors.keys() == CIKS.keys(), "M10 云厂商范围异常")
        fresh = 0
        for name,r in vendors.items():
            if r["status"] == "ok":
                fresh += 1
                check(r["fetched_at"] == item["fetched_at"] and not r["stale"], name+" 抓取时间异常")
            else:
                check(r["source_error"] and r["stale"] == bool(r.get("fetched_at")), name+" 缺少异常说明")
                if not r.get("fetched_at"):
                    continue
            prefix = f"https://www.sec.gov/Archives/edgar/data/{int(CIKS[name])}/{r['accession'].replace('-','')}/"
            check(r["form"] in ("10-Q","10-K") and r["cik"] == CIKS[name]
                  and date.fromisoformat(r["report_date"]) <= date.fromisoformat(r["filed"])
                  and count(r["amount_usd"]) and r["amount_usd"] > 0
                  and r["amount_usd_100m"] == r["amount_usd"]/100_000_000
                  and r["scope"] and r["excerpt"] and r["source_url"].startswith(prefix)
                  and r["excerpt_url"] == r["source_url"]+"#"+r["fact_id"], name+" M10 报告期、金额或出处异常")
        check((fresh == 4) == (item["status"]=="ok") and (fresh == 0) == (item["status"]=="unavailable"),
              "M10 披露覆盖与状态不符")
    elif key == "D15":
        domains, rows = item["queried_domains"], item["matches"]
        n = item["queried_count"]
        check(len(set(domains)) == len(domains) == n and 0 < n <= item["sample_size"] == 50
              and (item["status"] != "ok" or n == 50)
              and len(rows) == item["matched_count"] == len({r["domain"] for r in rows})
              and set(item["vendor_counts"]) == set(item["coverage_pct"]) == {"OpenAI","Anthropic","Cursor"}
              and all(r["domain"] in domains and r["vendors"] and set(r["vendors"]) <= item["vendor_counts"].keys()
                      for r in rows), "D15 样本或命中范围异常")
        for vendor, total in item["vendor_counts"].items():
            check(total == sum(vendor in r["vendors"] for r in rows)
                  and item["coverage_pct"][vendor] == round(100*total/n, 2), "D15 厂商覆盖率异常")
    elif key == "M8":
        rows = item["networks"]
        observed = [r for r in rows if r["speed_mbps"] is not None]
        check(observed and len({r["asn"] for r in rows}) == len(rows)
              and item["observed_asns"] == [r["asn"] for r in observed]
              and all(count(r["port_count"]) and r["port_count"] > 0 and count(r["speed_mbps"])
                      and r["speed_mbps"] > 0 for r in observed)
              and item["port_count"] == sum(r["port_count"] for r in observed)
              and item["total_tbps"] == sum(r["speed_mbps"] for r in observed)/1_000_000
              and (item["status"] != "ok" or len(rows) == len(observed)), "M8 端口或带宽异常")
    else:
        groups = item["communities"]
        check(groups and set(groups) <= {"ClaudeAI","OpenAI","cursor"}
              and (item["status"] != "ok" or len(groups)==3), "M9 社区范围异常")
        for k in ("post_count","limit_count","cancel_count","overlap_count"):
            check(all(count(r[k]) for r in groups.values()) and item[k] == sum(r[k] for r in groups.values()),
                  "M9 帖子计数异常")
        for r in groups.values():
            check(r["post_count"] > 0 and r["overlap_count"] <= min(r["limit_count"], r["cancel_count"])
                  and r["limit_count"] + r["cancel_count"] - r["overlap_count"] <= r["post_count"], "M9 重叠计数异常")
        denom = item["cancel_count"]
        check(item["limit_cancel_ratio"] == (round(item["limit_count"]/denom, 4) if denom else None),
              "M9 分母或比值异常")


def probe_point(key, item):
    if item["status"] == "unavailable" or item.get("stale"):
        return {}
    if key == "M10":
        fields = ("report_date","filed","form","accession","amount_usd_100m","scope","excerpt_url")
        return dict(observed_at=item["fetched_at"], status=item["status"],
                    vendors={k:{f:r[f] for f in fields} for k,r in item["vendors"].items() if r["status"]=="ok"})
    return dict({k:item[k] for k in PROBES[key]}, observed_at=item["fetched_at"], status=item["status"])


ARCHIVERS = {"D7":github_point, "D11":robotics_point, "D12":agent_point,
             **{k:lambda item, key=k: probe_point(key,item) for k in PROBES}}


def collect_daily(key, url, fetch):
    """手动运行写本地历史，调度子进程只写隔离目录。"""
    item = collect(key, url, fetch)
    point = ARCHIVERS[key](item)
    if point:
        if __package__:
            from .run_all_collectors import archive, local_day
        else:
            from run_all_collectors import archive, local_day
        archive({key:(local_day(point["observed_at"]),point)}, pm.OUTPUT_DIR)
    return item
