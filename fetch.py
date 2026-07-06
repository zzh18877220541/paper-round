#!/usr/bin/env python3
"""抓取候选论文 -> out/candidates.json。

只做确定性工作：抓元数据、去重、召回、状态初始化。语义判断交给 opencode。
"""
from __future__ import annotations

import argparse
import datetime as dt
from collections import Counter

from common import (
    OUT,
    STATE,
    atomic_write_json,
    candidate_defaults,
    known_ids_from_papers_and_seen,
    update_candidates,
    update_json_file,
)
from sources import arxiv_source, conference_source, hf_source, openalex_source


def fetch_all(known: set[str]) -> list[dict]:
    raw = []
    raw.extend(arxiv_source.fetch())
    raw.extend(openalex_source.fetch())
    raw.extend(hf_source.fetch())
    raw.extend(conference_source.fetch(known))
    conference_source.tag_known_conference_hits(raw)
    return raw


def dedup_items(raw: list[dict], known: set[str]) -> list[dict]:
    dedup: dict[str, dict] = {}
    for item in raw:
        cid = item.get("id")
        if not cid or cid in known:
            continue
        if cid in dedup:
            prev = dedup[cid]
            vias = set(prev["found_via"].split(" | ")) | {item["found_via"]}
            prev["found_via"] = " | ".join(sorted(vias))
            if not prev.get("abstract") and item.get("abstract"):
                prev["abstract"] = item["abstract"]
            if item.get("conf") and not prev.get("conf"):
                prev["conf"] = item["conf"]
            if item.get("forum_url") and not prev.get("forum_url"):
                prev["forum_url"] = item["forum_url"]
        else:
            dedup[cid] = item
    return list(dedup.values())


def merge_candidates(items: list[dict], today: str) -> tuple[list[dict], int]:
    fresh: list[dict] = []

    def mutate(payload: dict) -> int:
        existing = payload.get("items", [])
        atomic_write_json(OUT / "candidates.json.bak", {"items": existing})
        existing_ids = {item.get("id") for item in existing}
        fresh.extend(item for item in items if item["id"] not in existing_ids)
        payload["date"] = today
        payload["items"] = existing + fresh
        return len(payload["items"])

    total = update_candidates(mutate)
    return fresh, total


def update_seen(items: list[dict]) -> None:
    def mutate(seen: list[str]) -> None:
        merged = set(seen)
        merged |= {item["id"] for item in items}
        seen[:] = sorted(merged)

    update_json_file(STATE / "seen.json", [], mutate)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-seen", action="store_true", help="不更新 seen.json（测试用）")
    parser.add_argument("--limit", type=int, default=0, help="只保留前 N 篇（测试用）")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)

    known = known_ids_from_papers_and_seen()
    items = dedup_items(fetch_all(known), known)
    if args.limit:
        items = items[: args.limit]

    today = dt.date.today().isoformat()
    for item in items:
        candidate_defaults(item, today)

    fresh, total = merge_candidates(items, today)
    by_source = Counter(item["source"] for item in fresh)
    print(
        f"新增 {len(fresh)} 篇 {dict(by_source)}；累计候选 {total} 篇"
        f"（已排除已知 {len(known)}）-> out/candidates.json"
    )

    if not args.no_seen:
        update_seen(items)


if __name__ == "__main__":
    main()
