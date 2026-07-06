#!/usr/bin/env python3
"""一次性把 candidates.json 里 status=extended 的 tags_suggested 回填到对应 note 的 YAML tag。

用法：
    python backfill_note_tags.py --dry-run     # 只列出会改哪些文件
    python backfill_note_tags.py               # 实际写入

策略：
    - 只处理 status=extended 且有 note_path 的候选
    - tags_suggested 为空的跳过（无粗筛 tag 时不动 note）
    - 使用 common.ensure_note_tags（幂等，无变化不写）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PIPE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPE))

from common import VAULT, ensure_note_tags, load_candidates, parse_frontmatter  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="仅打印不写入")
    args = ap.parse_args()

    data = load_candidates()
    to_change: list[tuple[str, str, list[str], list[str]]] = []  # (id, note_path, before, after)
    skipped_no_tags = 0
    skipped_no_note = 0
    for it in data.get("items", []):
        if it.get("status") != "extended":
            continue
        note_rel = it.get("note_path")
        if not note_rel:
            skipped_no_note += 1
            continue
        tags = list(it.get("tags_suggested") or [])
        if not tags:
            skipped_no_tags += 1
            continue
        p = VAULT / note_rel
        if not p.exists():
            skipped_no_note += 1
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        fm, _ = parse_frontmatter(text)
        if fm is None:
            continue  # 没 fm 的 note ensure_note_tags 会跳过，这里也一并跳
        before = fm.get("tags") or []
        if isinstance(before, str):
            before = [before]
        before = [str(t) for t in before]
        if before == tags:
            continue
        to_change.append((it["id"], note_rel, before, tags))

    print(f"[stats] 候选 {len(data.get('items', []))} 条，需要改写 {len(to_change)} 篇 note。")
    print(f"        skipped: no tags_suggested={skipped_no_tags}, no note_path/file={skipped_no_note}")
    print()

    if not to_change:
        print("没有需要改写的 note。")
        return 0

    for cid, path, before, after in to_change[:10]:
        added = sorted(set(after) - set(before))
        removed = sorted(set(before) - set(after))
        print(f"  [{cid}] {path}")
        print(f"    - before: {before}")
        print(f"    - after : {after}")
        if added:
            print(f"    + 新增: {added}")
        if removed:
            print(f"    - 移除: {removed}")
    if len(to_change) > 10:
        print(f"  ... 还有 {len(to_change) - 10} 篇（用 --dry-run 保持只列前 10 篇；直接跑会全部写入）")

    if args.dry_run:
        print("\n[dry-run] 未写入。去掉 --dry-run 再跑一次真正回写。")
        return 0

    print("\n开始写入...")
    written = 0
    for cid, note_rel, _before, tags in to_change:
        if ensure_note_tags(VAULT / note_rel, tags):
            written += 1
    print(f"完成：已写 {written} 篇。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
