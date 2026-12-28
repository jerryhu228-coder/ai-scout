"""串行采集、按本机日历日归档有效读数，校验注册表并同步 JSON 到 GitHub。"""

import fcntl
import json
import logging
import math
import os
import shutil
import subprocess
import sys
import time
from datetime import date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import batch_metrics as bm
    from . import pulse_metrics as pm
    from .live_metrics import save_metrics
    from .fetch_downstream_apps import PLUGINS
    from .fetch_supply_chain import GROUPS
else:
    import batch_metrics as bm
    import pulse_metrics as pm
    from live_metrics import save_metrics
    from fetch_downstream_apps import PLUGINS
    from fetch_supply_chain import GROUPS

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output"
LOGS = ROOT / "logs"
PULSE_JOBS = (
    ("fetch_hyperscaler_alt.py", "hyperscaler_metrics.json", ("hiring", "api_pricing"), 300),
    ("fetch_grid_queue.py", "grid_queue_metrics.json", ("grid_queue",), 150),
)
BATCH_JOBS = tuple((f"fetch_{name}.py", name+".json", (name,), 150)
                   for name in bm.SOURCES.values())
JOBS = BATCH_JOBS + PULSE_JOBS + (
    ("fetch_downstream_apps.py", "downstream_metrics.json", ("app_store", "vscode"), 90),
    ("fetch_supply_chain.py", "upstream_supply_chain.json", tuple(GROUPS), 120),
    ("fetch_status_pages.py", "live_metrics.json", ("status_pages",), 120),
    ("fetch_openrouter_vast.py", "live_metrics.json", ("openrouter", "vast_ai"), 120),
    ("fetch_tsmc_monthly.py", "upstream_metrics.json", ("tsmc",), 90),
    ("fetch_downstream_alt.py", "downstream_metrics.json", ("sdk_downloads", "ai_cves"), 600),
)
LOG = logging.getLogger("ai_scout")


def setup_logging():
    LOGS.mkdir(exist_ok=True)
    handler = RotatingFileHandler(LOGS / "collector.log", maxBytes=1024 * 1024,
                                  backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler(sys.stdout)],
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S %z")


def read(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} 顶层应为对象")
    return value


def midstream_point(key, item):
    """返回要归档的核心读数。缺失和合法的零必须区分。"""
    if key == "status_pages":
        vendors = {row["vendor"]: row for row in item}
        counts = {}
        for vendor in ("OpenAI", "Anthropic"):
            row = vendors[vendor]
            hits = row["api_load_hits_7d"]
            if row.get("error") or type(hits) is not int or hits < 0:
                raise ValueError(f"{vendor} {row.get('error') or '缺少负载命中数'}")
            counts[vendor.lower() + "_hits_7d"] = hits
        return "M1", counts
    if key == "openrouter":
        pct, total = item.get("high_price_pct"), item.get("total_models")
        top = (item.get("top_models") or [None])[0]
        if not (type(pct) in (int, float) and 0 <= pct <= 100 and type(total) is int and total > 0
                and isinstance(top, str) and top.strip()):
            raise ValueError(item.get("error") or "模型价格、总数或周榜缺失")
        return "M2", {"high_price_pct": pct, "total_models": total, "top_model": top}
    if item.get("stale"):
        raise ValueError(item.get("source_error") or "沿用历史 GPU 快照")
    radar = item.get("h100", {})
    h100 = radar.get("median_dph_usd")
    b200 = item.get("gpus", {}).get("B200", {}).get("median_dph_usd")
    count = item.get("available_count")
    available = radar.get("available_count")
    floor = radar.get("min_dph_usd")
    if (not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in (h100, floor))
            or floor > h100 or not bm.count(count) or not bm.count(available) or not 0 < available <= count
            or (b200 is not None and not (math.isfinite(b200) and b200 > 0))):
        raise ValueError(item.get("error") or "GPU 中位价或可租卡数缺失")
    total, busy = radar.get("total_count"), radar.get("rented_count")
    if total is None:
        bm.check(item.get("source_error") and busy is None and radar.get("idle_rate_pct") is None
                 and radar.get("rental_rate_pct") is None, "M3 缺分母时不可报告租用率")
    else:
        bm.check(bm.count(busy) and total == busy + available
                 and radar["idle_rate_pct"] == round(100*available/total, 2)
                 and radar["rental_rate_pct"] == round(100*busy/total, 2), "M3 H100 卡数与租用率不一致")
    fields = ("median_dph_usd","min_dph_usd","available_count","total_count","rented_count","idle_rate_pct","rental_rate_pct")
    return "M3", {**{"h100_"+k:radar[k] for k in fields}, "b200_median_dph_usd":b200, "available_count":count}


