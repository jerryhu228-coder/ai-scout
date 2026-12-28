#!/usr/bin/env python3
"""AI Scout 数据校验与清洗格式化工具。

独立于前端页面与在线采集脚本，仅负责：
1. validate  : 只读校验 output/ 下全部看板 JSON 的格式、枚举、衍生字段与交叉引用；
2. corpus    : 清洗、打标并增量/全量生成 tagged_corpus_v1.json 与 dropped_audit.csv；
3. metrics   : 清洗并格式化上/中/下游景气度指标与日度历史归档 JSON；
4. watchlist : 清洗公司主表与季度快照，自动按前端口径重算 Q Score。

仅依赖 Python 标准库（兼容 Python 3.9+）；读取 .xlsx 时按需加载 openpyxl。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import shutil
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "output"

# ---------------------------------------------------------------------------
# 项目核心常量与契约定义（与前端 web/*.js 及既有脚本保持一致）
# ---------------------------------------------------------------------------

SIGNAL_LEVELS = {"normal", "elevated", "high", "unknown"}
REGISTRY_LAYERS = {"D": "downstream", "M": "midstream", "U": "upstream"}
REGISTRY_CORE_FIELDS = {"core_contradiction", "frequency", "source", "alt_edge"}
REGISTRY_FIELDS = REGISTRY_CORE_FIELDS | {
    "id",
    "layer",
    "name",
    "status",
    "automation_level",
    "data_ref",
    "trend_series",
}
REGISTRY_AUTOMATION = {"全自动", "极易自动化", "易自动化", "中度自动化", "半自动"}
REGISTRY_LIVE_REFS = {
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
REGISTRY_BENCHMARK_IDS = {"U5": "physical_infra", "U6": "hbm"}

SUPPLY_GROUPS = {
    "liquid_cooling": {"3017": "奇鋐", "3324": "双鸿"},
    "interconnect": {"2383": "台光电"},
}
SUPPLY_CODE_TO_GROUP = {
    code: (group, name)
    for group, mapping in SUPPLY_GROUPS.items()
    for code, name in mapping.items()
}

SDK_PACKAGES = ("openai", "@anthropic-ai/sdk", "@modelcontextprotocol/sdk", "langchain")
VSCODE_PLUGINS = {
    "GitHub.copilot": "GitHub Copilot",
    "saoudrizwan.claude-dev": "Cline",
    "RooVeterinaryInc.roo-cline": "Roo Code",
    "Continue.continue": "Continue",
    "Codeium.codeium": "Windsurf (Codeium)",
}
APP_STORE_SAMPLE = {
    "6448311069": "ChatGPT",
    "6473753684": "Claude",
    "1668000334": "Perplexity",
    "6670324846": "Grok",
    "6446376937": "niji・journey (Midjourney)",
    "1671705818": "Character.AI",
    "1640745955": "Poe",
    "6480136315": "Suno",
    "1500855883": "CapCut",
    "6477489729": "Google Gemini",
}

WATCHLIST_STAGES = {
    "YC_Standard": "YC 标准轮",
    "Seed": "种子轮",
    "Series_A": "A 轮",
    "Series_B+": "B 轮及以上",
    "Acquired": "已收购",
    "Dead": "已停运",
}
WATCHLIST_PRICING = {
    "Waitlist": "等候名单",
    "Book_Demo_Only": "仅预约演示",
    "Public_Pricing_Page": "公开定价",
    "Self_Serve_PayPerUse": "自助按量付费",
}
WATCHLIST_VERTICALS = {
    "Equipment": "设备",
    "Manufacturing": "制造",
    "Construction": "建筑",
    "Logistics": "物流",
    "Energy": "能源",
    "Infra": "基础设施",
}
WATCHLIST_ROLES = {
    "Vertical_Agent": "垂直 Agent",
    "PLG_Benchmark": "PLG 对照",
}

AUDIT_HEADER = ("编号", "原文发布日期", "发布方／节目", "标题", "attempted_track", "drop_reason")


def _rule(layer: str, positive: str, negative: str) -> Tuple[str, re.Pattern, re.Pattern]:
    return layer, re.compile(positive, re.I), re.compile(negative, re.I)


CORPUS_TRACKS = {
    "Cybersecurity": _rule(
        "downstream",
        r"\bcyber|\bsecurity\b|\bhacked\b|\bhacking\b|\bhacker\b|\bvulnerability|"
        r"\bmalware|\bexploit|\bblue/red team|网络安全|信息安全|网安|攻防|漏洞|黑客|权限|越狱",
        r"cybertruck|reward hacking|hackerrank|hackathon|life hack|rag is a hack|"
        r"ai hacks|ai alignment|对齐|哲学|有效利他|安全好用",
    ),
    "Video_Multimodal": _rule(
        "downstream",
        r"\bvideo\b|\bsora\b|\bkling\b|\bveo\b|\bimage gen|\bmultimodal\b|"
        r"\baudio\b|\bvoice\b|\bduplex\b|视频|多模态|语音",
        r"youtube video|video podcast|audio version",
    ),
    "Coding_DevTools": _rule(
        "downstream",
        r"\bcoding\b|\bclaude code\b|\bcodex\b|\bcursor\b|\bdeveloper|\bprogramming\b|"
        r"\bsoftware engineering\b|\bvibe coding\b|编程|代码|程序员",
        r"qr code|promo code|zip code|dress code",
    ),
    "Agents_Workflow": _rule(
        "downstream",
        r"\bagent|\bagentic\b|\bmcp\b|\bworkflow|\bautomation\b|智能体|工作流",
        r"real estate agent|secret agent|travel agent",
    ),
    "Bio_Healthcare": _rule(
        "downstream",
        r"\bbio\b|\bbiotech|\bdrug\b|\bhealth|\bmedical\b|\bprotein\b|\bclinic|医疗|医药|生物|制药|蛋白质",
        r"bio-security|biosecurity|mental health",
    ),
    "Robotics_Embodied": _rule(
        "downstream",
        r"\brobot|\bhumanoid\b|\bembodied\b|\bphysical ai\b|机器人|具身",
        r"mr\. robot|robotaxi",
    ),
    "Quantum": _rule("downstream", r"\bquantum\b|量子", r"quantum leap"),
    "Legal_Finance_SaaS": _rule(
        "downstream",
        r"\blegal\b|\blaw\b|\bfinance\b|\bfinancial\b|\bsaas\b|\bcustomer service\b|法务|金融|客服|SaaS",
        r"scaling law|moore's law|bitter lesson",
    ),
    "Chips_HBM_Infra": _rule(
        "upstream",
        r"\bnvidia\b|\bchip|\bgpu\b|\bhbm\b|\btsmc\b|\basics?\b|\bcapex\b|\bdata center|"
        r"\bdatacenter|\binference\b|\bpower\b|\benergy\b|\bnuclear\b|\bcooling\b|"
        r"算力|芯片|数据中心|液冷|电力|核电|光模块",
        r"potato chip|blue chip|willpower|brain power",
    ),
}

CORPUS_MODELS = {
    "OpenAI": re.compile(r"\bopenai\b|\bgpt[-\s]?\d|\bchatgpt\b|\bo1\b|\bo3\b|\bsora\b|\bcodex\b", re.I),
    "Anthropic": re.compile(r"\banthropic\b|\bclaude\b|\bopus\b|\bsonnet\b|\bhaiku\b", re.I),
    "Google": re.compile(r"\bgoogle\b|\bgemini\b|\bdeepmind\b|\bveo\b", re.I),
    "Meta": re.compile(r"\bmeta\b|\bllama\b", re.I),
    "DeepSeek": re.compile(r"\bdeepseek\b", re.I),
    "xAI": re.compile(r"\bxai\b|\bgrok\b", re.I),
    "MiniMax": re.compile(r"\bminimax\b|海螺", re.I),
    "ThinkingMachines": re.compile(r"\bthinking machines\b|\bthinky\b", re.I),
}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
YM_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
QUARTER_RE = re.compile(r"^\d{4}Q[1-4]$")


# ---------------------------------------------------------------------------
# 通用工具函数：类型校验、日期/数值解析、文件读写与原子替换
# ---------------------------------------------------------------------------


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_valid_iso_timestamp(value: Any) -> bool:
    if not is_nonempty_str(value):
        return False
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt.year >= 2000
    except ValueError:
        return False


def is_valid_date(value: Any) -> bool:
    if not isinstance(value, str) or not DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def is_valid_ym(value: Any) -> bool:
    return isinstance(value, str) and bool(YM_RE.match(value))


def normalize_iso_timestamp(value: Any, fallback: Optional[str] = None) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        if fallback is not None:
            return fallback
        return utc_now_iso()
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    text = str(value).strip()
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_date_fields(value: Any) -> Tuple[str, str, str]:
    """解析日期，返回 (YYYY-MM-DD, YYYY-MM, YYYYQn)；空值或无法解析返回空三元组。"""
    if value is None:
        return "", "", ""
    if isinstance(value, datetime):
        d = value.date()
    elif isinstance(value, date):
        d = value
    else:
        text = str(value).strip()
        if not text or text in ("-", "—", "N/A", "null", "None"):
            return "", "", ""
        cleaned = text.replace("/", "-").replace(".", "-")
        if "T" in cleaned:
            cleaned = cleaned.split("T", 1)[0]
        elif " " in cleaned:
            cleaned = cleaned.split(" ", 1)[0]
        try:
            d = date.fromisoformat(cleaned)
        except ValueError:
            parts = cleaned.split("-")
            if len(parts) == 3 and all(p.isdigit() for p in parts):
                d = date(int(parts[0]), int(parts[1]), int(parts[2]))
            else:
                return "", "", ""
    pub = d.isoformat()
    return pub, pub[:7], f"{d.year}Q{(d.month - 1) // 3 + 1}"


def normalize_ym(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return f"{value.year:04d}-{value.month:02d}"
    text = str(value or "").strip().replace("/", "-").replace(".", "-")
    if re.fullmatch(r"\d{6}", text):
        text = f"{text[:4]}-{text[4:]}"
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", text)
    if not m:
        raise ValueError(f"无效年月格式: {value!r}（期望 YYYY-MM）")
    year, mon = int(m.group(1)), int(m.group(2))
    date(year, mon, 1)
    return f"{year:04d}-{mon:02d}"


def shift_ym(ym: str, offset: int) -> str:
    year, mon = map(int, ym.split("-"))
    date(year, mon, 1)
    year, idx = divmod(year * 12 + mon - 1 + offset, 12)
    return f"{year:04d}-{idx + 1:02d}"


def normalize_quarter(value: Any) -> str:
    text = re.sub(r"[\s\-_/]+", "", str(value or "").strip().upper())
    if not QUARTER_RE.match(text):
        raise ValueError(f"无效季度格式: {value!r}（期望如 2026Q4）")
    return text


def parse_number(
    value: Any,
    *,
    as_int: bool = False,
    allow_none: bool = True,
    field_name: str = "value",
) -> Optional[float | int]:
    if value is None:
        if allow_none:
            return None
        raise ValueError(f"{field_name} 不能为空")
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 不能为布尔值: {value!r}")
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise ValueError(f"{field_name} 包含非有限数值: {value!r}")
        if as_int:
            if isinstance(value, float) and not value.is_integer():
                raise ValueError(f"{field_name} 应为整数: {value!r}")
            return int(value)
        return value
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "n/a", "na", "-", "—"):
        if allow_none:
            return None
        raise ValueError(f"{field_name} 不能为空")
    cleaned = (
        text.replace(",", "")
        .replace("NT$", "")
        .replace("$", "")
        .replace("%", "")
        .replace("−", "-")
        .strip()
    )
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        num = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field_name} 无法解析为数值: {value!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"{field_name} 包含非有限数值: {value!r}")
    if as_int:
        if not num.is_integer():
            raise ValueError(f"{field_name} 应为整数: {value!r}")
        return int(num)
    return int(num) if num.is_integer() and "." not in cleaned else num


def parse_strict_json(path: Path) -> Any:
    """严格读取 JSON，显式拒绝 NaN / Infinity / -Infinity。"""
    def _reject_constant(token: str) -> Any:
        raise ValueError(f"非法 JSON 常量 {token}（禁止 NaN/Infinity）")

    text = path.read_text(encoding="utf-8")
    return json.loads(text, parse_constant=_reject_constant)


def load_input_file(path: Path, sheet: Optional[str] = None) -> Tuple[str, Any]:
    """根据后缀读取 JSON / JSONL / CSV / XLSX，返回 (kind, payload)。"""
    if not path.exists():
        raise FileNotFoundError(f"输入文件不存在: {path}")
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "json", parse_strict_json(path)
    if suffix in (".jsonl", ".ndjson"):
        rows = []
        for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if not stripped:
                continue
            item = json.loads(stripped)
            if not isinstance(item, dict):
                raise ValueError(f"{path.name} 第 {idx} 行应为 JSON 对象")
            rows.append(item)
        return "rows", rows
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = [
                {k.strip(): v for k, v in row.items() if k is not None}
                for row in reader
                if any(str(v or "").strip() for v in row.values())
            ]
        return "rows", rows
    if suffix in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "读取 Excel (.xlsx) 需要 openpyxl。请使用已安装 openpyxl 的解释器运行，例如：\n"
                "  /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 scripts/clean_data.py ..."
            ) from exc
        with path.open("rb") as src, closing(load_workbook(src, read_only=True, data_only=True)) as wb:
            if sheet:
                if sheet not in wb.sheetnames:
                    raise ValueError(f"工作表 {sheet!r} 不存在，可用工作表: {wb.sheetnames}")
                ws = wb[sheet]
            elif "AI 信源索引" in wb.sheetnames:
                ws = wb["AI 信源索引"]
            else:
                ws = wb.active
            row_iter = ws.iter_rows(values_only=True)
            header = None
            for raw in row_iter:
                if any(cell is not None and str(cell).strip() for cell in raw):
                    header = [str(cell).strip() if cell is not None else "" for cell in raw]
                    break
            if not header:
                return "rows", []
            rows = []
            for raw in row_iter:
                if not any(cell is not None and str(cell).strip() for cell in raw):
                    continue
                record = {}
                for i, col in enumerate(header):
                    if col:
                        record[col] = raw[i] if i < len(raw) else None
                rows.append(record)
        return "rows", rows
    raise ValueError(f"不支持的输入文件格式: {suffix}（支持 .json / .jsonl / .csv / .xlsx）")


def _backup_if_needed(path: Path, backup: bool) -> Optional[Path]:
    if not backup or not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = path.with_name(f"{path.name}.bak.{stamp}")
    shutil.copy2(path, bak)
    return bak


def atomic_write_json(path: Path, data: Any, *, backup: bool = False) -> Optional[Path]:
    path.parent.mkdir(parents=True, exist_ok=True)
    bak = _backup_if_needed(path, backup)
    serialized = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    tmp = path.with_suffix(path.suffix + ".clean.tmp")
    tmp.write_text(serialized, encoding="utf-8")
    # 回读确认与内存中对象完全一致，再原子替换
    if parse_strict_json(tmp) != data:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{path.name} 写前校验回读不一致")
    tmp.replace(path)
    return bak


def atomic_write_csv(
    path: Path, header: Sequence[str], rows: Sequence[Sequence[Any]], *, backup: bool = False
) -> Optional[Path]:
    path.parent.mkdir(parents=True, exist_ok=True)
    bak = _backup_if_needed(path, backup)
    tmp = path.with_suffix(path.suffix + ".clean.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(header)
        writer.writerows(rows)
    tmp.replace(path)
    return bak


def pick_field(row: Dict[str, Any], aliases: Sequence[str], default: Any = None) -> Any:
    """按别名列表查找字段，兼容中英文及大小写/空白差异。"""
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for name in aliases:
        if name in row and row[name] is not None and str(row[name]).strip() != "":
            return row[name]
        key = name.strip().lower()
        if key in lowered and lowered[key] is not None and str(lowered[key]).strip() != "":
            return lowered[key]
    return default


# ---------------------------------------------------------------------------
# Watchlist Q Score 计算（与 web/watchlist.js 逐行对齐）
# ---------------------------------------------------------------------------


def calculate_watchlist_score_parts(s: Dict[str, Any]) -> List[Optional[int]]:
    jobs = s.get("open_roles_delivery_gtm")
    total = s.get("open_roles_total")
    growth = s.get("headcount_qoq_pct")
    logos = s.get("logo_wall_count")
    stage = s.get("funding_stage")
    funding_usd = s.get("funding_total_usd")
    pricing = s.get("pricing_type")

    hiring: Optional[int] = None
    if jobs == 0:
        hiring = 0
    elif jobs is not None and jobs >= 3:
        hiring = 35
    elif jobs is not None and total is not None and total > 0:
        hiring = 35 if (jobs / total >= 0.4) else 20

    funding: Optional[int] = None
    if stage in ("Series_A", "Series_B+"):
        funding = 25
    elif stage == "Seed":
        if funding_usd is not None:
            funding = 15 if funding_usd > 400 else 0
    elif stage == "YC_Standard":
        funding = 5
    elif stage in ("Dead", "Acquired"):
        funding = 0

    expansion: Optional[int] = None
    if growth is not None:
        expansion = 20 if growth >= 20 else (12 if growth >= 5 else 0)

    transparency: Optional[int] = None
    if pricing == "Waitlist":
        transparency = 0
    elif logos is not None and pricing in ("Public_Pricing_Page", "Self_Serve_PayPerUse"):
        transparency = 20 if logos >= 3 else 0
    elif logos is not None and pricing == "Book_Demo_Only":
        transparency = 12 if logos > 0 else 0

    return [hiring, funding, expansion, transparency]


def calculate_q_score(s: Dict[str, Any]) -> Optional[int]:
    parts = calculate_watchlist_score_parts(s)
    if any(p is None for p in parts):
        return None
    return sum(p for p in parts if p is not None)


# ---------------------------------------------------------------------------
# 模块 1：只读全量校验（validate）
# ---------------------------------------------------------------------------


class ValidationReport:
    def __init__(self) -> None:
        self.results: List[Dict[str, Any]] = []

    def add(self, name: str, errors: List[str], warnings: List[str], summary: str = "") -> None:
        self.results.append(
            {
                "file": name,
                "ok": len(errors) == 0,
                "errors": errors,
                "warnings": warnings,
                "summary": summary,
            }
        )

    @property
    def error_count(self) -> int:
        return sum(len(r["errors"]) for r in self.results)

    @property
    def warning_count(self) -> int:
        return sum(len(r["warnings"]) for r in self.results)

    def print_human(self) -> None:
        print("=" * 72)
        print("AI Scout 数据契约只读校验报告")
        print("=" * 72)
        for item in self.results:
            if not item["ok"]:
                badge = "[FAIL]"
            elif item["warnings"]:
                badge = "[WARN]"
            else:
                badge = "[PASS]"
            line = f"{badge} {item['file']}"
            if item["summary"]:
                line += f"  —  {item['summary']}"
            print(line)
            for err in item["errors"]:
                print(f"       ✗ 错误: {err}")
            for warn in item["warnings"]:
                print(f"       ! 提示: {warn}")
        print("-" * 72)
        passed = sum(1 for r in self.results if r["ok"])
        print(
            f"总计校验 {len(self.results)} 项 | 通过 {passed}/{len(self.results)} | "
            f"错误 {self.error_count} | 提示 {self.warning_count}"
        )


def validate_corpus_data(data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(data, dict):
        return ["顶层应为 JSON 对象"], warnings, ""
    summary = data.get("summary")
    records = data.get("records")
    if not isinstance(summary, dict) or not isinstance(records, list):
        return ["缺少 summary 对象或 records 列表"], warnings, ""
    if not records:
        errors.append("records 不能为空")
    if summary.get("total_records") != len(records):
        errors.append(
            f"summary.total_records ({summary.get('total_records')}) != len(records) ({len(records)})"
        )
    seen_ids = set()
    undated = 0
    latest = ""
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            errors.append(f"records[{idx}] 不是对象")
            continue
        uid = rec.get("id")
        if not is_nonempty_str(uid):
            errors.append(f"records[{idx}] 缺少有效 id")
        elif uid in seen_ids:
            errors.append(f"存在重复语料 id: {uid}")
        else:
            seen_ids.add(uid)
        pub = rec.get("pub_date", "")
        ym = rec.get("ym", "")
        qtr = rec.get("quarter", "")
        if pub == "":
            undated += 1
            if ym != "" or qtr != "":
                errors.append(f"{uid}: pub_date 为空但 ym/quarter 非空")
        else:
            if not is_valid_date(pub):
                errors.append(f"{uid}: pub_date 格式异常 {pub!r}")
            else:
                expected_ym = pub[:7]
                expected_q = f"{pub[:4]}Q{(int(pub[5:7]) - 1) // 3 + 1}"
                if ym != expected_ym or qtr != expected_q:
                    errors.append(f"{uid}: ym({ym})/quarter({qtr}) 与 pub_date({pub}) 不一致")
                if pub > latest:
                    latest = pub
        for list_field in ("layers", "tracks", "models"):
            if not isinstance(rec.get(list_field), list):
                errors.append(f"{uid}: {list_field} 应为数组")
    if summary.get("undated_records") != undated:
        errors.append(
            f"summary.undated_records ({summary.get('undated_records')}) != 实际缺日期数 ({undated})"
        )
    if summary.get("latest_pub_date") != latest:
        errors.append(
            f"summary.latest_pub_date ({summary.get('latest_pub_date')}) != 实际最晚日期 ({latest})"
        )
    tracks = summary.get("tracks")
    if not isinstance(tracks, dict) or not tracks:
        errors.append("summary.tracks 缺失或为空")
    else:
        for tname, tinfo in tracks.items():
            if not isinstance(tinfo, dict):
                errors.append(f"summary.tracks.{tname} 应为对象")
                continue
            if tinfo.get("layer") not in ("downstream", "midstream", "upstream"):
                errors.append(f"summary.tracks.{tname}.layer 非法: {tinfo.get('layer')!r}")
            if not isinstance(tinfo.get("is_early_watch"), bool):
                errors.append(f"summary.tracks.{tname}.is_early_watch 应为布尔值")
            for qk in ("2026Q2", "2026Q4"):
                if not isinstance(tinfo.get(qk), dict) or not is_int(tinfo[qk].get("count")):
                    errors.append(f"summary.tracks.{tname}.{qk} 缺少整型 count")
    desc = f"{len(records)} 篇语料（缺日期 {undated} 篇），截至 {latest or '—'}"
    return errors, warnings, desc


def validate_upstream_metrics_data(data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(data, dict):
        return ["顶层应为对象"], warnings, ""
    if not is_valid_iso_timestamp(data.get("updated_at")):
        errors.append("updated_at 缺失或格式异常")
    t = data.get("tsmc")
    if not isinstance(t, dict):
        return errors + ["缺少 tsmc 对象"], warnings, ""
    monthly = t.get("monthly")
    series = t.get("trend_series")
    if not isinstance(monthly, list) or len(monthly) != 6:
        errors.append(f"tsmc.monthly 必须恰好包含 6 个月（当前 {len(monthly) if isinstance(monthly, list) else '无效'}）")
    if not isinstance(series, list) or len(series) != 6:
        errors.append("tsmc.trend_series 必须恰好包含 6 个数值")
    if isinstance(monthly, list) and isinstance(series, list) and len(monthly) == len(series) == 6:
        for i, row in enumerate(monthly):
            if not isinstance(row, dict):
                errors.append(f"tsmc.monthly[{i}] 应为对象")
                continue
            if not is_valid_ym(row.get("ym")):
                errors.append(f"tsmc.monthly[{i}].ym 格式错误: {row.get('ym')!r}")
            if not is_number(row.get("revenue_ntd_billion")) or row["revenue_ntd_billion"] <= 0:
                errors.append(f"tsmc.monthly[{i}].revenue_ntd_billion 非法")
            if not is_number(row.get("yoy_pct")) or row["yoy_pct"] != series[i]:
                errors.append(f"tsmc.monthly[{i}].yoy_pct 与 trend_series[{i}] 不一致")
            if row.get("mom_pct") is not None and not is_number(row.get("mom_pct")):
                errors.append(f"tsmc.monthly[{i}].mom_pct 非法")
    if t.get("signal_level") not in SIGNAL_LEVELS:
        errors.append(f"tsmc.signal_level 非法: {t.get('signal_level')!r}")
    if t.get("error"):
        warnings.append(f"tsmc.error: {t['error']}")
    latest_ym = monthly[-1].get("ym") if isinstance(monthly, list) and monthly else "—"
    desc = f"TSMC 最新月份 {latest_ym}，signal={t.get('signal_level')}"
    return errors, warnings, desc


def validate_upstream_supply_data(data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(data, dict):
        return ["顶层应为对象"], warnings, ""
    if not is_valid_iso_timestamp(data.get("updated_at")):
        errors.append("updated_at 缺失或格式异常")
    ok_companies = 0
    for group_key, expected_codes in SUPPLY_GROUPS.items():
        grp = data.get(group_key)
        if not isinstance(grp, dict) or not isinstance(grp.get("companies"), dict):
            errors.append(f"缺少 {group_key}.companies")
            continue
        for code in expected_codes:
            row = grp["companies"].get(code)
            if not isinstance(row, dict):
                errors.append(f"{group_key}.companies 缺少公司 {code}")
                continue
            if not is_valid_iso_timestamp(row.get("fetched_at")):
                errors.append(f"{code} 缺少有效 fetched_at")
            if not is_valid_ym(row.get("ym")):
                errors.append(f"{code} ym 格式异常: {row.get('ym')!r}")
            for field in ("revenue_ntd", "yoy_pct", "mom_pct"):
                if not is_number(row.get(field)):
                    errors.append(f"{code}.{field} 缺失或非有限数")
            months = row.get("months")
            series = row.get("trend_series")
            if (
                not isinstance(months, list)
                or not months
                or not isinstance(series, list)
                or len(months) != len(series)
                or not all(is_valid_ym(m) for m in months)
                or not all(is_number(v) for v in series)
            ):
                errors.append(f"{code} months/trend_series 长度或格式无效")
            else:
                if months[-1] != row.get("ym"):
                    errors.append(f"{code} months[-1] ({months[-1]}) != ym ({row.get('ym')})")
                if is_number(row.get("revenue_ntd")):
                    expected_tail = row["revenue_ntd"] / 1e8
                    if abs(series[-1] - expected_tail) > 1e-4:
                        errors.append(
                            f"{code} trend_series[-1] ({series[-1]}) != revenue_ntd/1e8 ({expected_tail})"
                        )
            if row.get("signal_level") not in SIGNAL_LEVELS:
                errors.append(f"{code}.signal_level 非法: {row.get('signal_level')!r}")
            if row.get("stale"):
                warnings.append(f"{code} ({row.get('name')}) 当前标记为历史快照 stale=true")
            if row.get("error"):
                warnings.append(f"{code} ({row.get('name')}) 存在备用源提示: {str(row['error'])[:80]}")
            ok_companies += 1
    return errors, warnings, f"{ok_companies}/3 家供应链公司已校验"


def validate_upstream_benchmarks_data(data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(data, list) or not data:
        return ["顶层应为非空数组"], warnings, ""
    ids = []
    for idx, row in enumerate(data):
        if not isinstance(row, dict):
            errors.append(f"[{idx}] 应为对象")
            continue
        rid = row.get("id")
        if not is_nonempty_str(rid):
            errors.append(f"[{idx}] 缺少 id")
        else:
            ids.append(rid)
        if row.get("status") != "benchmark":
            errors.append(f"{rid or idx}: status 必须为 'benchmark'")
        for f in ("name", "status_label", "cadence", "proxy_source", "core_driver", "kill_switch"):
            if not is_nonempty_str(row.get(f)):
                errors.append(f"{rid or idx}: 字段 {f} 不能为空")
        for lf in ("key_metrics", "watch_points"):
            vals = row.get(lf)
            if not isinstance(vals, list) or not vals or not all(is_nonempty_str(v) for v in vals):
                errors.append(f"{rid or idx}: {lf} 必须为非空字符串数组")
        if not isinstance(row.get("trend_series"), list):
            errors.append(f"{rid or idx}: trend_series 应为数组")
    if len(ids) != len(set(ids)):
        errors.append("存在重复基准 id")
    return errors, warnings, f"{len(data)} 项基准 ({', '.join(ids)})"


def validate_live_metrics_data(data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(data, dict):
        return ["顶层应为对象"], warnings, ""
    if not is_valid_iso_timestamp(data.get("updated_at")):
        errors.append("updated_at 缺失或格式异常")
    pages = data.get("status_pages")
    if not isinstance(pages, list):
        errors.append("status_pages 应为数组")
    else:
        vendors_seen = set()
        req = {
            "vendor",
            "current_status",
            "incidents_7d",
            "incidents_30d",
            "api_load_hits_7d",
            "api_load_hits_30d",
            "latest_incident",
            "signal_level",
            "error",
        }
        for idx, row in enumerate(pages):
            if not isinstance(row, dict):
                errors.append(f"status_pages[{idx}] 应为对象")
                continue
            missing = req - set(row)
            if missing:
                errors.append(f"status_pages[{idx}] 缺少字段: {sorted(missing)}")
            v = row.get("vendor")
            if v not in ("OpenAI", "Anthropic"):
                errors.append(f"status_pages[{idx}].vendor 非法: {v!r}")
            else:
                vendors_seen.add(v)
            if row.get("signal_level") not in SIGNAL_LEVELS:
                errors.append(f"status_pages[{v}].signal_level 非法")
            for cf in ("incidents_7d", "incidents_30d", "api_load_hits_7d", "api_load_hits_30d"):
                val = row.get(cf)
                if val is not None and (not is_int(val) or val < 0):
                    errors.append(f"status_pages[{v}].{cf} 应为非负整数或 null")
            if row.get("error"):
                warnings.append(f"status_pages[{v}].error: {row['error']}")
        for expected_v in ("OpenAI", "Anthropic"):
            if expected_v not in vendors_seen:
                errors.append(f"status_pages 缺少厂商 {expected_v}")

    or_item = data.get("openrouter")
    if not isinstance(or_item, dict):
        errors.append("缺少 openrouter 对象")
    else:
        if not is_valid_iso_timestamp(or_item.get("updated_at")):
            errors.append("openrouter.updated_at 格式异常")
        if or_item.get("signal_level") not in SIGNAL_LEVELS:
            errors.append("openrouter.signal_level 非法")
        pct = or_item.get("high_price_pct")
        if pct is not None and (not is_number(pct) or not 0 <= pct <= 100):
            errors.append(f"openrouter.high_price_pct 越界: {pct!r}")
        if or_item.get("error"):
            warnings.append(f"openrouter.error: {or_item['error']}")

    vast = data.get("vast_ai")
    if not isinstance(vast, dict):
        errors.append("缺少 vast_ai 对象")
    else:
        if not is_valid_iso_timestamp(vast.get("updated_at")):
            errors.append("vast_ai.updated_at 格式异常")
        if vast.get("signal_level") not in SIGNAL_LEVELS:
            errors.append("vast_ai.signal_level 非法")
        gpus = vast.get("gpus")
        if not isinstance(gpus, dict) or not gpus:
            errors.append("vast_ai.gpus 缺失或为空")
        else:
            for gname, grow in gpus.items():
                if not isinstance(grow, dict):
                    errors.append(f"vast_ai.gpus.{gname} 应为对象")
                    continue
                for k in ("available_count", "min_dph_usd", "median_dph_usd", "spread_dph_usd"):
                    if k not in grow:
                        errors.append(f"vast_ai.gpus.{gname} 缺少 {k}")
                    elif grow[k] is not None and (not is_number(grow[k]) or grow[k] < 0):
                        errors.append(f"vast_ai.gpus.{gname}.{k} 非法: {grow[k]!r}")
        if vast.get("error"):
            warnings.append(f"vast_ai.error: {vast['error']}")

    return errors, warnings, f"updated_at={data.get('updated_at')}"


def validate_downstream_metrics_data(data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(data, dict):
        return ["顶层应为对象"], warnings, ""
    if not is_valid_iso_timestamp(data.get("updated_at")):
        errors.append("updated_at 缺失或格式异常")

    # D1: sdk_downloads
    sdk = data.get("sdk_downloads")
    if not isinstance(sdk, dict):
        errors.append("缺少 sdk_downloads (D1)")
    else:
        series = sdk.get("trend_series")
        weeks = sdk.get("week_ends")
        if not isinstance(series, list) or len(series) != 8 or not all(is_int(v) and v >= 0 for v in series):
            errors.append("D1 sdk_downloads.trend_series 必须为 8 个非负整数")
        if not isinstance(weeks, list) or len(weeks) != 8 or not all(is_valid_date(d) for d in weeks):
            errors.append("D1 sdk_downloads.week_ends 必须为 8 个 YYYY-MM-DD 日期")
        elif weeks[-1] != sdk.get("end_date"):
            errors.append("D1 week_ends[-1] 与 end_date 不一致")
        if isinstance(series, list) and len(series) == 8 and series[-1] != sdk.get("total_weekly_downloads"):
            errors.append("D1 trend_series[-1] 与 total_weekly_downloads 不一致")
        pkgs = sdk.get("packages")
        if not isinstance(pkgs, dict) or not pkgs:
            errors.append("D1 packages 缺失或为空")
        if sdk.get("error"):
            warnings.append(f"D1 error: {sdk['error']}")

    # D2: ai_cves
    cve = data.get("ai_cves")
    if not isinstance(cve, dict):
        errors.append("缺少 ai_cves (D2)")
    else:
        series = cve.get("trend_series")
        weeks = cve.get("week_ends")
        if not isinstance(series, list) or len(series) != 4 or not all(is_int(v) and v >= 0 for v in series):
            errors.append("D2 ai_cves.trend_series 必须为 4 个非负整数")
        if not isinstance(weeks, list) or len(weeks) != 4 or not all(is_valid_date(d) for d in weeks):
            errors.append("D2 ai_cves.week_ends 必须为 4 个 YYYY-MM-DD 日期")
        elif weeks[-1] != cve.get("end_date"):
            errors.append("D2 week_ends[-1] 与 end_date 不一致")
        if isinstance(series, list) and len(series) == 4 and series[-1] != cve.get("last_7d_count"):
            errors.append("D2 trend_series[-1] 与 last_7d_count 不一致")
        for k in ("last_30d_count", "high_critical_count"):
            if not is_int(cve.get(k)) or cve[k] < 0:
                errors.append(f"D2 {k} 应为非负整数")
        if not isinstance(cve.get("latest"), list):
            errors.append("D2 latest 应为数组")
        if cve.get("error"):
            warnings.append(f"D2 error: {cve['error']}")

    # D3: app_store
    store = data.get("app_store")
    if not isinstance(store, dict):
        errors.append("缺少 app_store (D3)")
    else:
        apps = store.get("apps")
        if not is_valid_iso_timestamp(store.get("fetched_at")):
            errors.append("D3 fetched_at 缺失或格式异常")
        if not isinstance(apps, list) or len(apps) != store.get("seats"):
            errors.append("D3 apps 长度与 seats 不一致")
        else:
            ranks = [a.get("rank") for a in apps if isinstance(a, dict)]
            if len(ranks) != len(apps) or any(not is_int(r) or not 1 <= r <= 100 for r in ranks):
                errors.append("D3 apps 中 rank 必须为 1–100 整数")
            else:
                expected_best = min(ranks) if ranks else None
                if store.get("best_rank") != expected_best:
                    errors.append(f"D3 best_rank ({store.get('best_rank')}) != 实际最佳排名 ({expected_best})")
        if store.get("error"):
            warnings.append(f"D3 error: {store['error']}")

    # D4: vscode
    vs = data.get("vscode")
    if not isinstance(vs, dict):
        errors.append("缺少 vscode (D4)")
    else:
        plugins = vs.get("plugins")
        if not is_valid_iso_timestamp(vs.get("fetched_at")):
            errors.append("D4 fetched_at 缺失或格式异常")
        if not isinstance(plugins, dict) or len(plugins) != 5:
            errors.append(f"D4 plugins 必须包含 5 款插件（当前 {len(plugins) if isinstance(plugins, dict) else '无效'}）")
        else:
            total = 0
            for k, p in plugins.items():
                if not isinstance(p, dict) or not is_int(p.get("installs")) or p["installs"] < 0:
                    errors.append(f"D4 plugins.{k}.installs 应为非负整数")
                else:
                    total += p["installs"]
                if not is_number(p.get("rating")) or not 0 <= p["rating"] <= 5:
                    errors.append(f"D4 plugins.{k}.rating 应在 0–5 之间")
            if vs.get("total_installs") != total:
                errors.append(f"D4 total_installs ({vs.get('total_installs')}) != 五插件合计 ({total})")
        if vs.get("error"):
            warnings.append(f"D4 error: {vs['error']}")

    return errors, warnings, f"D1–D4 已校验（updated_at={data.get('updated_at')}）"


def validate_history_snapshots_data(data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(data, dict):
        return ["顶层应为日期映射对象"], warnings, ""
    dates = list(data.keys())
    if dates != sorted(dates):
        warnings.append("日期键未按升序排列（前端会自动排序，建议保持有序）")
    for day, row in data.items():
        if not is_valid_date(day):
            errors.append(f"非法日期键: {day!r}")
            continue
        if not isinstance(row, dict):
            errors.append(f"{day} 对应值应为对象")
            continue
        if "M1" in row:
            m1 = row["M1"]
            if not isinstance(m1, dict) or not all(
                is_int(m1.get(k)) and m1[k] >= 0 for k in ("openai_hits_7d", "anthropic_hits_7d")
            ):
                errors.append(f"{day}.M1 缺少有效的 openai_hits_7d / anthropic_hits_7d")
        if "M2" in row:
            m2 = row["M2"]
            if not isinstance(m2, dict) or not (
                is_number(m2.get("high_price_pct"))
                and 0 <= m2["high_price_pct"] <= 100
                and is_int(m2.get("total_models"))
                and m2["total_models"] > 0
            ):
                errors.append(f"{day}.M2 high_price_pct / total_models 格式异常")
        if "M3" in row:
            m3 = row["M3"]
            if not isinstance(m3, dict) or not (
                is_number(m3.get("h100_median_dph_usd"))
                and is_number(m3.get("b200_median_dph_usd"))
                and is_int(m3.get("available_count"))
            ):
                errors.append(f"{day}.M3 GPU 中位价或卡数格式异常")
        if "M5" in row:
            m5 = row["M5"]
            counts = m5.get("counts") if isinstance(m5, dict) else None
            if (not isinstance(counts, dict) or not counts
                    or not all(is_int(v) and v >= 0 for v in counts.values())
                    or sum(counts.values()) != m5.get("total_jobs")):
                errors.append(f"{day}.M5 在招岗位合计异常")
        if "M6" in row:
            m6 = row["M6"]
            if not isinstance(m6, dict) or not all(
                is_number(m6.get(k)) and m6[k] >= 0 for k in ("input_mean_usd", "output_mean_usd")
            ):
                errors.append(f"{day}.M6 定价均值异常")
        if "U4" in row:
            u4 = row["U4"]
            fields = {"ercot_eligible_gw": "ercot_report_date", "pjm_utilities": "pjm_report_date"}
            if (not isinstance(u4, dict) or not fields.keys() & u4.keys()
                    or any(not is_number(u4.get(k)) or u4[k] < 0 or not is_valid_date(u4.get(d))
                           for k, d in fields.items() if k in u4 or d in u4)):
                errors.append(f"{day}.U4 电网读数或披露日期异常")
        if "D3" in row:
            d3 = row["D3"]
            if not isinstance(d3, dict) or not is_int(d3.get("seats")) or d3["seats"] < 0:
                errors.append(f"{day}.D3 seats 格式异常")
        if "D4" in row:
            d4 = row["D4"]
            if not isinstance(d4, dict) or not is_int(d4.get("total_installs")) or d4["total_installs"] < 0:
                errors.append(f"{day}.D4 total_installs 格式异常")
        for uid, codes in (("U2", ("3017", "3324")), ("U3", ("2383",))):
            if uid in row:
                u = row[uid]
                if not isinstance(u, dict):
                    errors.append(f"{day}.{uid} 应为对象")
                else:
                    for code, crow in u.items():
                        if code not in codes:
                            warnings.append(f"{day}.{uid} 包含非常规公司代码 {code}")
                        if not isinstance(crow, dict) or not is_valid_ym(crow.get("ym")) or not is_number(crow.get("revenue_ntd")):
                            errors.append(f"{day}.{uid}.{code} 月份或营收格式异常")
    span = f"{min(dates)} 至 {max(dates)}" if dates else "空"
    return errors, warnings, f"累计 {len(dates)} 天归档（{span}）"


def validate_watchlist_data(
    companies: Any, snapshots: Any
) -> Tuple[List[str], List[str], str, List[str], List[str], str]:
    c_err: List[str] = []
    c_warn: List[str] = []
    company_ids: set[str] = set()
    if not isinstance(companies, list) or not companies:
        c_err.append("companies.json 应为非空数组")
    else:
        for idx, c in enumerate(companies):
            if not isinstance(c, dict):
                c_err.append(f"[{idx}] 应为对象")
                continue
            cid = c.get("company_id")
            if not is_nonempty_str(cid):
                c_err.append(f"[{idx}] 缺少 company_id")
            elif cid in company_ids:
                c_err.append(f"重复 company_id: {cid}")
            else:
                company_ids.add(cid)
            if not is_nonempty_str(c.get("name")):
                c_err.append(f"{cid or idx}: 缺少 name")
            if c.get("vertical") not in WATCHLIST_VERTICALS:
                c_err.append(f"{cid or idx}: vertical 非法 ({c.get('vertical')!r})")
            if c.get("role_type") not in WATCHLIST_ROLES:
                c_err.append(f"{cid or idx}: role_type 非法 ({c.get('role_type')!r})")
    c_desc = f"{len(company_ids)} 家公司"

    s_err: List[str] = []
    s_warn: List[str] = []
    if not isinstance(snapshots, list) or not snapshots:
        s_err.append("quarterly_snapshots.json 应为非空数组")
        return c_err, c_warn, c_desc, s_err, s_warn, ""
    seen_keys = set()
    scored = 0
    for idx, s in enumerate(snapshots):
        if not isinstance(s, dict):
            s_err.append(f"[{idx}] 应为对象")
            continue
        cid = s.get("company_id")
        qtr = s.get("snapshot_qtr")
        if cid not in company_ids:
            s_err.append(f"[{idx}] company_id {cid!r} 未在 companies.json 中定义")
        if not isinstance(qtr, str) or not QUARTER_RE.match(qtr):
            s_err.append(f"[{idx}] snapshot_qtr 格式异常: {qtr!r}")
        pair = (cid, qtr)
        if pair in seen_keys:
            s_err.append(f"存在重复季度快照: {cid}:{qtr}")
        else:
            seen_keys.add(pair)
        if s.get("funding_stage") is not None and s["funding_stage"] not in WATCHLIST_STAGES:
            s_err.append(f"{cid}:{qtr} funding_stage 非法: {s['funding_stage']!r}")
        if s.get("pricing_type") is not None and s["pricing_type"] not in WATCHLIST_PRICING:
            s_err.append(f"{cid}:{qtr} pricing_type 非法: {s['pricing_type']!r}")
        for int_field in (
            "months_since_batch",
            "headcount_total",
            "open_roles_total",
            "open_roles_delivery_gtm",
            "open_roles_eng_ai",
            "logo_wall_count",
        ):
            val = s.get(int_field)
            if val is not None and (not is_int(val) or val < 0):
                s_err.append(f"{cid}:{qtr} {int_field} 应为非负整数或 null")
        if s.get("funding_total_usd") is not None and (
            not is_number(s["funding_total_usd"]) or s["funding_total_usd"] < 0
        ):
            s_err.append(f"{cid}:{qtr} funding_total_usd 应为非负数或 null")
        if s.get("headcount_qoq_pct") is not None and (
            not is_number(s["headcount_qoq_pct"]) or s["headcount_qoq_pct"] < -100
        ):
            s_err.append(f"{cid}:{qtr} headcount_qoq_pct 应 >= -100 或为 null")
        total_roles = s.get("open_roles_total")
        if is_int(total_roles):
            for sub in ("open_roles_delivery_gtm", "open_roles_eng_ai"):
                sub_val = s.get(sub)
                if is_int(sub_val) and sub_val > total_roles:
                    s_err.append(f"{cid}:{qtr} {sub} ({sub_val}) 不能大于 open_roles_total ({total_roles})")
        expected_q = calculate_q_score(s)
        if s.get("q_score") != expected_q:
            s_err.append(f"{cid}:{qtr} q_score ({s.get('q_score')}) 与公式计算值 ({expected_q}) 不一致")
        if expected_q is not None:
            scored += 1
    s_desc = f"{len(snapshots)} 条季度快照（已评分 {scored} 条）"
    return c_err, c_warn, c_desc, s_err, s_warn, s_desc


def validate_registry_data(output_dir: Path, data: Any) -> Tuple[List[str], List[str], str]:
    errors: List[str] = []
    warnings: List[str] = []
    expected_ids = {f"{p}{i}" for p in REGISTRY_LAYERS for i in range(1, 7)}
    if not isinstance(data, list) or len(data) != len(expected_ids) or {r.get("id") for r in data if isinstance(r, dict)} != expected_ids:
        return ["编号必须严格包含 D1–D6、M1–M6、U1–U6 且各出现一次"], warnings, ""
    benchmarks_path = output_dir / "upstream_benchmarks.json"
    benchmarks = parse_strict_json(benchmarks_path) if benchmarks_path.exists() else []
    cache: Dict[str, Any] = {}

    for row in data:
        key = row["id"]
        status = (
            "live"
            if key in REGISTRY_LIVE_REFS
            else "benchmark"
            if key in REGISTRY_BENCHMARK_IDS
            else "pending"
        )
        if set(row) != REGISTRY_FIELDS or row.get("trend_series") != []:
            errors.append(f"{key} 字段集合或预留 trend_series 不符合约定")
        if row.get("layer") != REGISTRY_LAYERS[key[0]] or row.get("status") != status:
            errors.append(f"{key} layer/status 不匹配")
        if row.get("automation_level") not in REGISTRY_AUTOMATION:
            errors.append(f"{key} automation_level 非法: {row.get('automation_level')!r}")
        for field in REGISTRY_CORE_FIELDS | {"name"}:
            if not is_nonempty_str(row.get(field)):
                errors.append(f"{key}.{field} 不能为空")
        ref = row.get("data_ref")
        if key in REGISTRY_BENCHMARK_IDS:
            indices = [
                i
                for i, b in enumerate(benchmarks)
                if isinstance(b, dict) and b.get("id") == REGISTRY_BENCHMARK_IDS[key] and b.get("status") == "benchmark"
            ]
            if len(indices) != 1 or ref != f"upstream_benchmarks.json#/{indices[0]}":
                errors.append(f"{key} 基准引用错误，应指向 {REGISTRY_BENCHMARK_IDS[key]}")
        elif ref != REGISTRY_LIVE_REFS.get(key):
            errors.append(f"{key} data_ref 应为 {REGISTRY_LIVE_REFS.get(key)!r}")
        elif key in REGISTRY_LIVE_REFS and isinstance(ref, str):
            fname, field = ref.split("#/")
            if fname not in cache:
                target = output_dir / fname
                cache[fname] = parse_strict_json(target) if target.exists() else {}
            if not isinstance(cache[fname], dict) or not cache[fname].get(field):
                errors.append(f"{key} data_ref 指向目标缺失或为空: {ref}")

    statuses = Counter(r.get("status") for r in data)
    desc = f"{len(data)} 项指标（live {statuses['live']} / benchmark {statuses['benchmark']} / pending {statuses['pending']}）"
    return errors, warnings, desc


def run_validate(output_dir: Path, *, strict: bool = False, as_json: bool = False) -> int:
    report = ValidationReport()

    def _check_single(filename: str, validator) -> None:
        path = output_dir / filename
        if not path.exists():
            report.add(filename, [f"文件不存在: {path}"], [])
            return
        try:
            payload = parse_strict_json(path)
        except Exception as exc:
            report.add(filename, [f"JSON 解析失败: {exc}"], [])
            return
        errs, warns, summary = validator(payload)
        report.add(filename, errs, warns, summary)

    _check_single("indicator_registry.json", lambda d: validate_registry_data(output_dir, d))
    _check_single("tagged_corpus_v1.json", validate_corpus_data)
    _check_single("upstream_metrics.json", validate_upstream_metrics_data)
    _check_single("upstream_supply_chain.json", validate_upstream_supply_data)
    _check_single("upstream_benchmarks.json", validate_upstream_benchmarks_data)
    _check_single("live_metrics.json", validate_live_metrics_data)
    _check_single("downstream_metrics.json", validate_downstream_metrics_data)
    _check_single("history_snapshots.json", validate_history_snapshots_data)

    # Watchlist 两文件联检
    c_path = output_dir / "companies.json"
    s_path = output_dir / "quarterly_snapshots.json"
    c_data = s_data = None
    c_load_err = s_load_err = None
    try:
        c_data = parse_strict_json(c_path)
    except Exception as exc:
        c_load_err = f"读取失败: {exc}"
    try:
        s_data = parse_strict_json(s_path)
    except Exception as exc:
        s_load_err = f"读取失败: {exc}"
    if c_load_err or s_load_err:
        if c_load_err:
            report.add("companies.json", [c_load_err], [])
        if s_load_err:
            report.add("quarterly_snapshots.json", [s_load_err], [])
    else:
        ce, cw, cd, se, sw, sd = validate_watchlist_data(c_data, s_data)
        report.add("companies.json", ce, cw, cd)
        report.add("quarterly_snapshots.json", se, sw, sd)

    if as_json:
        print(
            json.dumps(
                {
                    "output_dir": str(output_dir),
                    "errors": report.error_count,
                    "warnings": report.warning_count,
                    "results": report.results,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        report.print_human()

    if report.error_count > 0 or (strict and report.warning_count > 0):
        return 1
    return 0


# ---------------------------------------------------------------------------
# 模块 2：企业采纳语料清洗与打标（corpus）
# ---------------------------------------------------------------------------


def tag_corpus_title(title: str) -> Tuple[List[str], List[str], List[str], List[Tuple[str, str]]]:
    tracks: List[str] = []
    layers: List[str] = []
    dropped: List[Tuple[str, str]] = []
    for name, (layer, positive, negative) in CORPUS_TRACKS.items():
        if not positive.search(title):
            continue
        reasons = dict.fromkeys(negative.findall(title))
        if reasons:
            dropped.append((name, " | ".join(reasons)))
            continue
        tracks.append(name)
        if layer not in layers:
            layers.append(layer)
    models = [name for name, pattern in CORPUS_MODELS.items() if pattern.search(title)]
    if models and "midstream" not in layers:
        layers.append("midstream")
    return layers, tracks, models, dropped


def _growth_pct(before: Optional[float], after: Optional[float]) -> Optional[float]:
    if not before or after is None:
        return None
    return round(100 * (after - before) / before, 2)


def summarize_corpus(
    records: List[Dict[str, Any]],
    audit: List[Tuple[str, str, str, str, str, str]],
    *,
    base_qtr: str = "2026Q2",
    end_qtr: str = "2026Q4",
) -> Dict[str, Any]:
    quarters = {r["id"]: r["quarter"] for r in records}
    if len(quarters) != len(records) or not all(quarters):
        raise ValueError("语料中存在重复或空编号，无法生成汇总")
    totals = Counter(quarters.values())
    kept = Counter((r["quarter"], name) for r in records for name in r["tracks"])
    removed = Counter((quarters[uid], name) for uid, _, _, _, name, _ in audit if uid in quarters)
    stats = {}
    for name, (layer, _, _) in CORPUS_TRACKS.items():
        item: Dict[str, Any] = {"layer": layer}
        shares: Dict[str, Optional[float]] = {}
        for q in (base_qtr, end_qtr):
            count = kept[q, name]
            shares[q] = (100 * count / totals[q]) if totals[q] else None
            item[q] = {
                "before_count": count + removed[q, name],
                "count": count,
                "share_pct": round(shares[q], 2) if shares[q] is not None else None,
            }
        item["share_change_pp"] = (
            round(shares[end_qtr] - shares[base_qtr], 2)
            if shares[base_qtr] is not None and shares[end_qtr] is not None
            else None
        )
        item["share_growth_pct"] = _growth_pct(shares[base_qtr], shares[end_qtr])
        item["count_growth_pct"] = _growth_pct(kept[base_qtr, name], kept[end_qtr, name])
        item["is_early_watch"] = kept[base_qtr, name] < 5 and kept[end_qtr, name] < 5
        stats[name] = item
    return {
        "total_records": len(records),
        "undated_records": totals[""],
        "latest_pub_date": max((r["pub_date"] for r in records), default=""),
        "match_field": "title",
        "quarter_totals": {q: totals[q] for q in (base_qtr, end_qtr)},
        "tracks": stats,
        "dropped_matches": len(audit),
    }


def _next_corpus_id(existing_ids: Iterable[str]) -> int:
    peak = 0
    for uid in existing_ids:
        m = re.fullmatch(r"AI-(\d+)", str(uid))
        if m:
            peak = max(peak, int(m.group(1)))
    return peak + 1


def _extract_raw_corpus_rows(kind: str, payload: Any) -> List[Dict[str, Any]]:
    if kind == "rows":
        return payload
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("records"), list):
        return payload["records"]
    raise ValueError("语料 JSON 必须为记录数组或包含 records 数组的对象")


def run_corpus(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    existing_path = Path(args.existing) if args.existing else (output_dir / "tagged_corpus_v1.json")
    kind, payload = load_input_file(Path(args.input), sheet=args.sheet)
    incoming_rows = _extract_raw_corpus_rows(kind, payload)

    base_records: List[Dict[str, Any]] = []
    if args.merge and existing_path.exists():
        old_data = parse_strict_json(existing_path)
        if not isinstance(old_data, dict) or not isinstance(old_data.get("records"), list):
            raise ValueError(f"现有语料文件格式异常: {existing_path}")
        base_records = list(old_data["records"])

    by_id: Dict[str, Dict[str, Any]] = {r["id"]: dict(r) for r in base_records}
    seen_content = {
        (
            r.get("pub_date", ""),
            str(r.get("source", "")).strip().lower(),
            str(r.get("title", "")).strip().lower(),
        ): r["id"]
        for r in base_records
    }
    next_seq = _next_corpus_id(by_id.keys())

    added = updated = skipped_dup = skipped_empty = 0
    for row in incoming_rows:
        if not isinstance(row, dict):
            skipped_empty += 1
            continue
        title_raw = pick_field(row, ("title", "标题", "文章标题", "headline"))
        title = str(title_raw).strip() if title_raw is not None else ""
        if not title:
            skipped_empty += 1
            continue
        pub_raw = pick_field(row, ("pub_date", "原文发布日期", "发布日期", "date", "published"))
        pub_date, ym, quarter = parse_date_fields(pub_raw)
        source_raw = pick_field(row, ("source", "发布方／节目", "发布方/节目", "发布方", "来源", "program"))
        channel_raw = pick_field(row, ("channel", "渠道", "platform"))
        topic_raw = pick_field(row, ("raw_topic", "AI 主题", "主题", "topic", "category"))
        uid_raw = pick_field(row, ("id", "编号", "uid"))

        source = str(source_raw).strip() if source_raw is not None else ""
        channel = str(channel_raw).strip() if channel_raw is not None else ""
        raw_topic = str(topic_raw).strip() if topic_raw is not None else ""

        uid = str(uid_raw).strip() if uid_raw is not None else ""
        sig = (pub_date, source.lower(), title.lower())

        explicit_uid = bool(uid)
        if not explicit_uid:
            if sig in seen_content:
                skipped_dup += 1
                continue
            uid = f"AI-{next_seq:04d}"
            next_seq += 1

        record = {
            "id": uid,
            "pub_date": pub_date,
            "ym": ym,
            "quarter": quarter,
            "source": source,
            "channel": channel,
            "raw_topic": raw_topic,
            "title": title,
        }
        if uid in by_id:
            if (
                by_id[uid].get("title") == title
                and by_id[uid].get("pub_date") == pub_date
                and by_id[uid].get("source") == source
            ):
                skipped_dup += 1
                continue
            by_id[uid] = record
            seen_content[sig] = uid
            updated += 1
        else:
            by_id[uid] = record
            seen_content[sig] = uid
            added += 1

    # 统一重打标并生成排除审计日志，保证全库口径一致
    cleaned_records: List[Dict[str, Any]] = []
    audit: List[Tuple[str, str, str, str, str, str]] = []
    ordered_raw = sorted(
        by_id.values(),
        key=lambda r: (r["pub_date"] != "", r["pub_date"], r["id"]),
        reverse=True,
    )
    for rec in ordered_raw:
        layers, tracks, models, dropped = tag_corpus_title(rec["title"])
        cleaned_records.append({**rec, "layers": layers, "tracks": tracks, "models": models})
        for track_name, reason in dropped:
            audit.append((rec["id"], rec["pub_date"], rec["source"], rec["title"], track_name, reason))

    summary = summarize_corpus(
        cleaned_records, audit, base_qtr=args.base_qtr, end_qtr=args.end_qtr
    )
    result = {"summary": summary, "records": cleaned_records}
    errs, warns, desc = validate_corpus_data(result)
    if errs:
        raise ValueError("清洗后语料未通过契约校验:\n  - " + "\n  - ".join(errs))

    print(
        f"[corpus] 模式={'增量合并' if args.merge else '全量重建'} | "
        f"新增 {added} / 更新 {updated} / 去重跳过 {skipped_dup} / 空行忽略 {skipped_empty}"
    )
    print(f"[corpus] 校验通过: {desc} | 排除匹配 {len(audit)} 条")
    for w in warns:
        print(f"  ! {w}")

    if args.dry_run:
        print("[dry-run] 未写入任何文件。")
        return 0

    corpus_out = output_dir / "tagged_corpus_v1.json"
    audit_out = output_dir / "dropped_audit.csv"
    atomic_write_json(corpus_out, result, backup=args.backup)
    atomic_write_csv(audit_out, AUDIT_HEADER, audit, backup=args.backup)
    print(f"[corpus] 已原子写入 {corpus_out} 与 {audit_out}")
    return 0


# ---------------------------------------------------------------------------
# 模块 3：上/中/下游景气度指标与历史归档清洗（metrics）
# ---------------------------------------------------------------------------


def _tsmc_signal(monthly: List[Dict[str, Any]]) -> Tuple[str, str]:
    yoy = [r["yoy_pct"] for r in monthly[-3:]]
    mom = [r["mom_pct"] for r in monthly[-3:]]
    if yoy[-1] < 10:
        return "high", "同比低于 10%"
    if yoy[0] >= yoy[1] >= yoy[2]:
        return "elevated", "同比增速连续两个月走平或回落"
    if all(m is not None for m in mom[-2:]) and mom[-2] <= 0 and mom[-1] <= 0:
        return "elevated", "月度营收连续两个月持平或下降"
    if all(m is not None for m in mom) and mom[0] >= mom[1] >= mom[2]:
        return "elevated", "环比增速连续两个月走平或回落"
    if yoy[-1] >= 30:
        return "normal", "同比达到 30% 且未连续两个月走弱"
    return "elevated", "同比在 10% 至 30% 之间"


def _clean_upstream_tsmc(
    kind: str, payload: Any, existing: Dict[str, Any]
) -> Dict[str, Any]:
    now = utc_now_iso()
    old_tsmc = existing.get("tsmc") if isinstance(existing.get("tsmc"), dict) else {}
    merged_by_ym: Dict[str, Dict[str, Any]] = {
        r["ym"]: dict(r)
        for r in (old_tsmc.get("monthly") or [])
        if isinstance(r, dict) and is_valid_ym(r.get("ym"))
    }
    meta: Dict[str, Any] = {}
    if kind == "json" and isinstance(payload, dict):
        src = payload.get("tsmc", payload)
        if isinstance(src, dict) and isinstance(src.get("monthly"), list):
            rows = src["monthly"]
            meta = src
        elif isinstance(src, dict) and "ym" in src:
            rows = [src]
        else:
            raise ValueError("upstream_tsmc JSON 应包含 tsmc.monthly 或 monthly 数组")
    else:
        rows = payload if isinstance(payload, list) else [payload]

    for row in rows:
        if not isinstance(row, dict):
            continue
        ym = normalize_ym(pick_field(row, ("ym", "month", "月份", "年月")))
        rev_b = parse_number(
            pick_field(row, ("revenue_ntd_billion", "营收(亿)", "营收_十亿", "ntd_billion")),
            allow_none=True,
            field_name=f"{ym}.revenue_ntd_billion",
        )
        if rev_b is None:
            rev_m = parse_number(
                pick_field(row, ("revenue_ntd_million", "营收(百万)", "ntd_million")),
                allow_none=True,
                field_name=f"{ym}.revenue_ntd_million",
            )
            if rev_m is not None:
                rev_b = round(rev_m / 1000.0, 3)
        if rev_b is None or rev_b <= 0:
            raise ValueError(f"TSMC {ym} 缺少有效营收（revenue_ntd_billion 或 revenue_ntd_million）")
        yoy = parse_number(
            pick_field(row, ("yoy_pct", "yoy", "同比", "同比%")),
            allow_none=False,
            field_name=f"{ym}.yoy_pct",
        )
        mom = parse_number(
            pick_field(row, ("mom_pct", "mom", "环比", "环比%")),
            allow_none=True,
            field_name=f"{ym}.mom_pct",
        )
        merged_by_ym[ym] = {
            "ym": ym,
            "revenue_ntd_billion": round(float(rev_b), 3),
            "yoy_pct": round(float(yoy), 2),
            "mom_pct": round(float(mom), 2) if mom is not None else None,
        }

    all_yms = sorted(merged_by_ym.keys())
    if len(all_yms) < 6:
        raise ValueError(f"TSMC 合并后仅有 {len(all_yms)} 个月数据，前端要求恰好 6 个月")
    latest6 = all_yms[-6:]
    monthly: List[Dict[str, Any]] = []
    for ym in latest6:
        item = dict(merged_by_ym[ym])
        prev_ym = shift_ym(ym, -1)
        if item["mom_pct"] is None and prev_ym in merged_by_ym:
            prev_rev = merged_by_ym[prev_ym]["revenue_ntd_billion"]
            if prev_rev > 0:
                item["mom_pct"] = round(100 * (item["revenue_ntd_billion"] / prev_rev - 1), 2)
        monthly.append(item)

    level, reason = _tsmc_signal(monthly)
    source_url = (
        meta.get("source_url")
        or old_tsmc.get("source_url")
        or f"https://investor.tsmc.com/english/monthly-revenue/{latest6[-1][:4]}"
    )
    tsmc = {
        "fetched_at": normalize_iso_timestamp(meta.get("fetched_at"), fallback=now),
        "source_url": source_url,
        "monthly": monthly,
        "trend_series": [r["yoy_pct"] for r in monthly],
        "signal_level": meta.get("signal_level") if meta.get("signal_level") in SIGNAL_LEVELS else level,
        "signal_reason": meta.get("signal_reason") or reason,
        "error": meta.get("error", None),
    }
    return {**existing, "updated_at": now, "tsmc": tsmc}


def _clean_upstream_supply(
    kind: str, payload: Any, existing: Dict[str, Any]
) -> Dict[str, Any]:
    now = utc_now_iso()
    result = json.loads(json.dumps(existing)) if existing else {}
    updates: Dict[str, Dict[str, Any]] = {}

    if kind == "json" and isinstance(payload, dict) and any(g in payload for g in SUPPLY_GROUPS):
        for grp in SUPPLY_GROUPS:
            companies = (payload.get(grp) or {}).get("companies", {})
            for code, row in companies.items():
                updates.setdefault(str(code), {}).update(row)
    else:
        rows = payload if isinstance(payload, list) else [payload]
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(pick_field(row, ("code", "stock_id", "公司代码", "代码", "company_code")) or "").strip()
            if code not in SUPPLY_CODE_TO_GROUP:
                raise ValueError(f"未知台厂代码 {code!r}，支持: {sorted(SUPPLY_CODE_TO_GROUP)}")
            ym = normalize_ym(pick_field(row, ("ym", "month", "月份", "年月")))
            rev_ntd = parse_number(
                pick_field(row, ("revenue_ntd", "营收_新台币元", "revenue")),
                as_int=True,
                allow_none=True,
                field_name=f"{code}.revenue_ntd",
            )
            if rev_ntd is None:
                rev_k = parse_number(
                    pick_field(row, ("revenue_ntd_thousand", "营收_千元")),
                    allow_none=True,
                    field_name=f"{code}.revenue_ntd_thousand",
                )
                if rev_k is not None:
                    rev_ntd = int(round(rev_k * 1000))
            if rev_ntd is None:
                rev_yi = parse_number(
                    pick_field(row, ("revenue_ntd_yi", "revenue_ntd_100m", "营收_亿新台币")),
                    allow_none=True,
                    field_name=f"{code}.revenue_ntd_yi",
                )
                if rev_yi is not None:
                    rev_ntd = int(round(rev_yi * 1e8))
            if rev_ntd is None or rev_ntd <= 0:
                raise ValueError(f"{code} {ym} 缺少有效营收（revenue_ntd / revenue_ntd_thousand / revenue_ntd_yi）")
            entry = updates.setdefault(code, {"revenues_ntd": {}})
            entry.setdefault("revenues_ntd", {})[ym] = int(rev_ntd)
            for opt in ("yoy_pct", "mom_pct"):
                val = parse_number(pick_field(row, (opt,)), allow_none=True, field_name=f"{code}.{opt}")
                if val is not None:
                    entry[opt] = round(float(val), 2)
            src = pick_field(row, ("source_url", "来源"))
            if src:
                entry["source_url"] = str(src).strip()

    for code, patch in updates.items():
        grp, default_name = SUPPLY_CODE_TO_GROUP[code]
        grp_obj = result.setdefault(grp, {"companies": {}, "error": None})
        old_row = dict(grp_obj.setdefault("companies", {}).get(code, {}))
        revenues: Dict[str, int] = {
            normalize_ym(k): int(v) for k, v in (old_row.get("revenues_ntd") or {}).items()
        }
        for k, v in (patch.get("revenues_ntd") or {}).items():
            revenues[normalize_ym(k)] = int(parse_number(v, as_int=True, allow_none=False, field_name=f"{code}.{k}"))
        if "ym" in patch and "revenue_ntd" in patch:
            ym_p = normalize_ym(patch["ym"])
            revenues[ym_p] = int(
                parse_number(patch["revenue_ntd"], as_int=True, allow_none=False, field_name=f"{code}.revenue_ntd")
            )
        if not revenues:
            raise ValueError(f"{code} 缺少营收月度数据")
        ym = max(revenues.keys())
        revenues = {k: v for k, v in sorted(revenues.items()) if shift_ym(ym, -23) <= k <= ym}
        cur_rev = revenues[ym]
        prev_yr = revenues.get(shift_ym(ym, -12))
        prev_mo = revenues.get(shift_ym(ym, -1))
        yoy = (
            round(100 * (cur_rev / prev_yr - 1), 2)
            if prev_yr
            else parse_number(patch.get("yoy_pct", old_row.get("yoy_pct")), allow_none=False, field_name=f"{code}.yoy_pct")
        )
        mom = (
            round(100 * (cur_rev / prev_mo - 1), 2)
            if prev_mo
            else parse_number(patch.get("mom_pct", old_row.get("mom_pct")), allow_none=False, field_name=f"{code}.mom_pct")
        )
        months: List[str] = []
        for i in range(12):
            m = shift_ym(ym, -i)
            if m not in revenues:
                break
            months.insert(0, m)
        sig = "high" if yoy < 0 else ("elevated" if mom < 0 else "normal")
        grp_obj["companies"][code] = {
            "name": patch.get("name") or old_row.get("name") or default_name,
            "ym": ym,
            "revenue_ntd": cur_rev,
            "yoy_pct": float(yoy),
            "mom_pct": float(mom),
            "revenues_ntd": revenues,
            "months": months,
            "trend_series": [revenues[m] / 1e8 for m in months],
            "signal_level": sig,
            "source_url": patch.get("source_url") or old_row.get("source_url") or "manual_import",
            "history_url": patch.get("history_url", old_row.get("history_url")),
            "fetched_at": normalize_iso_timestamp(patch.get("fetched_at"), fallback=now),
            "stale": False,
            "error": patch.get("error", None),
        }
        errs = [f"{c} {r['error']}" for c, r in grp_obj["companies"].items() if r.get("error")]
        grp_obj["error"] = " / ".join(errs) or None

    result["updated_at"] = now
    return result


def _clean_upstream_benchmarks(
    kind: str, payload: Any, existing: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    rows = payload if isinstance(payload, list) else [payload]
    by_id = {r["id"]: dict(r) for r in existing if isinstance(r, dict) and r.get("id")}
    order = [r["id"] for r in existing if isinstance(r, dict) and r.get("id")]

    def _split_list(val: Any) -> List[str]:
        if isinstance(val, list):
            return [str(v).strip() for v in val if str(v).strip()]
        return [s.strip() for s in re.split(r"[|;\n]+", str(val or "")) if s.strip()]

    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = str(pick_field(row, ("id", "node_id", "编号")) or "").strip()
        if not rid:
            raise ValueError("基准记录缺少 id（如 hbm / interconnect / physical_infra）")
        base = dict(by_id.get(rid, {"id": rid, "status": "benchmark", "trend_series": []}))
        for f in ("name", "status_label", "cadence", "proxy_source", "core_driver", "kill_switch"):
            v = pick_field(row, (f,))
            if v is not None:
                base[f] = str(v).strip()
        for lf in ("key_metrics", "watch_points"):
            v = pick_field(row, (lf,))
            if v is not None:
                base[lf] = _split_list(v)
        if "trend_series" in row and isinstance(row["trend_series"], list):
            base["trend_series"] = row["trend_series"]
        base["status"] = "benchmark"
        by_id[rid] = base
        if rid not in order:
            order.append(rid)

    return [by_id[rid] for rid in order]


def _clean_live_metrics(
    kind: str, payload: Any, existing: Dict[str, Any]
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("live_metrics 清洗当前需传入 JSON 对象（支持只传部分模块，如 openrouter/vast_ai/status_pages）")
    now = utc_now_iso()
    result = json.loads(json.dumps(existing)) if existing else {"status_pages": [], "placeholders": []}

    if "status_pages" in payload:
        incoming_pages = payload["status_pages"]
        if not isinstance(incoming_pages, list):
            raise ValueError("status_pages 必须为数组")
        by_vendor = {r["vendor"]: dict(r) for r in result.get("status_pages", []) if isinstance(r, dict) and r.get("vendor")}
        for row in incoming_pages:
            v = row.get("vendor")
            if v not in ("OpenAI", "Anthropic"):
                raise ValueError(f"无效厂商: {v!r}")
            cleaned = dict(by_vendor.get(v, {}))
            cleaned.update(row)
            for cf in ("incidents_7d", "incidents_30d", "api_load_hits_7d", "api_load_hits_30d", "history_added_30d"):
                if cf in cleaned:
                    cleaned[cf] = parse_number(cleaned[cf], as_int=True, allow_none=True, field_name=f"{v}.{cf}")
            if cleaned.get("signal_level") not in SIGNAL_LEVELS:
                hits = cleaned.get("api_load_hits_7d")
                cleaned["signal_level"] = (
                    "unknown" if hits is None else ("high" if hits >= 3 else ("elevated" if hits >= 1 else "normal"))
                )
            by_vendor[v] = cleaned
        result["status_pages"] = [by_vendor[v] for v in ("OpenAI", "Anthropic") if v in by_vendor]
        result["status_pages_updated_at"] = normalize_iso_timestamp(payload.get("status_pages_updated_at"), fallback=now)

    if "openrouter" in payload:
        item = {**(result.get("openrouter") or {}), **payload["openrouter"]}
        for cf in ("total_models", "free_models", "high_price_models", "unknown_prompt_prices"):
            if cf in item:
                item[cf] = parse_number(item[cf], as_int=True, allow_none=True, field_name=f"openrouter.{cf}")
        if item.get("high_price_pct") is None and item.get("total_models") and item.get("high_price_models") is not None:
            item["high_price_pct"] = round(100 * item["high_price_models"] / item["total_models"], 2)
        elif item.get("high_price_pct") is not None:
            item["high_price_pct"] = round(float(parse_number(item["high_price_pct"], allow_none=False, field_name="openrouter.high_price_pct")), 2)
        item["updated_at"] = normalize_iso_timestamp(item.get("updated_at"), fallback=now)
        item.setdefault("signal_level", "normal")
        result["openrouter"] = item

    if "vast_ai" in payload:
        item = {**(result.get("vast_ai") or {}), **payload["vast_ai"]}
        gpus = item.get("gpus") or {}
        cleaned_gpus = {}
        for gname, grow in gpus.items():
            g = dict(grow)
            g["available_count"] = parse_number(g.get("available_count"), as_int=True, allow_none=True, field_name=f"vast.{gname}.available_count")
            g["min_dph_usd"] = parse_number(g.get("min_dph_usd"), allow_none=True, field_name=f"vast.{gname}.min_dph_usd")
            g["median_dph_usd"] = parse_number(g.get("median_dph_usd"), allow_none=True, field_name=f"vast.{gname}.median_dph_usd")
            if g.get("spread_dph_usd") is None and g["median_dph_usd"] is not None and g["min_dph_usd"] is not None:
                g["spread_dph_usd"] = round(max(0.0, g["median_dph_usd"] - g["min_dph_usd"]), 4)
            else:
                g["spread_dph_usd"] = parse_number(g.get("spread_dph_usd"), allow_none=True, field_name=f"vast.{gname}.spread_dph_usd")
            cleaned_gpus[gname] = g
        if cleaned_gpus:
            item["gpus"] = cleaned_gpus
        if "h100" in item and isinstance(item["h100"], dict):
            h = dict(item["h100"])
            h["available_count"] = parse_number(h.get("available_count"), as_int=True, allow_none=True, field_name="vast.h100.available_count")
            h["min_dph_usd"] = parse_number(h.get("min_dph_usd"), allow_none=True, field_name="vast.h100.min_dph_usd")
            h["median_dph_usd"] = parse_number(h.get("median_dph_usd"), allow_none=True, field_name="vast.h100.median_dph_usd")
            if h.get("spread_dph_usd") is None and h["median_dph_usd"] is not None and h["min_dph_usd"] is not None:
                h["spread_dph_usd"] = round(max(0.0, h["median_dph_usd"] - h["min_dph_usd"]), 4)
            else:
                h["spread_dph_usd"] = parse_number(h.get("spread_dph_usd"), allow_none=True, field_name="vast.h100.spread_dph_usd")
            item["h100"] = h
            if item.get("signal_level") not in SIGNAL_LEVELS and h.get("median_dph_usd") is not None:
                med = h["median_dph_usd"]
                item["signal_level"] = "high" if med < 2.0 else ("elevated" if med <= 2.8 else "normal")
        if item.get("available_count") is None and cleaned_gpus:
            item["available_count"] = sum(g["available_count"] or 0 for g in cleaned_gpus.values())
        else:
            item["available_count"] = parse_number(item.get("available_count"), as_int=True, allow_none=True, field_name="vast.available_count")
        item["updated_at"] = normalize_iso_timestamp(item.get("updated_at"), fallback=now)
        result["vast_ai"] = item

    result["updated_at"] = normalize_iso_timestamp(payload.get("updated_at"), fallback=now)
    return result


def _clean_downstream_metrics(
    kind: str, payload: Any, existing: Dict[str, Any]
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("downstream 清洗需传入 JSON 对象（支持任意子集：sdk_downloads / ai_cves / app_store / vscode）")
    now = utc_now_iso()
    result = json.loads(json.dumps(existing)) if existing else {}

    if "sdk_downloads" in payload:
        sdk = {**(result.get("sdk_downloads") or {}), **payload["sdk_downloads"]}
        pkgs = sdk.get("packages") or {}
        if pkgs and all(isinstance(p.get("trend_series"), list) and len(p["trend_series"]) == 8 for p in pkgs.values()):
            for pname, p in pkgs.items():
                series = [int(parse_number(v, as_int=True, allow_none=False, field_name=f"D1.{pname}")) for v in p["trend_series"]]
                p["trend_series"] = series
                p["weekly_downloads"] = series[-1]
                p["wow_pct"] = _growth_pct(series[-2], series[-1])
            total_series = [sum(vals) for vals in zip(*(p["trend_series"] for p in pkgs.values()))]
            sdk["trend_series"] = total_series
        elif isinstance(sdk.get("trend_series"), list):
            sdk["trend_series"] = [int(parse_number(v, as_int=True, allow_none=False, field_name="D1.trend_series")) for v in sdk["trend_series"]]
        if isinstance(sdk.get("trend_series"), list) and len(sdk["trend_series"]) == 8:
            s = sdk["trend_series"]
            sdk["total_weekly_downloads"] = s[-1]
            sdk["wow_pct"] = _growth_pct(s[-2], s[-1])
            if sdk.get("signal_level") not in SIGNAL_LEVELS:
                a, b, c, d = s[-4:]
                sdk["signal_level"] = "high" if a > b > c > d else ("normal" if (c and 100 * d > 105 * c) or b < c < d else "elevated")
        sdk["fetched_at"] = normalize_iso_timestamp(sdk.get("fetched_at"), fallback=now)
        sdk["stale"] = bool(sdk.get("stale", False))
        sdk.setdefault("error", None)
        result["sdk_downloads"] = sdk

    if "ai_cves" in payload:
        cve = {**(result.get("ai_cves") or {}), **payload["ai_cves"]}
        if isinstance(cve.get("trend_series"), list):
            cve["trend_series"] = [int(parse_number(v, as_int=True, allow_none=False, field_name="D2.trend_series")) for v in cve["trend_series"]]
            if len(cve["trend_series"]) == 4:
                cve["last_7d_count"] = cve["trend_series"][-1]
        for k in ("last_30d_count", "high_critical_7d_count", "high_critical_count", "unrated_count"):
            if k in cve and cve[k] is not None:
                cve[k] = parse_number(cve[k], as_int=True, allow_none=False, field_name=f"D2.{k}")
        if cve.get("last_30d_count") and cve.get("high_critical_count") is not None:
            cve["high_critical_pct"] = round(100 * cve["high_critical_count"] / cve["last_30d_count"], 2)
        cve["fetched_at"] = normalize_iso_timestamp(cve.get("fetched_at"), fallback=now)
        cve["stale"] = bool(cve.get("stale", False))
        cve.setdefault("error", None)
        result["ai_cves"] = cve

    if "app_store" in payload:
        store = {**(result.get("app_store") or {}), **payload["app_store"]}
        apps = []
        for a in store.get("apps") or []:
            apps.append(
                {
                    "rank": int(parse_number(a["rank"], as_int=True, allow_none=False, field_name="D3.rank")),
                    "app_id": str(a["app_id"]).strip(),
                    "name": str(a.get("name") or APP_STORE_SAMPLE.get(str(a["app_id"]), "")).strip(),
                    "title": str(a.get("title") or a.get("name") or "").strip(),
                }
            )
        apps.sort(key=lambda x: x["rank"])
        store["apps"] = apps
        store["seats"] = len(apps)
        store["best_rank"] = apps[0]["rank"] if apps else None
        store.setdefault("sample", APP_STORE_SAMPLE)
        store["signal_level"] = store.get("signal_level") if store.get("signal_level") in SIGNAL_LEVELS else ("normal" if apps else "elevated")
        store["fetched_at"] = normalize_iso_timestamp(store.get("fetched_at"), fallback=now)
        store["stale"] = bool(store.get("stale", False))
        store.setdefault("error", None)
        result["app_store"] = store

    if "vscode" in payload:
        vs = {**(result.get("vscode") or {}), **payload["vscode"]}
        plugins = {}
        for key, p in (vs.get("plugins") or {}).items():
            plugins[key] = {
                "name": str(p.get("name") or VSCODE_PLUGINS.get(key, key)).strip(),
                "installs": int(parse_number(p["installs"], as_int=True, allow_none=False, field_name=f"D4.{key}.installs")),
                "rating": float(parse_number(p["rating"], allow_none=False, field_name=f"D4.{key}.rating")),
            }
        vs["plugins"] = plugins
        vs["total_installs"] = sum(p["installs"] for p in plugins.values())
        vs.setdefault("signal_level", "normal")
        vs["fetched_at"] = normalize_iso_timestamp(vs.get("fetched_at"), fallback=now)
        vs["stale"] = bool(vs.get("stale", False))
        vs.setdefault("error", None)
        result["vscode"] = vs

    result["updated_at"] = normalize_iso_timestamp(payload.get("updated_at"), fallback=now)
    return result


def _clean_history_snapshots(
    kind: str, payload: Any, existing: Dict[str, Any]
) -> Dict[str, Any]:
    days: Dict[str, Dict[str, Any]] = json.loads(json.dumps(existing)) if existing else {}
    if kind == "json" and isinstance(payload, dict):
        for raw_day, metrics in payload.items():
            day, _, _ = parse_date_fields(raw_day)
            if not day:
                raise ValueError(f"无效历史归档日期: {raw_day!r}")
            if not isinstance(metrics, dict):
                raise ValueError(f"{day} 对应数据必须为对象")
            target = days.setdefault(day, {})
            for mid, val in metrics.items():
                if mid in ("U2", "U3", "U4") and isinstance(val, dict):
                    target.setdefault(mid, {}).update(val)
                else:
                    target[mid] = val
    else:
        # 支持 CSV/Excel 长表：date, metric_id, field, value 或宽表：date, metric_id, <字段...>
        rows = payload if isinstance(payload, list) else [payload]
        for row in rows:
            if not isinstance(row, dict):
                continue
            day, _, _ = parse_date_fields(pick_field(row, ("date", "日期", "day")))
            mid = str(pick_field(row, ("metric_id", "id", "指标编号", "metric")) or "").strip().upper()
            if not day or not mid:
                raise ValueError(f"历史归档行缺少 date 或 metric_id: {row}")
            target = days.setdefault(day, {}).setdefault(mid, {})
            if "field" in row and "value" in row:
                fname = str(row["field"]).strip()
                raw_v = row["value"]
                if fname == "top_model":
                    target[fname] = str(raw_v).strip()
                else:
                    target[fname] = parse_number(raw_v, allow_none=True, field_name=f"{day}.{mid}.{fname}")
            else:
                for k, v in row.items():
                    if k.strip().lower() in ("date", "日期", "day", "metric_id", "id", "指标编号", "metric"):
                        continue
                    if v is None or str(v).strip() == "":
                        continue
                    if k.strip() == "top_model":
                        target[k.strip()] = str(v).strip()
                    else:
                        target[k.strip()] = parse_number(v, allow_none=True, field_name=f"{day}.{mid}.{k}")
    return dict(sorted(days.items()))


METRICS_TARGET_MAP = {
    "upstream_tsmc": ("upstream_metrics.json", _clean_upstream_tsmc, validate_upstream_metrics_data),
    "upstream_supply": ("upstream_supply_chain.json", _clean_upstream_supply, validate_upstream_supply_data),
    "upstream_benchmarks": ("upstream_benchmarks.json", _clean_upstream_benchmarks, validate_upstream_benchmarks_data),
    "live_metrics": ("live_metrics.json", _clean_live_metrics, validate_live_metrics_data),
    "downstream": ("downstream_metrics.json", _clean_downstream_metrics, validate_downstream_metrics_data),
    "history": ("history_snapshots.json", _clean_history_snapshots, validate_history_snapshots_data),
}


def run_metrics(args: argparse.Namespace) -> int:
    filename, cleaner, validator = METRICS_TARGET_MAP[args.target]
    output_dir = Path(args.output_dir)
    existing_dir = Path(args.existing_dir) if args.existing_dir else output_dir
    existing_path = existing_dir / filename
    existing = parse_strict_json(existing_path) if existing_path.exists() else ([] if args.target == "upstream_benchmarks" else {})

    kind, payload = load_input_file(Path(args.input), sheet=args.sheet)
    cleaned = cleaner(kind, payload, existing)
    errs, warns, desc = validator(cleaned)
    if errs:
        raise ValueError(f"{filename} 清洗后未通过契约校验:\n  - " + "\n  - ".join(errs))

    print(f"[metrics:{args.target}] 校验通过 -> {filename} ({desc})")
    for w in warns:
        print(f"  ! {w}")

    if args.dry_run:
        print("[dry-run] 未写入任何文件。")
        return 0

    out_path = output_dir / filename
    atomic_write_json(out_path, cleaned, backup=args.backup)
    print(f"[metrics:{args.target}] 已原子写入 {out_path}")
    return 0


# ---------------------------------------------------------------------------
# 模块 4：企业采纳 Watchlist 清洗与合并（watchlist）
# ---------------------------------------------------------------------------

STAGE_ALIASES = {**{k.lower(): k for k in WATCHLIST_STAGES}, **{v.lower(): k for k, v in WATCHLIST_STAGES.items()}}
PRICING_ALIASES = {**{k.lower(): k for k in WATCHLIST_PRICING}, **{v.lower(): k for k, v in WATCHLIST_PRICING.items()}}
VERTICAL_ALIASES = {**{k.lower(): k for k in WATCHLIST_VERTICALS}, **{v.lower(): k for k, v in WATCHLIST_VERTICALS.items()}}
ROLE_ALIASES = {**{k.lower(): k for k in WATCHLIST_ROLES}, **{v.lower(): k for k, v in WATCHLIST_ROLES.items()}}


def _map_enum(val: Any, aliases: Dict[str, str], field: str, allow_none: bool = True) -> Optional[str]:
    if val is None or str(val).strip() in ("", "-", "—", "待核实", "null", "None"):
        if allow_none:
            return None
        raise ValueError(f"{field} 不能为空")
    text = str(val).strip()
    mapped = aliases.get(text.lower())
    if not mapped:
        raise ValueError(f"{field} 枚举值无效: {val!r}（允许值: {sorted(set(aliases.values()))}）")
    return mapped


def run_watchlist(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    existing_dir = Path(args.existing_dir) if args.existing_dir else output_dir
    c_existing_path = existing_dir / "companies.json"
    s_existing_path = existing_dir / "quarterly_snapshots.json"

    companies: List[Dict[str, Any]] = parse_strict_json(c_existing_path) if c_existing_path.exists() else []
    snapshots: List[Dict[str, Any]] = parse_strict_json(s_existing_path) if s_existing_path.exists() else []

    kind, payload = load_input_file(Path(args.input), sheet=args.sheet)
    rows = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
    if not rows:
        raise ValueError("输入文件为空，无可清洗的 Watchlist 记录")

    mode = args.kind
    if mode == "auto":
        sample = rows[0]
        if pick_field(sample, ("snapshot_qtr", "季度", "quarter")) is not None:
            mode = "snapshots"
        elif pick_field(sample, ("vertical", "行业", "role_type", "样本类型")) is not None:
            mode = "companies"
        else:
            raise ValueError("无法自动识别 Watchlist 类型，请通过 --kind companies 或 --kind snapshots 指定")

    if mode == "companies":
        by_cid = {c["company_id"]: dict(c) for c in companies}
        order = [c["company_id"] for c in companies]
        added = updated = 0
        for row in rows:
            cid = str(pick_field(row, ("company_id", "公司编号", "id")) or "").strip()
            name = str(pick_field(row, ("name", "公司名称", "公司")) or "").strip()
            if not cid or not name:
                raise ValueError(f"公司记录缺少 company_id 或 name: {row}")
            item = {
                "company_id": cid,
                "name": name,
                "yc_batch": str(pick_field(row, ("yc_batch", "批次"), default="") or "").strip(),
                "vertical": _map_enum(pick_field(row, ("vertical", "行业")), VERTICAL_ALIASES, f"{cid}.vertical", allow_none=False),
                "website_url": str(pick_field(row, ("website_url", "官网"), default="") or "").strip(),
                "careers_url": str(pick_field(row, ("careers_url", "招聘页"), default="") or "").strip(),
                "core_legacy_sys": str(pick_field(row, ("core_legacy_sys", "对接系统"), default="") or "").strip(),
                "role_type": _map_enum(pick_field(row, ("role_type", "样本类型")), ROLE_ALIASES, f"{cid}.role_type", allow_none=False),
            }
            if cid in by_cid:
                updated += 1
            else:
                order.append(cid)
                added += 1
            by_cid[cid] = item
        companies = [by_cid[cid] for cid in order]
        ce, cw, cd, se, sw, sd = validate_watchlist_data(companies, snapshots)
        if ce or se:
            raise ValueError("Watchlist 校验失败:\n  - " + "\n  - ".join(ce + se))
        print(f"[watchlist:companies] 新增 {added} / 更新 {updated} | 校验通过: {cd}")
        if args.dry_run:
            print("[dry-run] 未写入任何文件。")
            return 0
        atomic_write_json(output_dir / "companies.json", companies, backup=args.backup)
        print(f"[watchlist:companies] 已原子写入 {output_dir / 'companies.json'}")
        return 0

    # snapshots 模式
    by_key = {(s["company_id"], s["snapshot_qtr"]): dict(s) for s in snapshots}
    order_keys = [(s["company_id"], s["snapshot_qtr"]) for s in snapshots]
    added = updated = 0
    for row in rows:
        cid = str(pick_field(row, ("company_id", "公司编号", "id")) or "").strip()
        qtr = normalize_quarter(pick_field(row, ("snapshot_qtr", "季度", "quarter")))
        key = (cid, qtr)
        base = dict(by_key.get(key, {"company_id": cid, "snapshot_qtr": qtr}))
        base["company_id"] = cid
        base["snapshot_qtr"] = qtr
        base["funding_stage"] = _map_enum(
            pick_field(row, ("funding_stage", "融资阶段"), default=base.get("funding_stage")),
            STAGE_ALIASES,
            f"{cid}:{qtr}.funding_stage",
            allow_none=True,
        )
        base["pricing_type"] = _map_enum(
            pick_field(row, ("pricing_type", "定价方式"), default=base.get("pricing_type")),
            PRICING_ALIASES,
            f"{cid}:{qtr}.pricing_type",
            allow_none=True,
        )
        base["funding_total_usd"] = parse_number(
            pick_field(row, ("funding_total_usd", "累计融资", "累计融资（万美元）"), default=base.get("funding_total_usd")),
            allow_none=True,
            field_name=f"{cid}:{qtr}.funding_total_usd",
        )
        base["headcount_qoq_pct"] = parse_number(
            pick_field(row, ("headcount_qoq_pct", "人数环比", "团队环比"), default=base.get("headcount_qoq_pct")),
            allow_none=True,
            field_name=f"{cid}:{qtr}.headcount_qoq_pct",
        )
        int_specs = (
            ("months_since_batch", ("months_since_batch", "距批次", "距批次（月）")),
            ("headcount_total", ("headcount_total", "团队人数")),
            ("open_roles_total", ("open_roles_total", "在招总岗数")),
            ("open_roles_delivery_gtm", ("open_roles_delivery_gtm", "交付在招", "交付 / 销售在招")),
            ("open_roles_eng_ai", ("open_roles_eng_ai", "研发在招", "算法 / 大模型 / 后端在招")),
            ("logo_wall_count", ("logo_wall_count", "展示客户数")),
        )
        for fname, aliases in int_specs:
            base[fname] = parse_number(
                pick_field(row, aliases, default=base.get(fname)),
                as_int=True,
                allow_none=True,
                field_name=f"{cid}:{qtr}.{fname}",
            )
        notes = pick_field(row, ("signal_notes", "信号备注", "信号备注与来源"), default=base.get("signal_notes", ""))
        base["signal_notes"] = str(notes or "").strip()
        base["q_score"] = calculate_q_score(base)
        if key in by_key:
            updated += 1
        else:
            order_keys.append(key)
            added += 1
        by_key[key] = base

    merged_snapshots = [by_key[k] for k in order_keys]
    ce, cw, cd, se, sw, sd = validate_watchlist_data(companies, merged_snapshots)
    if ce or se:
        raise ValueError("Watchlist 快照校验失败:\n  - " + "\n  - ".join(ce + se))
    print(f"[watchlist:snapshots] 新增 {added} / 更新 {updated} | 校验通过: {sd}")
    if args.dry_run:
        print("[dry-run] 未写入任何文件。")
        return 0
    atomic_write_json(output_dir / "quarterly_snapshots.json", merged_snapshots, backup=args.backup)
    print(f"[watchlist:snapshots] 已原子写入 {output_dir / 'quarterly_snapshots.json'}")
    return 0


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clean_data.py",
        description="AI Scout 数据校验与格式化清洗工具（仅输出标准化数据，不修改任何前端文件）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. validate
    p_val = sub.add_parser("validate", help="只读校验 output/ 下全部看板 JSON 契约")
    p_val.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="待校验目录（默认 output/）")
    p_val.add_argument("--strict", action="store_true", help="将警告/提示也视为校验失败")
    p_val.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出校验报告")

    # 2. corpus
    p_cor = sub.add_parser("corpus", help="清洗、打标并输出企业采纳语料 tagged_corpus_v1.json")
    p_cor.add_argument("--input", required=True, help="新语料文件路径（支持 .csv / .xlsx / .json / .jsonl）")
    p_cor.add_argument("--sheet", default=None, help="Excel 工作表名称（可选）")
    mode = p_cor.add_mutually_exclusive_group()
    mode.add_argument("--merge", action="store_true", default=True, help="与现有语料库增量合并（默认）")
    mode.add_argument("--replace", dest="merge", action="store_false", help="全量重建语料库")
    p_cor.add_argument("--existing", default=None, help="增量合并时的基准 tagged_corpus_v1.json 路径（可选）")
    p_cor.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="输出目录（默认 output/）")
    p_cor.add_argument("--base-qtr", default="2026Q2", help="对比基准季度（默认 2026Q2）")
    p_cor.add_argument("--end-qtr", default="2026Q4", help="对比目标季度（默认 2026Q4）")
    p_cor.add_argument("--dry-run", action="store_true", help="仅校验并打印摘要，不写入文件")
    p_cor.add_argument("--backup", action="store_true", help="覆写前备份原文件")

    # 3. metrics
    p_met = sub.add_parser("metrics", help="清洗并合并上/中/下游景气度指标与日度历史快照")
    p_met.add_argument(
        "--target",
        required=True,
        choices=tuple(METRICS_TARGET_MAP.keys()),
        help="目标指标模块",
    )
    p_met.add_argument("--input", required=True, help="新指标文件路径（支持 .json / .csv / .xlsx）")
    p_met.add_argument("--sheet", default=None, help="Excel 工作表名称（可选）")
    p_met.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="输出目录（默认 output/）")
    p_met.add_argument("--existing-dir", default=None, help="增量合并基准目录（默认同 --output-dir）")
    p_met.add_argument("--dry-run", action="store_true", help="仅校验并打印摘要，不写入文件")
    p_met.add_argument("--backup", action="store_true", help="覆写前备份原文件")

    # 4. watchlist
    p_wat = sub.add_parser("watchlist", help="清洗垂直 AI Agent Watchlist 公司表或季度快照（自动算 Q Score）")
    p_wat.add_argument("--input", required=True, help="输入文件路径（支持 .csv / .xlsx / .json / .jsonl）")
    p_wat.add_argument(
        "--kind",
        default="auto",
        choices=("auto", "companies", "snapshots"),
        help="输入表类型（默认自动识别）",
    )
    p_wat.add_argument("--sheet", default=None, help="Excel 工作表名称（可选）")
    p_wat.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="输出目录（默认 output/）")
    p_wat.add_argument("--existing-dir", default=None, help="基准目录（默认同 --output-dir）")
    p_wat.add_argument("--dry-run", action="store_true", help="仅校验并打印摘要，不写入文件")
    p_wat.add_argument("--backup", action="store_true", help="覆写前备份原文件")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            return run_validate(Path(args.output_dir), strict=args.strict, as_json=args.as_json)
        if args.command == "corpus":
            return run_corpus(args)
        if args.command == "metrics":
            return run_metrics(args)
        if args.command == "watchlist":
            return run_watchlist(args)
        parser.error(f"未知子命令: {args.command}")
        return 2
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
