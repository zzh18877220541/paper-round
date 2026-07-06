from __future__ import annotations

import sys

from common import STATE, atomic_write_json, load_json, source_config, source_enabled


def load_conf_meta() -> dict:
    """Return {conf_key: {paper_id: metadata}} from state/conf_meta_*.json."""
    meta = {}
    for meta_file in STATE.glob("conf_meta_*.json"):
        conf_key = meta_file.stem.replace("conf_meta_", "")
        meta[conf_key] = load_json(meta_file, {})
    return meta


def load_conf_queue() -> dict:
    return load_json(STATE / "conf_queue.json", {})


def save_conf_queue(queue: dict) -> None:
    atomic_write_json(STATE / "conf_queue.json", queue)


def arxiv_to_conf_index() -> dict:
    out = {}
    for conf_key, papers in load_conf_meta().items():
        for paper in papers.values():
            aid = paper.get("arxiv_id")
            if aid:
                out[aid] = {"conf": conf_key, "forum_url": paper.get("url", "")}
    return out


def tag_known_conference_hits(items: list[dict]) -> None:
    arxiv_to_conf = arxiv_to_conf_index()
    for item in items:
        aid = item.get("id", "")
        if aid in arxiv_to_conf and item.get("source") != "conference":
            item["conf"] = arxiv_to_conf[aid]["conf"]
            item["forum_url"] = arxiv_to_conf[aid]["forum_url"]


def fetch(known: set[str]) -> list[dict]:
    if not source_enabled("conference"):
        return []

    cfg = source_config("conference")
    per_day = int(cfg.get("per_day", 20))

    STATE.mkdir(parents=True, exist_ok=True)
    queue = load_conf_queue()
    all_meta = load_conf_meta()
    today_items = []

    for conf_key, paper_ids in list(queue.items()):
        if not paper_ids:
            print(f"[conf] {conf_key}: 队列已清空")
            continue

        meta = all_meta.get(conf_key, {})
        if not meta:
            print(f"[conf] {conf_key}: 无元数据，跳过（请先跑 fetch_conf.py）", file=sys.stderr)
            continue

        batch_ids = paper_ids[:per_day]
        pushed = 0
        for pid in batch_ids:
            paper = meta.get(pid)
            if not paper:
                continue
            uid = paper.get("arxiv_id") or pid
            if uid in known:
                continue
            item = {
                "id": uid,
                "title": paper["title"],
                "url": paper.get("url", ""),
                "authors": paper.get("authors", []),
                "abstract": paper.get("abstract", ""),
                "source": "conference",
                "conf": conf_key,
                "found_via": f"conf:{conf_key}",
            }
            if paper.get("arxiv_id"):
                item["arxiv_url"] = f"https://arxiv.org/abs/{paper['arxiv_id']}"
            forum_url = paper.get("url", "")
            if "openreview.net" in forum_url:
                item["forum_url"] = forum_url
            today_items.append(item)
            pushed += 1

        queue[conf_key] = paper_ids[per_day:]
        print(f"[conf] {conf_key}: 今日推送 {pushed} 篇，剩余 {len(queue[conf_key])} 篇")

    save_conf_queue(queue)
    return today_items