def daily_point(key, item):
    if key not in ("app_store", "vscode"):
        return midstream_point(key, item)
    if not item.get("fetched_at") or item.get("stale") or item.get("error"):
        raise ValueError(item.get("error") or "无新快照")
    if key == "app_store":
        ranks = [row["rank"] for row in item["apps"]]
        best = min(ranks, default=None)
        if (item["seats"] != len(ranks) or item["best_rank"] != best or
                any(type(r) is not int or not 1 <= r <= 100 for r in ranks)):
            raise ValueError("榜单名次与席位数不一致")
        return "D3", {"seats": len(ranks), "best_rank": best}
    plugins = item["plugins"]
    counts = [plugins[k]["installs"] for k in PLUGINS]
    if (any(type(v) is not int or v < 0 for v in counts) or sum(counts) != item["total_installs"]
            or not all(0 <= plugins[k]["rating"] <= 5 for k in PLUGINS)):
        raise ValueError("插件样本不完整")
    return "D4", {"total_installs": sum(counts), "plugins": plugins}


def supply_group(key, item, old, points, failures):
    """逐公司核验及降级。月报按所属月份绘图，日归档只留当天成功观察的公司。"""
    group, values = {}, {}
    for code, name in GROUPS[key].items():
        row = item.get("companies", {}).get(code, {})
        try:
            if not row.get("fetched_at") or row.get("stale"):
                raise ValueError(row.get("error") or item.get("error") or "无新月报")
            if (row["months"][-1] != row["ym"] or len(row["months"]) != len(row["trend_series"])
                    or row["trend_series"][-1] != row["revenue_ntd"] / 1e8
                    or not all(math.isfinite(row[k]) for k in ("yoy_pct", "mom_pct"))):
                raise ValueError("月报序列不完整")
            values[code] = {k: row[k] for k in ("ym", "revenue_ntd", "yoy_pct", "mom_pct")}
            group[code] = row
            LOG.info("%s %s %s 营收 NT$%s 同比 %+.2f%% 环比 %+.2f%%", code, name, row["ym"],
                     f"{row['revenue_ntd']:,}", row["yoy_pct"], row["mom_pct"])
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            failures[code] = str(exc)
            saved = old.get("companies", {}).get(code, {})
            group[code] = dict(saved, name=name, error=str(exc), stale=bool(saved.get("fetched_at")))
    if values:
        stamp = group[next(iter(values))]["fetched_at"]
        points["U2" if key == "liquid_cooling" else "U3"] = (local_day(stamp), values)
    errors = [f"{code} {r['error']}" for code, r in group.items() if r.get("error")]
    return {"companies": group, "error": " / ".join(errors) or None}


def local_day(stamp):
    observed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if observed.tzinfo is None:
        raise ValueError("抓取时间缺少时区")
    return observed.astimezone().date().isoformat()


def observed_point(stamp, values, snapshot):
    """保留同批明细，主文件回退时可恢复整张卡，避免不同时间的字段混算。"""
    return local_day(stamp), dict(values, observed_at=stamp, snapshot=snapshot)


def publish(path, data):
    """在目标目录内完成原子替换，回读确认再记录成功。"""
    temp = path.with_suffix(".publish.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
                    + "\n", encoding="utf-8")
    temp.replace(path)
    if read(path) != data:
        raise ValueError(f"{path.name} 回读不一致")


