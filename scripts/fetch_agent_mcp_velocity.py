"""D12 · npm 和 PyPI Stats。日明细用于同口径周环比，部分覆盖不外推。"""
from datetime import date, timedelta
from urllib.error import HTTPError

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

NPM = "https://api.npmjs.org/downloads/range/last-month/@modelcontextprotocol/sdk"
PYPI = "https://pypistats.org/api/packages/"


def windows(daily, end):
    def read(day,n):
        values = [daily[str(day-timedelta(days=i))] for i in range(n)]
        bm.check(all(bm.count(v) for v in values),"下载量缺失或为负数")
        return values
    values = read(end,14)
    week, prev = sum(values[:7]),sum(values[7:])
    # npm 仅返回最近 30 天，跨来源对齐周末日时保留各自月窗口的截止日。
    month_end = date.fromisoformat(max(daily))
    return dict(window_end=str(end),weekly_downloads=week,previous_week=prev,
                month_end=str(month_end),downloads_30d=sum(read(month_end,30)),wow_pct=bm.change(week,prev))


def fetch(old, stamp):
    packages, errors, series = {}, {}, {}
    blocked = False
    today = date.fromisoformat(stamp[:10])
    for name in bm.AGENTS:
        npm = name==bm.AGENTS[0]
        url = NPM if npm else PYPI+name+"/recent"
        previous = old.get("packages",{}).get(name,{})
        row = None
        try:
            if blocked and not npm:
                raise ValueError("PyPI Stats 已限流，本轮停止请求")
            data = bm.pm.request(url)
            bm.check(data["package"]==name,"下载量包名不符")
            if npm:
                daily = {r["day"]:r["downloads"] for r in data["downloads"]}
                bm.check(len(daily)==len(data["downloads"]) and max(daily)==data["end"],"npm 日期异常")
            else:
                values = data["data"]
                week, month = values["last_week"],values["last_month"]
                bm.check(bm.count(week) and bm.count(month) and month>=week,"PyPI 近期下载量异常")
                row = dict(weekly_downloads=week,downloads_30d=month,previous_week=None,wow_pct=None)
                detail = PYPI+name+"/overall?mirrors=false"
                history = bm.pm.request(detail)
                daily = {r["date"]:r["downloads"] for r in history["data"] if r["category"]=="without_mirrors"}
                bm.check(history["package"]==name and daily,"PyPI 缺少去镜像日明细")
            end = date.fromisoformat(max(daily))
            bm.check(0 < (today-end).days <= 4,"下载统计日期超出可用范围")
            computed = windows(daily,end)
            if not npm:
                computed.update(recent_week=week,recent_month=month,history_url=detail)
            row = computed
            series[name] = daily
        except Exception as exc:
            if isinstance(exc, HTTPError) and exc.code==429 and not npm:
                blocked = True
            errors[name] = bm.pm.reason(exc)
        if row is None:
            packages[name] = bm.pm.unavailable(previous,errors[name],url)
        else:
            packages[name] = dict(row,status="ok",stale=False,fetched_at=stamp,
                                  source_url=url,source_error=errors.get(name))
    fresh = [r for r in packages.values() if r["status"]=="ok"]
    bm.check(fresh,str(errors))
    end = None
    if len(series)==len(fresh):
        end = min(max(daily) for daily in series.values())
        for name,daily in series.items():
            packages[name].update(windows(daily,date.fromisoformat(end)))
    covered = sum(r["weekly_downloads"] for r in fresh)
    total = covered if len(fresh)==len(bm.AGENTS) else None
    prior = sum(r["previous_week"] for r in fresh) if total is not None and end else None
    wow = bm.change(total,prior)
    note = f"周下载 · {len(fresh)}/{len(bm.AGENTS)} 包"
    if wow is not None:
        note += f" · 环比 {wow:+.2f}%"
    return dict(packages=packages,window_end=end,weekly_subtotal=covered,total_weekly_downloads=total,
                previous_week=prior,wow_pct=wow,status="partial" if errors else "ok",source_error=errors or None,
                signal_level="unknown" if errors else "normal",value=f"{covered:,} 次",summary_note=note)


if __name__ == "__main__":
    item = bm.collect("D12",NPM,fetch)
    point = bm.agent_point(item)
    if point:
        from run_all_collectors import archive, local_day
        archive({"D12":(local_day(point["observed_at"]),point)}, bm.pm.OUTPUT_DIR)
