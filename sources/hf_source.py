from __future__ import annotations

import sys

from common import norm_id, source_enabled


def fetch() -> list[dict]:
    if not source_enabled("hf"):
        return []

    out = []
    try:
        import requests

        resp = requests.get("https://huggingface.co/api/daily_papers", timeout=20)
        for item in resp.json():
            paper = item.get("paper", {}) or {}
            aid = norm_id(paper.get("id", "") or item.get("title", ""))
            if not aid:
                continue
            out.append({
                "id": aid,
                "title": (paper.get("title") or item.get("title") or "").strip(),
                "url": f"https://arxiv.org/abs/{aid}",
                "authors": [
                    a.get("name")
                    for a in paper.get("authors", [])
                    if a.get("name")
                ][:8],
                "abstract": (paper.get("summary") or "").strip(),
                "source": "hf",
                "found_via": f"hf-trending:{paper.get('upvotes', 0)}",
            })
    except Exception as e:
        print(f"[hf] 失败: {e}", file=sys.stderr)
    return out

