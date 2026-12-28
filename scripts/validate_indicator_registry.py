"""只读校验全站指标及其本地数据引用。"""

import json
import math
from collections import Counter
from datetime import date
from pathlib import Path
from statistics import median

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

OUTPUT = Path(__file__).resolve().parents[1] / "output"
LAYERS = {"D": "downstream", "M": "midstream", "U": "upstream"}
CORE = {"core_contradiction", "frequency", "source", "alt_edge", "timing_type", "timing_label", "timing_reason"}
TIMING = {"leading":"前瞻指标", "coincident":"同步指标"}
FIELDS = CORE | {"id", "layer", "name", "status", "automation_level", "data_ref", "trend_series"}
AUTOMATION = {"全自动", "极易自动化", "易自动化", "中度自动化", "半自动"}
LIVE = {
    **{key:name+".json#/"+name for key,name in bm.SOURCES.items()},
    "D1": "downstream_metrics.json#/sdk_downloads",
    "D2": "downstream_metrics.json#/ai_cves",
    "D3": "downstream_metrics.json#/app_store",
    "D4": "downstream_metrics.json#/vscode",
    "M1": "live_metrics.json#/status_pages",
    "M2": "live_metrics.json#/openrouter",
    "M3": "live_metrics.json#/vast_ai",
    "M5": "hyperscaler_metrics.json#/hiring",
    "M6": "hyperscaler_metrics.json#/api_pricing",
    "U1": "upstream_metrics.json#/tsmc",
    "U2": "upstream_supply_chain.json#/liquid_cooling",
    "U3": "upstream_supply_chain.json#/interconnect",
    "U4": "grid_queue_metrics.json#/grid_queue",
}
BENCHMARK = {"U5": "physical_infra", "U6": "hbm"}


def read(name):
    return json.loads((OUTPUT / name).read_text(encoding="utf-8"))


def validate_pulse(key, item):
    if not item.get("fetched_at"):
        raise ValueError(f"{key} 尚无有效快照")
    if key == "M5":
        counts = item["counts"]
        if (not counts or not counts.keys() <= {"AWS", "Microsoft", "Google", "Meta"}
                or any(n != len(item["vendors"][k]["positions"]) for k, n in counts.items())
                or sum(counts.values()) != item["total_jobs"]):
            raise ValueError("M5 厂商范围、去重岗位数或合计异常")
    elif key == "M6":
        if (len(item["prices"]) != 4 or item["total_models"] < 4 or not 0 <= item["free_models"] <= item["total_models"]
                or item["free_pct"] != round(100 * item["free_models"] / item["total_models"], 2)):
            raise ValueError("M6 样本数量或免费占比异常")
        for side in ("input", "output"):
            quotes = [r[side+"_usd"] for r in item["prices"].values()]
            if (not all(math.isfinite(v) and v >= 0 for v in quotes)
                    or item[side+"_mean_usd"] != round(sum(quotes)/len(quotes), 8)
                    or item[side+"_median_usd"] != round(median(quotes), 8)):
                raise ValueError(f"M6 {side} 价格统计异常")
    else:
        grids = item["grids"]
        e = grids["ERCOT"]
        if e.get("fetched_at"):
            q, actual = e["queue_gw"], e["energized_gw"]
            if (not q or q != e["submitted_gw"] or e["eligibility_rate_pct"] != round(100*e["eligible_gw"]/q,2)
                    or any(v is not None and not 0 <= v <= q for v in (actual,e["approved_gw"]))
                    or e["energization_rate_pct"] != (None if actual is None else round(100*actual/q,2))
                    or (actual is None and not e.get("source_error"))):
                raise ValueError("U4 参审、资格或通电容量与转化率不一致")
        if not any(row.get("fetched_at") for row in grids.values()):
            raise ValueError("U4 缺少有效报告")
        for name, field in (("ERCOT", "eligible_gw"), ("PJM", "utilities")):
            row = grids[name]
            if row.get("fetched_at"):
                date.fromisoformat(row["report_date"])
                if not row.get("source_url") or not math.isfinite(row[field]) or row[field] < 0:
                    raise ValueError(f"U4 {name} 官方读数或链接缺失")
            elif not row.get("source_error"):
                raise ValueError(f"U4 {name} 缺少异常说明")


