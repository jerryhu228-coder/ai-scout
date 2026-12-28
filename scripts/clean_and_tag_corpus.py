"""只读 AI 信源索引，按标题打标，输出全库、季度统计及排除日志。"""

import csv
import json
import re
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "raw_data" / "Scout_AI采集资料索引.xlsx"
OUTPUT = ROOT / "output"
COLUMNS = ("编号", "原文发布日期", "首次采集日期", "发布方／节目", "渠道", "AI 主题", "标题")
AUDIT_HEADER = ("编号", "原文发布日期", "发布方／节目", "标题", "attempted_track", "drop_reason")
Q2, Q4 = "2026Q2", "2026Q4"


def rule(layer, positive, negative):
    return layer, re.compile(positive, re.I), re.compile(negative, re.I)


TRACKS = {
    "Cybersecurity": rule(
        "downstream",
        r"\bcyber|\bsecurity\b|\bhacked\b|\bhacking\b|\bhacker\b|\bvulnerability|"
        r"\bmalware|\bexploit|\bblue/red team|网络安全|信息安全|网安|攻防|漏洞|黑客|权限|越狱",
        r"cybertruck|reward hacking|hackerrank|hackathon|life hack|rag is a hack|"
        r"ai hacks|ai alignment|对齐|哲学|有效利他|安全好用",
    ),
    "Video_Multimodal": rule(
        "downstream",
        r"\bvideo\b|\bsora\b|\bkling\b|\bveo\b|\bimage gen|\bmultimodal\b|"
        r"\baudio\b|\bvoice\b|\bduplex\b|视频|多模态|语音",
        r"youtube video|video podcast|audio version",
    ),
    "Coding_DevTools": rule(
        "downstream",
        r"\bcoding\b|\bclaude code\b|\bcodex\b|\bcursor\b|\bdeveloper|\bprogramming\b|"
        r"\bsoftware engineering\b|\bvibe coding\b|编程|代码|程序员",
        r"qr code|promo code|zip code|dress code",
    ),
    "Agents_Workflow": rule(
        "downstream",
        r"\bagent|\bagentic\b|\bmcp\b|\bworkflow|\bautomation\b|智能体|工作流",
        r"real estate agent|secret agent|travel agent",
    ),
    "Bio_Healthcare": rule(
        "downstream",
        r"\bbio\b|\bbiotech|\bdrug\b|\bhealth|\bmedical\b|\bprotein\b|\bclinic|医疗|医药|生物|制药|蛋白质",
        r"bio-security|biosecurity|mental health",
    ),
    "Robotics_Embodied": rule(
        "downstream",
        r"\brobot|\bhumanoid\b|\bembodied\b|\bphysical ai\b|机器人|具身",
        r"mr\. robot|robotaxi",
    ),
    "Quantum": rule("downstream", r"\bquantum\b|量子", r"quantum leap"),
    "Legal_Finance_SaaS": rule(
        "downstream",
        r"\blegal\b|\blaw\b|\bfinance\b|\bfinancial\b|\bsaas\b|\bcustomer service\b|法务|金融|客服|SaaS",
        r"scaling law|moore's law|bitter lesson",
    ),
    "Chips_HBM_Infra": rule(
        "upstream",
        r"\bnvidia\b|\bchip|\bgpu\b|\bhbm\b|\btsmc\b|\basics?\b|\bcapex\b|\bdata center|"
        r"\bdatacenter|\binference\b|\bpower\b|\benergy\b|\bnuclear\b|\bcooling\b|"
        r"算力|芯片|数据中心|液冷|电力|核电|光模块",
        r"potato chip|blue chip|willpower|brain power",
    ),
}

MODELS = {
    "OpenAI": r"\bopenai\b|\bgpt[-\s]?\d|\bchatgpt\b|\bo1\b|\bo3\b|\bsora\b|\bcodex\b",
    "Anthropic": r"\banthropic\b|\bclaude\b|\bopus\b|\bsonnet\b|\bhaiku\b",
    "Google": r"\bgoogle\b|\bgemini\b|\bdeepmind\b|\bveo\b",
    "Meta": r"\bmeta\b|\bllama\b",
    "DeepSeek": r"\bdeepseek\b",
    "xAI": r"\bxai\b|\bgrok\b",
    "MiniMax": r"\bminimax\b|海螺",
    "ThinkingMachines": r"\bthinking machines\b|\bthinky\b",
}


def date_fields(value):
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        try:
            value = datetime.fromisoformat(str(value).strip().replace("/", "-")).date()
        except ValueError:
            return "", "", ""
    pub_date = value.isoformat()
    return pub_date, pub_date[:7], f"{value.year}Q{(value.month - 1) // 3 + 1}"


def tag(title):
    tracks, layers, dropped = [], [], []
    for name, (layer, positive, negative) in TRACKS.items():
        if not positive.search(title):
            continue
        # 每个编号和赛道只记一次，保留所有命中的排除词原文。
        reasons = dict.fromkeys(negative.findall(title))
        if reasons:
            dropped.append((name, " | ".join(reasons)))
            continue
        tracks.append(name)
        if layer not in layers:
            layers.append(layer)
    models = [name for name, pattern in MODELS.items() if re.search(pattern, title, re.I)]
    if models:
        layers.append("midstream")
    return layers, tracks, models, dropped


