"""M11 · 全站下载榜和文本生成榜各一次请求，榜内按模型 ID 和父模型标签定位家族。"""
import re
from datetime import datetime, timedelta

if __package__:
    from . import batch_metrics as bm
else:
    import batch_metrics as bm

TOP = "https://huggingface.co/api/models?sort=downloads&direction=-1&limit=25"
RANKED = "https://huggingface.co/api/models?filter=text-generation&sort=downloads&direction=-1&limit=1000"
FAMILIES = {"DeepSeek":"deepseek-ai/deepseek", "Qwen":"qwen/qwen", "Llama":"meta-llama/"}


def public_rows(url, limit):
    rows = bm.pm.request(url)
    bm.check(isinstance(rows,list) and 0<len(rows)<=limit,"Hugging Face 榜单为空或格式异常")
    models = {}
    for r in rows:
        name = r["id"]
        bm.check(name and name not in models and bm.count(r["downloads"]) and bm.count(r["likes"]),
                 "模型 ID 重复或缺少下载、点赞数据")
        if r["private"] is False:
            models[name] = r
    return models


def classify(name, row):
    lower = name.lower()
    tags = [t.lower() for t in row["tags"]]
    parents = [t.split(":",2)[2] for t in tags if t.startswith("base_model:finetune:")]
    matches = [k for k,p in FAMILIES.items() if any(m.startswith(p) for m in parents)]
    if len(matches)==1:
        return matches[0],"finetune"
    for family, prefix in FAMILIES.items():
        if lower.startswith(prefix):
            # 仅纳入明确的 Base 版本和早期用裸尺寸命名的官方基座，排除推理、指令、量化等衍生版。
            base = re.fullmatch(r".+-base|qwen/qwen[12](?:\.5)?-(?:moe-a)?[\d.]+b|"
                                r"meta-llama/(?:meta-)?llama-[23](?:\.\d+)?-\d+b(?:-hf)?",lower)
            derived = any(t.startswith("base_model:") for t in tags)
            return family, "base" if base and not derived else "variant"
    return None,None


def fetch(old, stamp):
    top = public_rows(TOP,25)
    bm.check(len(top)==25,"下载榜未返回完整 Top 25")
    ranked = public_rows(RANKED,1000)
    now = datetime.fromisoformat(stamp)
    families, model_likes, models = {}, {}, []
    for name,r in ranked.items():
        family,kind = classify(name,r)
        if not family:
            continue
        created = datetime.fromisoformat(r["createdAt"])
        recent = kind=="finetune" and now-timedelta(days=90)<=created<=now
        models.append(dict(id=name,family=family,kind=kind,created_at=r["createdAt"],recent=recent,
                           downloads=r["downloads"],likes=r["likes"]))
        model_likes[name] = r["likes"]
    bm.check(any(r["kind"]=="base" for r in models),"未识别到目标家族基座，检查 Hugging Face 标签")
    for name in FAMILIES:
        group = [r for r in models if r["family"]==name]
        if group:
            families[name] = dict(models=len(group),downloads=sum(r["downloads"] for r in group),
                                  base_downloads=sum(r["downloads"] for r in group if r["kind"]=="base"),
                                  recent_finetunes=sum(r["recent"] for r in group),likes=sum(r["likes"] for r in group))
    missing = FAMILIES.keys()-families.keys()
    prior, last = next(bm.pm.prior_days("M11"),(None,{}))
    prior_likes = last.get("model_likes",{})
    common = model_likes.keys() & prior_likes.keys()
    delta = sum(model_likes[m]-prior_likes[m] for m in common) if common else None
    base = sum(r["downloads"] for r in models if r["kind"]=="base")
    recent = sum(r["recent"] for r in models)
    leaders = {name:r["downloads"] for name,r in top.items()}
    return dict(top25=leaders,top25_downloads=sum(leaders.values()),ranked_url=RANKED,ranked_size=len(ranked),
                families=families,models=models,model_likes=model_likes,base_downloads=base,
                family_downloads=sum(r["downloads"] for r in models),recent_finetunes=recent,
                likes=sum(model_likes.values()),likes_change=delta,prior_day=prior,comparable_models=len(common),
                status="partial" if missing else "ok",
                source_error="样本未覆盖 "+", ".join(sorted(missing)) if missing else None,
                value=f"{base:,} 次",summary_note=f"样本基座近 30 天下载 · 近 90 天新增热门微调 {recent} 个")


if __name__ == "__main__":
    bm.collect_daily("M11",TOP,fetch)
