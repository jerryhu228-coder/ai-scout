"""D11 · 上银、直得月报与公开 LeRobot 模型的近 30 天更新数。"""
from datetime import datetime, timedelta

if __package__:
    from . import batch_metrics as bm, fetch_tw_cowos_asic as taiwan
else:
    import batch_metrics as bm
    import fetch_tw_cowos_asic as taiwan

URL = "https://huggingface.co/api/models?search=lerobot&sort=lastModified&direction=-1&limit=1000&full=true"


def activity(stamp):
    rows = bm.pm.request(URL)
    bm.check(isinstance(rows, list) and 0 < len(rows) <= 1000, "LeRobot 模型列表为空或格式异常")
    start = datetime.fromisoformat(stamp)-timedelta(days=30)
    models = {}
    for r in rows:
        name = r["id"]
        ts = datetime.fromisoformat(r["lastModified"])
        bm.check(name and name not in models and ts.tzinfo, "模型标识重复或更新时间无时区")
        models[name] = ts
    public = [r for r in rows if r["private"] is False and not r.get("gated")]
    active = sum(models[r["id"]] >= start for r in public)
    capped = len(rows) == 1000 and min(models.values()) >= start
    value = ("≥" if capped else "") + f"{active:,} 个"
    return dict(active_models_30d=active, sample_size=len(rows), public_models=len(public),
                lower_bound=capped, window_start=start.isoformat(), window_end=stamp,
                value=value, summary_note="LeRobot 30 天内更新 "+value)


def fetch(old, stamp):
    return taiwan.paired("D11", old, stamp, URL, lambda: activity(stamp))


if __name__ == "__main__":
    item = bm.collect("D11", taiwan.tw.TWSE, fetch)
    point = bm.robotics_point(item)
    if point:
        from run_all_collectors import archive, local_day
        archive({"D11":(local_day(point["observed_at"]),point)}, bm.pm.OUTPUT_DIR)