def archive(points, output=OUTPUT):
    path = output / "history_snapshots.json"
    days = read(path) if path.exists() else {}
    for day, row in days.items():
        if date.fromisoformat(day).isoformat() != day or not isinstance(row, dict):
            raise ValueError(f"归档格式异常，保留原文件 {day}")
    # 日期作为唯一键。仅合并本轮成功的指标，失败时不把旧值复制到下一天。
    for metric, (day, values) in points.items():
        row = days.setdefault(day, {})
        if metric in ("U2", "U3", "U4"):
            row.setdefault(metric, {}).update(values)
        else:
            row[metric] = values
    publish(path, dict(sorted(days.items())))
    LOG.info("archive %s 更新 %s，累计 %d 天", path.name,
             ", ".join(f"{k}@{v[0]}" for k, v in points.items()) or "无", len(days))


def execute(script, timeout, stage=None):
    env = os.environ.copy()
    if stage is not None:
        env["AI_SCOUT_OUTPUT_DIR"] = str(stage)
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / script)], cwd=ROOT,
                            capture_output=True, encoding="utf-8", errors="replace",
                            timeout=timeout, env=env)
    if result.returncode:
        message = (result.stderr or result.stdout).strip()[-600:]
        raise RuntimeError(f"exit={result.returncode} {message}")
    return result.stdout


def pulse_point(key, item):
    if key == "hiring":
        counts = item["counts"]
        if (not counts or any(type(n) is not int or n < 0 for n in counts.values())
                or sum(counts.values()) != item["total_jobs"]):
            raise ValueError("招聘统计与分项不一致")
        return "M5", {"total_jobs": item["total_jobs"], "counts": counts}
    if key == "api_pricing":
        fields = ("input_mean_usd", "output_mean_usd", "input_median_usd", "output_median_usd",
                  "free_models", "free_pct", "total_models", "prices")
        if len(item["prices"]) != 4 or not all(math.isfinite(item[f]) and item[f] >= 0 for f in fields[:-1]):
            raise ValueError("旗舰模型定价样本不完整")
        return "M6", {f: item[f] for f in fields}
    values = {}
    for grid, field in (("ERCOT", "eligible_gw"), ("PJM", "utilities")):
        data = item["grids"][grid]
        if data.get("status") == "ok" and not data.get("stale"):
            date.fromisoformat(data["report_date"])
            if not math.isfinite(data[field]) or data[field] < 0:
                raise ValueError(f"{grid} 读数异常")
            values[grid.lower()+"_"+field] = data[field]
            values[grid.lower()+"_report_date"] = data["report_date"]
            if grid == "ERCOT":
                for name in ("queue_gw","approved_gw","energized_gw","energization_rate_pct","eligibility_rate_pct"):
                    if data.get(name) is not None:
                        values["ercot_"+name] = data[name]
    if not values:
        raise ValueError("无本轮成功的电网披露")
    return "U4", values


def already_collected():
    """同日补采时保护已发布的十项读数，检查日期与两个周度数据的实际抓取时间。"""
    history = OUTPUT / "history_snapshots.json"
    downstream = OUTPUT / "downstream_metrics.json"
    if not history.exists() or not downstream.exists():
        return False
    today = date.today().isoformat()
    row = read(history).get(today, {})
    weekly = read(downstream)
    return (all(row.get(k) for k in ("M1","M2","M3","D3","D4","U1","U2","U3"))
            and all(weekly.get(k, {}).get("fetched_at") and not weekly[k].get("stale")
                    and local_day(weekly[k]["fetched_at"]) == today for k in ("sdk_downloads", "ai_cves")))