def validate():
    rows = read("indicator_registry.json")
    expected = set(LIVE) | set(BENCHMARK) | {"D5", "D6", "M4"}
    degraded = []
    if not isinstance(rows, list) or len(rows) != len(expected) or {r["id"] for r in rows} != expected:
        raise ValueError("编号必须为 D1–D15、M1–M10、U1–U13，且各出现一次")

    # data_ref 是相对注册表的文件名加 JSON Pointer。按基准 ID 核对数组位置，防止重排后错引。
    benchmarks = read("upstream_benchmarks.json")
    for row in rows:
        key = row["id"]
        status = "live" if key in LIVE else "benchmark" if key in BENCHMARK else "pending"
        if set(row) != FIELDS or row["trend_series"] != []:
            raise ValueError(f"{key} 字段或预留趋势数组不符合约定")
        if row["layer"] != LAYERS[key[0]] or row["status"] != status:
            raise ValueError(f"{key} 层级或状态错误")
        if row["automation_level"] not in AUTOMATION or (
                key in ({"D3", "D4", "M5", "M6", "U2", "U3", "U4"} | set(bm.SOURCES)) and row["automation_level"] != "全自动"):
            raise ValueError(f"{key} 自动化等级错误")
        for field in CORE | {"name"}:
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"{key}.{field} 不能为空")

        if TIMING.get(row["timing_type"]) != row["timing_label"] or len(row["timing_reason"].splitlines()) != 1:
            raise ValueError(f"{key} 前瞻或同步类型、标签或说明不符合约定")
        ref = row["data_ref"]
        if key in BENCHMARK:
            indices = [i for i, b in enumerate(benchmarks)
                       if b["id"] == BENCHMARK[key] and b["status"] == "benchmark"]
            if len(indices) != 1 or ref != f"upstream_benchmarks.json#/{indices[0]}":
                raise ValueError(f"{key} 基准引用错误，应指向 {BENCHMARK[key]}")
        elif ref != LIVE.get(key):
            raise ValueError(f"{key} data_ref 应为 {LIVE.get(key)!r}")
        elif key in LIVE:
            name, field = ref.split("#/")
            item = read(name).get(field)
            if not item:
                raise ValueError(f"{key} 引用目标缺失或为空，{ref}")
            if key == "M3":
                if item.get("stale"):
                    bm.check(item.get("source_error"), "M3 沿用历史时缺失原因")
                    degraded.append("M3=unavailable")
                else:
                    if __package__:
                        from .run_all_collectors import midstream_point, local_day
                    else:
                        from run_all_collectors import midstream_point, local_day
                    _, values = midstream_point("vast_ai", item)
                    point = read("history_snapshots.json").get(local_day(item["updated_at"]), {}).get(key, {})
                    bm.check(point.get("observed_at") == item["updated_at"] and point.get("snapshot") == item
                             and all(k in point and point[k] == v for k,v in values.items()), "M3 日归档与快照不一致")
                    if item.get("source_error"):
                        degraded.append("M3=partial")
            if key in bm.SOURCES:
                bm.validate(key, item)
                if item["status"] != "ok":
                    degraded.append(key+"="+item["status"])
                if key in bm.ARCHIVERS:
                    point = bm.ARCHIVERS[key](item)
                    if point:
                        day = bm.datetime.fromisoformat(point["observed_at"]).astimezone().date().isoformat()
                        if read("history_snapshots.json").get(day,{}).get(key) != point:
                            raise ValueError(key+" 日归档与最新有效快照不一致")
            if key in ("M5", "M6", "U4"):
                validate_pulse(key, item)
                if item["status"] != "ok":
                    degraded.append(key+"="+item["status"])
            if key == "D3" and (not item.get("fetched_at") or item["seats"] != len(item["apps"])
                                or item["best_rank"] != min((a["rank"] for a in item["apps"]), default=None)):
                raise ValueError("D3 缺少有效榜单或名次不一致")
            if key == "D4" and (not item.get("fetched_at") or len(item["plugins"]) != 5
                                or item["total_installs"] != sum(p["installs"] for p in item["plugins"].values())
                                or not all(0 <= p["rating"] <= 5 for p in item["plugins"].values())):
                raise ValueError("D4 插件数量、安装数或评分不完整")
            if key in ("U2", "U3"):
                for code in (("3017", "3324") if key == "U2" else ("2383",)):
                    company = item["companies"][code]
                    if (not company.get("fetched_at") or company["months"][-1] != company["ym"] or
                            len(company["months"]) != len(company["trend_series"]) or
                            company["trend_series"][-1] != company["revenue_ntd"] / 1e8 or
                            any(company.get(k) is None for k in ("yoy_pct", "mom_pct"))):
                        raise ValueError(f"{key} {code} 缺少完整月报")

    print(f"output/indicator_registry.json  总计 {len(rows)} 条")
    layers = Counter(row["layer"] for row in rows)
    statuses = Counter(row["status"] for row in rows)
    print(" / ".join(f"{k} {layers[k]} 条" for k in LAYERS.values()))
    print(" / ".join(f"{k} {statuses[k]} 条" for k in ("live", "benchmark", "pending")))
    print(f"核心矛盾、频率、来源、另类点均非空  {len(rows)}/{len(rows)}")
    print(" / ".join(f"{label} {sum(r['timing_label']==label for r in rows)} 条" for label in TIMING.values()))
    if degraded:
        print("来源降级（仅验证缺测结构，不算采集成功） " + " / ".join(degraded))
    print(f"通过  每条严格 {len(FIELDS)} 个字段，编号唯一，趋势数组为空，"
          f"{statuses['live'] + statuses['benchmark']} 个引用有效，{statuses['pending']} 个待接入引用为 null")


if __name__ == "__main__":
    validate()
