"""状态页和市场抓取脚本共用的 HTTPS 请求与快照合并。"""

import fcntl
import json
import os
import ssl
from pathlib import Path
from urllib.request import Request, urlopen


# 调度器可指定临时输出目录，校验通过后再发布；单独执行保持原路径。
OUTPUT_DIR = Path(os.environ.get("AI_SCOUT_OUTPUT_DIR", Path(__file__).resolve().parents[1] / "output"))
OUTPUT = OUTPUT_DIR / "live_metrics.json"


def fetch_bytes(url, accept, body=None, *, user_agent="AI-Scout/1.0", timeout=12):
    context = ssl.create_default_context()
    # 部分 macOS Python 安装没有配置默认证书路径，始终保留 HTTPS 校验。
    system_ca = Path("/etc/ssl/cert.pem")
    if not context.cert_store_stats()["x509_ca"] and system_ca.is_file():
        context.load_verify_locations(cafile=str(system_ca))
    headers = {"User-Agent": user_agent, "Accept": accept}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode("utf-8")
    with urlopen(Request(url, data=body, headers=headers), timeout=timeout, context=context) as response:
        return response.read()


def save_metrics(path, updated_at, **updates):
    """网络请求结束后再加锁，两个脚本可并发抓取，仅合并自己负责的字段。"""
    path.parent.mkdir(exist_ok=True)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(data, dict) or not isinstance(data.get("status_pages", []), list):
            raise ValueError("原有快照格式异常，未覆盖文件")
        data.setdefault("status_pages", [])
        if "status_pages" in updates:
            data["status_pages_updated_at"] = updated_at
        elif data["status_pages"]:
            data.setdefault("status_pages_updated_at", data.get("updated_at"))
        data.update(updates)
        data["updated_at"] = updated_at
        data["placeholders"] = [
            item for item in data.get("placeholders", [])
            if item.get("metric_name") not in ("OpenRouter 分类份额", "Vast.ai 现货算力价差")
        ]
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                        encoding="utf-8")
        temp.replace(path)
        return data
    finally:
        os.close(directory)
