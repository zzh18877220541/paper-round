#!/usr/bin/env python3
"""把 Papers/ 下的存量精读笔记统一并入 candidates.json（"一切皆 candidate"）。

背景：早期从旧 OPD/ 迁来的笔记只落在 Papers/，不在 candidates.json 里，
所以前端 / Dashboard 看不到它们。本脚本把它们"当作 pipeline 拉过来的"补进候选池，
让 candidates.json 成为唯一真相源，无需另开 library index。

同时给存量的每一条候选补上 stage（阅读深度）字段。

做两件事（幂等，可反复跑）：
  1. 给所有已有候选补 stage（由 derive_stage 数据化推导）+ citations 占位字段。
  2. 扫 Papers/**/*.md，凡 arxiv id 不在候选池里的，补一条：
       status=extended, stage=extend, note_path 指向该笔记,
       tags 从 frontmatter 读并 normalize, area=derive_area,
       tldr 优先抽笔记里已有的 `> ...` blockquote（省 token）。

用法：
    python3 backfill_library.py --dry-run   # 只统计会新增/改动多少
    python3 backfill_library.py             # 实际写回 candidates.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

PIPE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPE))

from common import (  # noqa: E402
    PAPERS,
    VAULT,
    candidate_defaults,
    derive_stage,
    norm_id,
    parse_frontmatter,
    update_candidates,
)
from taxonomy import derive_area, normalize_tags  # noqa: E402

TITLE_RE = re.compile(r"^#\s+(.+?)\s*$", re.M)
READ_LINE_RE = re.compile(r"-\s*\[[ xX]\]\s*已精读")


def extract_title(body: str, fallback: str) -> str:
    m = TITLE_RE.search(body)
    return m.group(1).strip() if m else fallback


def extract_tldr(body: str) -> str:
    """抽第一段 blockquote 作为 TLDR。

    paper-summary 笔记结构：`# 标题` → `- [ ] 已精读` → 元数据行(arXiv:/Authors:) →
    一段 `> ...` blockquote（即 TL;DR）。取「已精读」之后第一个连续 `> ` 块。
    """
    idx = 0
    m = READ_LINE_RE.search(body)
    if m:
        idx = m.end()
    lines = body[idx:].splitlines()
    quote: list[str] = []
    started = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(">"):
            started = True
            text = stripped.lstrip(">").strip()
            # 去掉可能的 "TL;DR" / "TLDR" 前缀
            text = re.sub(r"^TL;?DR[:：]?\s*", "", text, flags=re.I)
            if text:
                quote.append(text)
        elif started:
            break  # blockquote 结束
    if quote:
        return " ".join(quote).strip()
    # 兜底：非标准笔记用 `## 核心思想 / 概述 / TL;DR` 段，取其首段
    m = re.search(r"^#{2,3}\s*(?:核心思想|概述|TL;?DR|摘要)\s*$", body, re.M | re.I)
    if m:
        rest = body[m.end():].lstrip("\n")
        para = rest.split("\n\n", 1)[0].strip()
        para = re.sub(r"\s*\n\s*", " ", para)
        if para:
            return para
    return ""


def read_note(path: Path) -> dict | None:
    aid = norm_id(path.name)
    if not aid:
        return None
    text = path.read_text(encoding="utf-8", errors="ignore")
    fm, body = parse_frontmatter(text)
    fm = fm or {}
    raw_tags = fm.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    normalized = normalize_tags([str(t) for t in raw_tags])
    created = str(fm.get("created") or "")
    if not created:
        created = dt.date.fromtimestamp(path.stat().st_mtime).isoformat()
    return {
        "id": aid,
        "title": extract_title(body, path.stem),
        "url": f"https://arxiv.org/abs/{aid}",
        "tldr": extract_tldr(body),
        "tags_suggested": normalized.tags,
        "tag_candidates": normalized.candidates,
        "area": derive_area(normalized.tags),
        "note_path": str(path.relative_to(VAULT)),
        "date_added": created[:10],
    }


def build_candidate(note: dict, today: str) -> dict:
    item = {
        "id": note["id"],
        "title": note["title"],
        "url": note["url"],
        "authors": [],
        "abstract": "",
        "source": "backfill",
        "found_via": "backfill",
    }
    candidate_defaults(item, today)
    item["tier"] = "strong"          # 已被精读过，视为强相关
    item["status"] = "extended"
    item["stage"] = "extend"
    item["tldr"] = note["tldr"]
    item["tags_suggested"] = note["tags_suggested"]
    if note["tag_candidates"]:
        item["tag_candidates"] = note["tag_candidates"]
    item["area"] = note["area"]
    item["note_path"] = note["note_path"]
    item["date_added"] = note["date_added"]
    return item


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="仅统计不写入")
    args = ap.parse_args()

    today = dt.date.today().isoformat()

    notes: dict[str, dict] = {}
    no_tldr: list[str] = []
    for p in sorted(PAPERS.rglob("*.md")):
        note = read_note(p)
        if not note:
            continue
        notes[note["id"]] = note
        if not note["tldr"]:
            no_tldr.append(note["id"])

    stats = {"stage_set": 0, "added": 0, "relinked": 0, "total_notes": len(notes)}

    def mutate(data: dict) -> None:
        data.setdefault("items", [])
        if not data.get("date"):
            data["date"] = today
        existing = {it.get("id"): it for it in data["items"]}

        # 1) 给所有已有候选补 stage / citations 占位，并推导 stage
        for it in data["items"]:
            candidate_defaults(it, it.get("date_added") or today)
            new_stage = derive_stage(it)
            if new_stage != (it.get("stage") or ""):
                it["stage"] = new_stage
                stats["stage_set"] += 1
            # 已在候选里、但缺 note_path 的存量精读，回填 note_path
            note = notes.get(it.get("id"))
            if note and not it.get("note_path"):
                it["note_path"] = note["note_path"]
                if it.get("status") not in ("extended",):
                    it["status"] = "extended"
                it["stage"] = "extend"
                if not (it.get("tldr") or "").strip() and note["tldr"]:
                    it["tldr"] = note["tldr"]
                stats["relinked"] += 1

        # 2) 补入不在候选池里的存量笔记
        for aid, note in notes.items():
            if aid in existing:
                continue
            data["items"].append(build_candidate(note, today))
            stats["added"] += 1

    if args.dry_run:
        # dry-run：复制一份现有数据在内存里跑 mutate，不落盘
        from common import load_candidates

        snapshot = load_candidates()
        mutate(snapshot)
    else:
        update_candidates(mutate)

    print(f"[backfill] Papers/ 笔记 {stats['total_notes']} 篇")
    print(f"           新增候选 {stats['added']} 条 · 回链 note_path {stats['relinked']} 条 · 补/改 stage {stats['stage_set']} 条")
    if no_tldr:
        print(f"           抽不到 TLDR 的笔记 {len(no_tldr)} 篇（tldr 留空，可后续单独生成）：")
        print("             " + ", ".join(no_tldr[:15]) + (" ..." if len(no_tldr) > 15 else ""))
    if args.dry_run:
        print("\n[dry-run] 未写入。去掉 --dry-run 再跑一次真正写回。")
    else:
        print(f"\n完成，已写回 candidates.json。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
