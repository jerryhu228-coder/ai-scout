"""M8 · 两次批量查询，仅汇总 PeeringDB 公开的在用 IX 接入记录。"""
import json
import re
from urllib.parse import urlencode

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

URL = "https://www.peeringdb.com/api/"
# PeeringDB net/40966、42754、42234、33996，Anthropic 按 ARIN AS399358 匹配。
ASNS = {232:"OpenAI", 401518:"OpenAI", 399358:"Anthropic", 63179:"xAI", 33425:"CoreWeave"}


def request(endpoint, fields, **filters):
    url = URL+endpoint+"?"+urlencode(dict(depth=0, fields=fields, **filters), safe=",")
    data = json.loads(bm.pm.fetch_bytes(url, "application/json", user_agent="AI-Scout/1.0 (daily IX capacity research)"))
    meta = data.get("meta") or {}
    bm.check(isinstance(data.get("data"), list) and not meta.get("next") and not meta.get("truncated"),
             f"{endpoint} 无有效完整数据")
    return data["data"]


def fetch(old, stamp):
    nets = request("net", "id,asn,name,status", asn__in=",".join(map(str, ASNS)))
    ids, errors = {}, {}
    for row in nets:
        asn = row["asn"]
        name = re.sub(r"[^a-z0-9]", "", row["name"].lower())
        if asn in ASNS and ASNS[asn].lower() in name and row.get("status") == "ok":
            bm.check(asn not in ids and row["id"] not in ids.values(), "网络编号冲突")
            ids[asn] = row["id"]
    bm.check(ids, "net 未匹配目标 ASN 与网络名称")
    ports = request("netixlan", "id,net_id,asn,speed,status,operational",
                    net_id__in=",".join(map(str, ids.values())))
    speeds = {asn:{} for asn in ids}
    for row in ports:
        asn = row["asn"]
        bm.check(asn in ids and ids[asn] == row["net_id"], "netixlan 网络与 ASN 不匹配")
        if row.get("status") != "ok" or row.get("operational") is not True:
            continue
        speed = row.get("speed")
        if not bm.count(speed) or not speed:
            errors[str(asn)] = "已排除未披露带宽的接入记录"
            continue
        bm.check(speeds[asn].setdefault(row["id"], speed) == speed, "同一接入记录带宽冲突")
    networks, observed = [], []
    for asn, vendor in ASNS.items():
        group = speeds.get(asn)
        if group:
            observed.append(asn)
        else:
            errors[str(asn)] = "未匹配网络" if asn not in ids else "无已披露速率的在用 IX 接入记录"
        networks.append(dict(vendor=vendor, asn=asn, net_id=ids.get(asn),
                             port_count=len(group) if group else None,
                             speed_mbps=sum(group.values()) if group else None))
    bm.check(observed, str(errors))
    count = sum(len(p) for p in speeds.values())
    tbps = sum(sum(p.values()) for p in speeds.values()) / 1_000_000
    return dict(networks=networks, observed_asns=observed, port_count=count, total_tbps=tbps,
                status="partial" if errors else "ok", source_error=errors or None,
                value=f"{tbps:g} Tbps", summary_note=f"{count} 条在用互联 · 覆盖 {len(observed)}/{len(ASNS)} 个 ASN")


if __name__ == "__main__":
    bm.collect_daily("M8", URL+"net", fetch)