def collect_batch(script, path, key, timeout, points):
    metric = next(k for k,v in bm.SOURCES.items() if v == key)
    previous = read(path) if path.exists() else {}
    with TemporaryDirectory(prefix="ai-scout-batch-") as work:
        staged = Path(work) / path.name
        if path.exists():
            shutil.copyfile(path, staged)
        # 只移入当前指标需要的历史基准或同源限流标记。
        context = {"D7":"history_snapshots.json","M11":"history_snapshots.json","D17":"sec_ai_8k.json"}.get(metric)
        if context and (OUTPUT / context).exists():
            shutil.copyfile(OUTPUT / context, staged.parent / context)
        try:
            execute(script, timeout, work)
            data = read(staged)
            item = data[key]
            bm.validate(metric, item)
        except (subprocess.TimeoutExpired, RuntimeError, OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            item = bm.failed(previous.get(key, {}), pm.reason(exc))
            data = {**previous, key:item, "updated_at":pm.timestamp()}
        publish(path, data)
        if metric in bm.ARCHIVERS:
            point = bm.ARCHIVERS[metric](item)
            if point:
                points[metric] = (local_day(point["observed_at"]), point)
        if item["status"] != "ok":
            raise ValueError(f"{metric} {item['status']} · {item['source_error']}")
        LOG.info("%s %s %s", metric, item["value"], item["summary_note"])


def collect(script, filename, keys, timeout, points):
    # 子进程只在临时目录写数据，退出异常、超时、输出损坏均不发布。
    path = OUTPUT / filename
    if keys[0] in bm.SOURCES.values():
        return collect_batch(script, path, keys[0], timeout, points)
    pulse = filename in {job[1] for job in PULSE_JOBS}
    live = filename == "live_metrics.json"
    with TemporaryDirectory(prefix="ai-scout-collect-") as work:
        staged = Path(work) / filename
        if not live and path.exists():
            shutil.copyfile(path, staged)  # 保留 U1/D1/D2 原有的单项降级逻辑。
        if pulse and (OUTPUT / "history_snapshots.json").exists():
            shutil.copyfile(OUTPUT / "history_snapshots.json", staged.parent / "history_snapshots.json")
        previous = read(path) if path.exists() else {}
        try:
            result = execute(script, timeout, work)
            data = read(staged)
        except (subprocess.TimeoutExpired, RuntimeError, OSError, ValueError) as exc:
            result = ""
            data = {key: {"error": str(exc)} for key in keys}
        if script == "fetch_tsmc_monthly.py" and result.startswith("英文月报不可用"):
            LOG.warning("%s %s", script, result.splitlines()[0])
        valid, new_points, failures = {}, {}, {}
        for key in keys:
            try:
                item = data.get(key, {})
                if key == "status_pages" and not isinstance(item, list):
                    raise ValueError(item.get("error") or "状态页列表缺失")
                if pulse:
                    if key == "hiring":
                        # 多厂商来源在 vendors 下，恢复抓取后保留聚合层的可空字段。
                        item.setdefault("source_url", None)
                    if item.get("status") == "unavailable":
                        failures[key] = str(item["source_error"])
                        valid[key] = item
                        continue
                    if not item.get("fetched_at") or item.get("stale"):
                        raise ValueError(item.get("error") or "无新快照")
                    metric, values = pulse_point(key, item)
                    new_points[metric] = (local_day(item["fetched_at"]), values)
                    LOG.info("%s %s", metric, json.dumps(values, ensure_ascii=False))
                    if item.get("source_error"):
                        LOG.warning("%s 部分来源异常 %s", metric, item["source_error"])
                elif key in GROUPS:
                    item = supply_group(key, item, previous.get(key, {}), new_points, failures)
                elif live or key in ("app_store", "vscode"):
                    metric, values = daily_point(key, item)
                    if key == "status_pages":
                        for site in item:
                            site.setdefault("stale", False)
                    stamp = (data["status_pages_updated_at"] if key == "status_pages" else
                             item["updated_at"] if live else item["fetched_at"])
                    new_points[metric] = observed_point(stamp, values, item) if live else (local_day(stamp), values)
                    if metric.startswith("D"):
                        LOG.info("%s %s", metric, json.dumps(values, ensure_ascii=False))
                else:
                    expected = {"tsmc": 6, "sdk_downloads": 8, "ai_cves": 4}[key]
                    if (not item.get("fetched_at") or item.get("stale") or
                            (key == "tsmc" and item.get("error")) or len(item["trend_series"]) != expected):
                        raise ValueError(item.get("error") or "缺少完整趋势")
                    if key == "tsmc":
                        new_points["U1"] = observed_point(item["fetched_at"], item["monthly"][-1], item)
                valid[key] = item
                if isinstance(item, dict) and item.get("error"):
                    LOG.warning("%s %s 来源提示 %s", script, key, item["error"])
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                failures[key] = str(exc)
        if live:
            # 降级不推进原抓取时间，也不让失败来源抹掉成功来源的字段。
            stamp = data["updated_at"] if valid else previous.get("updated_at")
            for key, error in failures.items():
                if key == "status_pages":
                    valid[key] = [dict(r, stale=True, error=error) for r in previous.get(key, [])]
                    valid["status_pages_updated_at"] = previous.get("status_pages_updated_at", stamp)
                else:
                    valid[key] = dict(previous.get(key, {}), stale=True, error=error)
                    if key == "vast_ai":
                        valid[key]["source_error"] = error
            save_metrics(path, stamp, **valid)
        else:
            # 仅发布本任务负责的字段，D1/D2 与 D3/D4 共享文件。
            for key, error in failures.items():
                if key in keys:
                    old = previous.get(key, {})
                    if pulse:
                        valid.setdefault(key, pm.unavailable(old, error))
                        continue
                    valid[key] = {**old, "error": error}
                    if key != "tsmc":
                        valid[key]["stale"] = bool(old.get("fetched_at"))
            if data.get("updated_at"):
                valid["updated_at"] = data["updated_at"]
            publish(path, {**previous, **valid})
        points.update(new_points)
        if failures:
            detail = " / ".join(f"{key} {error}" for key, error in failures.items())
            raise ValueError("已保留上次成功快照 · " + detail)


def step(name, action, *args):
    started = time.monotonic()
    LOG.info("START %s", name)
    try:
        action(*args)
    except Exception as exc:
        LOG.error("FAILED %s %.2fs %s", name, time.monotonic() - started, exc)
        return False
    LOG.info("OK %s %.2fs", name, time.monotonic() - started)
    return True


def validate():
    LOG.info("%s", execute("validate_indicator_registry.py", 30).strip().replace("\n", " | "))


def sync_output():
    """用钥匙串无交互推送，仅提交 output 直属的 JSON，保留其他暂存内容。"""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/usr/bin/false",
               SSH_ASKPASS="/usr/bin/false", GCM_INTERACTIVE="Never")

    def git(*args):
        return subprocess.run(["/usr/bin/git", *args], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, text=True, timeout=90, check=True).stdout.strip()

    if git("branch", "--show-current") != "main":
        raise RuntimeError("当前分支不是 main，跳过自动提交和推送")
    files = ":(glob)output/*.json"
    git("add", "--", files)
    if not git("diff", "--cached", "--name-only", "--", files):
        LOG.info("output/*.json 无变动，跳过提交和推送")
        return
    message = f"chore: daily data update {date.today().isoformat()}"
    LOG.info("%s", git("commit", "--only", "-m", message, "--", files))
    git("push", "origin", "main")


