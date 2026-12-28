"""D17 · 全文检索召回候选，须有 8-K Item 1.05 元数据才计入事件披露。"""
if __package__:
    from .fetch_sec_ai_8k import URL, bm, search
else:
    from fetch_sec_ai_8k import URL, bm, search

QUERY = '"Item 1.05" OR "material cybersecurity incident"'


def fetch(old, stamp):
    prior = bm.pm.read(bm.pm.OUTPUT_DIR/"sec_ai_8k.json")
    reason = prior.get("sec_ai_8k",{}).get("source_error")
    if prior.get("updated_at","")[:10]==stamp[:10] and "SEC 停止同源请求" in str(reason):
        raise ValueError("D16 已触发同源降级，跳过查询 · "+reason)
    return search(QUERY,stamp,cyber=True)


if __name__ == "__main__":
    bm.collect_daily("D17",URL,fetch)
