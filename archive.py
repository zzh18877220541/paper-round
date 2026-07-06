#!/usr/bin/env python3
"""把已精读/已忽略的项从 candidates.json 移除（归档到 papers.db），保持工作文件紧凑。

策略：
- extended / skipped：移出 candidates.json（DB 已归档，去重靠 seen.json）
- extending / appending / deepening：保留（in-flight 任务回写时在 candidates.json 找不到条目会卡死）
- digested：保留（Triage 还要看；但如果 digested_date 超过 N 天且非 strong，也可清理）
- new / screened：保留（活跃工作集）

用法：
  python3 archive.py              # 清理 extended/skipped
  python3 archive.py --dry-run    # 只看不动
  python3 archive.py --days 30    # 额外清理 30 天前的 digested
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from common import (
    CANDIDATES,
    atomic_write_json,
    load_candidates,
    update_candidates,
)
from store import upsert_many

# 移出 candidates.json 的 status（DB 归档）。
# 注意：extending/appending/deepening 等 in-flight 状态不归档——
# _finalize_extend 回写时在 candidates.json 找不到条目会卡死，DB 里永远停在 in-flight。
ARCHIVE_STATUSES = {"extended", "skipped"}


def archive(dry_run: bool = False, days: int = 0) -> None:
    data = load_candidates()
    items = data.get("items", [])
    today = dt.date.today()

    keep, archive_items = [], []
    for it in items:
        st = it.get("status", "")
        if st in ARCHIVE_STATUSES:
            archive_items.append(it)
            continue
        # 可选：清理老 digested
        if days > 0 and st == "digested":
            d = it.get("digested_date") or it.get("date_added") or ""
            try:
                age = (today - dt.date.fromisoformat(d[:10])).days
            except ValueError:
                age = 999
            if age > days and it.get("tier") != "strong":
                archive_items.append(it)
                continue
        keep.append(it)

    print(f"candidates.json: {len(items)} → {len(keep)}（移出 {len(archive_items)} 条归档）")

    if dry_run:
        from collections import Counter
        print(f"  归档分布: {dict(Counter(it.get('status') for it in archive_items))}")
        return

    # 先确保归档项在 DB
    if archive_items:
        n = upsert_many(archive_items)
        print(f"  upsert {n} 条 → papers.db")

    # 再从 candidates.json 移除
    def mutate(d: dict) -> int:
        d["items"] = keep
        return len(keep)

    update_candidates(mutate)
    print(f"  candidates.json 已瘦身 → {CANDIDATES}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--days", type=int, default=0, help="额外清理 N 天前的 digested")
    args = parser.parse_args()
    archive(dry_run=args.dry_run, days=args.days)