def main():
    setup_logging()
    OUTPUT.mkdir(exist_ok=True)
    # 防止手动运行与 launchd 同时写同一批快照。进程结束会自动释放锁。
    with (LOGS / "collector.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.warning("SKIP 已有采集任务在运行")
            return 1
        start = time.monotonic()
        LOG.info("BEGIN pid=%s", os.getpid())
        points = {}
        jobs = JOBS
        if ("--refresh-all" not in sys.argv and already_collected()
                and all((OUTPUT / job[1]).exists() for job in BATCH_JOBS)):
            LOG.info("既有 10 项今日已采集完成，保留原数据，刷新 M5/M6/U4 与扩展指标")
            jobs = BATCH_JOBS + PULSE_JOBS
        with TemporaryDirectory(prefix="ai-scout-tw-") as cache:
            os.environ["AI_SCOUT_TW_CACHE"] = cache
            try:
                results = [step(job[0], collect, *job, points) for job in jobs]
            finally:
                del os.environ["AI_SCOUT_TW_CACHE"]
        results.append(step("history_snapshots.json", archive, points))
        results.append(step("validate_indicator_registry.py", validate))
        results.append(step("GitHub 同步 output/*.json", sync_output))
        LOG.info("END %s 成功 %d/%d 耗时 %.2fs", "OK" if all(results) else "FAILED",
                 sum(results), len(results), time.monotonic() - start)
        return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
