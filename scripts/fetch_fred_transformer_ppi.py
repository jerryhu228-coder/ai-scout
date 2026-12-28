"""U9 · FRED 电力与特种变压器制造业 PPI，未经季调。"""
import csv
from datetime import date

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

SERIES = "PCU335311335311"
URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="+SERIES


def fetch(old, stamp):
    text = bm.pm.fetch_bytes(URL, "text/csv").decode("utf-8-sig")
    values = {}
    for row in csv.DictReader(text.splitlines()):
        day = date.fromisoformat(row.get("observation_date") or row["DATE"])
        if row[SERIES] in ("", "."):
            continue
        ym = day.strftime("%Y-%m")
        bm.check(day.day == 1 and ym not in values and day <= date.today(), "FRED 观测日期异常")
        values[ym] = float(row[SERIES])
    ym = max(values)
    dates = bm.months(ym,24)
    data = [values[m] for m in dates]
    yoy, mom = (bm.change(data[-1],data[i]) for i in (-13,-2))
    return dict(series_id=SERIES, ym=ym, months=dates, trend_series=data, index=data[-1],
                yoy_pct=yoy, mom_pct=mom, value=f"{data[-1]:.3f}",
                summary_note=f"{ym} · 同比 {yoy:+.2f}% · 环比 {mom:+.2f}%")


if __name__ == "__main__":
    bm.collect("U9", URL, fetch)
