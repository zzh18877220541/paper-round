#!/usr/bin/env python3
"""抓取候选论文的引用次数（OpenAlex cited_by_count），写回 candidates.json。

引用数是"可直接抓到"的库浏览维度（用于排序）。走 OpenAlex（无需 key），
按 arxiv id 查 DOI `10.48550/arXiv.<id>` 拿 cited_by_count。

策略（成本可控，引用数变化慢，轻微陈旧无所谓）：
  - 优先刷"从未抓过"的（citations is None）。
  - 再滚动刷"最久没更新"的一批存量。
  - 每次最多刷 --limit 条（默认 120），OpenAlex 支持 batch filter 一次 50 个 id。

用法：
    python3 citations.py --limit 120        # 刷一批
    python3 citations.py --all              # 刷全部（首次回填用，慢）
    python3 citations.py --stale-days 30    # 只把超过 N 天没更新的算作待刷
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

PIPE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPE))

from common import config_value, load_candidates, update_candidates  # noqa: E402

OPENALEX_WORKS = "https://api.openalex.org/works"
BATCH = 50  # OpenAlex filter 支持一次多个 doi（用 | 分隔）


def _mailto() -> str:
    # OpenAlex polite pool 需要真实邮箱；未配置时返回空（走默认池，配额低但能跑）
    return str(config_value("sources.openalex.mailto", "") or "")


def _pick_ids(items: list[dict], limit: int, stale_days: int, do_all: bool) -> list[str]:
    """挑要刷的 id：先没抓过的，再最旧的。"""
    never, dated = [], []
    cutoff = (dt.date.today() - dt.timedelta(days=stale_days)).isoformat()
    for it in items:
        aid = it.get("id") or ""
        if not aid or "." not in aid:  # 只处理 arxiv id 形式
            continue
        if it.get("citations") is None:
            never.append(aid)
        else:
            upd = it.get("citations_updated") or ""
            if do_all or upd[:10] < cutoff:
                dated.append((upd, aid))
    dated.sort()  # 最旧在前
    ordered = never + [aid for _, aid in dated]
    return ordered if (do_all or limit <= 0) else ordered[:limit]


def _fetch_batch(ids: list[str]) -> dict[str, int]:
    """一次查一批 id 的 cited_by_count。返回 {arxiv_id: count}。"""
    import requests

    out: dict[str, int] = {}
    dois = "|".join(f"10.48550/arXiv.{aid}" for aid in ids)
    try:
        resp = requests.get(
            OPENALEX_WORKS,
            params={
                "filter": f"doi:{dois}",
                "select": "doi,cited_by_count",
                "per_page": len(ids),
                "mailto": _mailto(),
            },
            timeout=30,
        )
        if resp.status_code != 200:
            print(f"[citations] batch HTTP {resp.status_code}", file=sys.stderr)
            return out
        for work in resp.json().get("results", []):
            doi = (work.get("doi") or "").lower()
            m = doi.split("arxiv.")
            if len(m) == 2:
                aid = m[1]
                out[aid] = int(work.get("cited_by_count") or 0)
    except Exception as exc:  # noqa: BLE001
        print(f"[citations] batch 失败: {exc}", file=sys.stderr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=120, help="单次最多刷多少条")
    ap.add_argument("--all", action="store_true", help="刷全部（首次回填，慢）")
    ap.add_argument("--stale-days", type=int, default=30, help="超过 N 天没更新才重刷")
    args = ap.parse_args()

    items = load_candidates().get("items", [])
    ids = _pick_ids(items, args.limit, args.stale_days, args.all)
    if not ids:
        print("[citations] 没有需要刷新的候选。")
        return 0

    print(f"[citations] 计划刷新 {len(ids)} 条（OpenAlex）...")
    found: dict[str, int] = {}
    for i in range(0, len(ids), BATCH):
        chunk = ids[i:i + BATCH]
        found.update(_fetch_batch(chunk))
        print(f"  批 {i // BATCH + 1}: {len(chunk)} 请求，累计命中 {len(found)}")

    now = dt.datetime.now().isoformat()

    def mutate(data: dict) -> int:
        n = 0
        for it in data.get("items", []):
            aid = it.get("id")
            if aid in found:
                it["citations"] = found[aid]
                it["citations_updated"] = now
                n += 1
        return n

    updated = update_candidates(mutate)
    miss = len(ids) - len(found)
    print(f"[citations] 写回 {updated} 条引用数；未在 OpenAlex 命中 {miss} 条（可能太新/无 DOI）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