def read_corpus():
    records, audit = [], []
    with SOURCE.open("rb") as src, closing(load_workbook(src, read_only=True, data_only=True)) as wb:
        sheet = wb["AI 信源索引"]
        header = next(sheet.iter_rows(max_row=1, values_only=True))
        indices = [header.index(name) for name in COLUMNS]
        for row in sheet.iter_rows(min_row=2, max_col=max(indices) + 1, values_only=True):
            if not any(row):
                continue
            uid, published, _collected, source, channel, topic, title = (row[i] for i in indices)
            # 首次采集日期不补入原文发布日期，缺日期的文章仍参与全库打标。
            pub_date, ym, quarter = date_fields(published)
            layers, tracks, models, dropped = tag(title or "")
            records.append({
                "id": uid, "pub_date": pub_date, "ym": ym, "quarter": quarter,
                "source": source, "channel": channel, "raw_topic": topic, "title": title,
                "layers": layers, "tracks": tracks, "models": models,
            })
            for name, reason in dropped:
                audit.append((uid, pub_date, source, title, name, reason))
    return records, audit


def growth_pct(before, after):
    if not before or after is None:
        return None
    return round(100 * (after - before) / before, 2)


def summarize(records, audit):
    quarters = {r["id"]: r["quarter"] for r in records}
    if len(quarters) != len(records) or not all(quarters):
        raise ValueError("索引中存在重复或空编号，请检查数据源。")
    totals = Counter(quarters.values())
    kept = Counter((r["quarter"], name) for r in records for name in r["tracks"])
    removed = Counter((quarters[uid], name) for uid, _, _, _, name, _ in audit)
    stats = {}
    for name, (layer, _, _) in TRACKS.items():
        item = {"layer": layer}
        shares = {}
        for q in (Q2, Q4):
            count = kept[q, name]
            shares[q] = 100 * count / totals[q] if totals[q] else None
            item[q] = {
                "before_count": count + removed[q, name],
                "count": count,
                "share_pct": round(shares[q], 2) if shares[q] is not None else None,
            }
        # 用未舍入的占比计算百分点差和相对增速，零基期的增速写为 null。
        item["share_change_pp"] = (
            round(shares[Q4] - shares[Q2], 2) if None not in shares.values() else None
        )
        item["share_growth_pct"] = growth_pct(shares[Q2], shares[Q4])
        item["count_growth_pct"] = growth_pct(kept[Q2, name], kept[Q4, name])
        item["is_early_watch"] = kept[Q2, name] < 5 and kept[Q4, name] < 5
        stats[name] = item
    return {
        "total_records": len(records),
        "undated_records": totals[""],
        "latest_pub_date": max((r["pub_date"] for r in records), default=""),
        "match_field": "title",
        "quarter_totals": {q: totals[q] for q in (Q2, Q4)},
        "tracks": stats,
        "dropped_matches": len(audit),
    }


def print_report(summary, audit):
    def fmt(value):
        return "N/A" if value is None else f"{value:.2f}"

    totals = summary["quarter_totals"]
    print(f"全库 {summary['total_records']} 篇，缺发布日期 {summary['undated_records']} 篇，"
          f"最晚发布日期 {summary['latest_pub_date']}")
    print(f"2026 Q2（{totals[Q2]} 篇）vs Q4（{totals[Q4]} 篇），占比分母为当季全库篇数。"
          " * 极早期观察池")
    print("赛道                   Q2篇   占比%   Q4篇   占比%   变化pp   占比增速%   篇数增速%")
    for name, item in summary["tracks"].items():
        label = name + (" *" if item["is_early_watch"] else "")
        q2, q4 = item[Q2], item[Q4]
        print(f"{label:<21}{q2['count']:>6}{fmt(q2['share_pct']):>8}"
              f"{q4['count']:>7}{fmt(q4['share_pct']):>8}{fmt(item['share_change_pp']):>9}"
              f"{fmt(item['share_growth_pct']):>12}{fmt(item['count_growth_pct']):>12}")
    cyber = summary["tracks"]["Cybersecurity"]
    print("\n▶ Cybersecurity 清洗前 → 清洗后")
    for q in (Q2, Q4):
        before, after = cyber[q]["before_count"], cyber[q]["count"]
        print(f"  {q}  {before} → {after} 篇（剔除 {before - after} 条）")
    print(f"\ndropped_audit.csv 共剔除 {len(audit)} 条赛道匹配，以下为前 {min(15, len(audit))} 条。")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(AUDIT_HEADER)
    writer.writerows(audit[:15])


def main():
    records, audit = read_corpus()
    summary = summarize(records, audit)
    OUTPUT.mkdir(exist_ok=True)
    with (OUTPUT / "tagged_corpus_v1.json").open("w", encoding="utf-8") as out:
        json.dump({"summary": summary, "records": records}, out, ensure_ascii=False, indent=2)
        out.write("\n")
    with (OUTPUT / "dropped_audit.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(AUDIT_HEADER)
        writer.writerows(audit)
    print_report(summary, audit)


if __name__ == "__main__":
    main()
