from __future__ import annotations

import datetime as dt
import sys

from common import norm_id, source_config, source_enabled


def _keep_by_keyword(item: dict, keywords: list[str]) -> bool:
    text = (item.get("title", "") + " " + item.get("abstract", "")).lower()
    return any(k.lower() in text for k in keywords)


def fetch_one(raw_id_or_url: str) -> dict | None:
    """按 arxiv id / abs url 抓单篇元数据，组成 candidate 结构。手动添加用。"""
    aid = norm_id(raw_id_or_url)
    if not aid:
        return None
    try:
        import arxiv

        client = arxiv.Client(page_size=1, delay_seconds=0, num_retries=3)
        paper = next(client.results(arxiv.Search(id_list=[aid])), None)
    except Exception as e:
        print(f"[arxiv] fetch_one 失败: {e}", file=sys.stderr)
        return None
    if paper is None:
        return None
    aid = norm_id(paper.entry_id) or aid
    return {
        "id": aid,
        "title": " ".join(paper.title.split()),
        "url": f"https://arxiv.org/abs/{aid}",
        "authors": [a.name for a in paper.authors][:8],
        "abstract": " ".join(paper.summary.split()),
        "source": "arxiv",
        "found_via": "manual",
    }


def fetch() -> list[dict]:
    if not source_enabled("arxiv"):
        return []

    cfg = source_config("arxiv")
    categories = cfg.get("categories") or ["cs.CL", "cs.CV", "cs.LG", "cs.AI"]
    days = int(cfg.get("days", 3))
    max_results = int(cfg.get("max_results", 300))
    prefilter = bool(cfg.get("prefilter_enabled", False))
    keywords = list(cfg.get("prefilter_keywords") or [])

    out = []
    try:
        import arxiv

        client = arxiv.Client(page_size=100, delay_seconds=3, num_retries=3)
        query = " OR ".join(f"cat:{c}" for c in categories)
        search = arxiv.Search(
            query=query,
            max_results=max_results,
            sort_by=arxiv.SortCriterion.SubmittedDate,
        )
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        for paper in client.results(search):
            if paper.published < cutoff:
                break
            aid = norm_id(paper.entry_id)
            item = {
                "id": aid,
                "title": " ".join(paper.title.split()),
                "url": f"https://arxiv.org/abs/{aid}",
                "authors": [a.name for a in paper.authors][:8],
                "abstract": " ".join(paper.summary.split()),
                "source": "arxiv",
                "found_via": "arxiv:" + ",".join(categories),
            }
            if not prefilter or _keep_by_keyword(item, keywords):
                out.append(item)
    except Exception as e:
        print(f"[arxiv] 失败: {e}", file=sys.stderr)
    return out

