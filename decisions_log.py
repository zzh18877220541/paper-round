#!/usr/bin/env python3
"""Taxonomy 决策历史日志：作为 AI 评审的 few-shot 知识库。

每条 = 人工在前端「应用」过的一条决策，append-only 写入 out/taxonomy_decisions_log.jsonl。
AI 评审时按 dimension 抽样最近若干条注入 prompt，让模型从过往真实判决里学风格。
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Iterable

from common import OUT, file_lock

LOG_FILE = OUT / "taxonomy_decisions_log.jsonl"
PER_DIM_RECENT = 8         # 每个 dimension 最多注入多少条
GLOBAL_CAP = 50            # 全局总条数硬上限（防 token 爆炸）
REASON_MAX = 140           # 单条 reason 截断


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def append_entries(entries: Iterable[dict[str, Any]]) -> int:
    """追加若干决策到日志。返回写入条数。

    每条至少要有 key + decision；其他字段（dimension/target_tags/source_tags/reason）尽量补全。
    """
    rows = []
    for e in entries:
        if not e or not e.get("key") or not e.get("decision"):
            continue
        rows.append({
            "ts": _now(),
            "key": str(e.get("key", "")),
            "decision": str(e.get("decision", "")),
            "dimension": str(e.get("dimension") or e.get("key", "").split("/", 1)[0]),
            "candidate_tag": str(e.get("candidate_tag") or e.get("key", "")),
            "source_tags": list(e.get("source_tags") or []),
            "target_tags": list(e.get("target_tags") or []),
            "reason": str(e.get("reason") or "")[:REASON_MAX],
            "concurred_with_ai": bool(e.get("concurred_with_ai", False)),
        })
    if not rows:
        return 0
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(LOG_FILE):
        with LOG_FILE.open("a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(rows)


def load_entries() -> list[dict[str, Any]]:
    """读全部日志条目（按写入顺序）。坏行跳过。"""
    if not LOG_FILE.exists():
        return []
    out = []
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _dedupe_latest_by_key(entries: list[dict]) -> list[dict]:
    """同一 key 只保留最新一条（按 ts 序）。"""
    best: dict[str, dict] = {}
    for e in entries:
        k = e.get("key", "")
        if not k:
            continue
        if k not in best or e.get("ts", "") >= best[k].get("ts", ""):
            best[k] = e
    return sorted(best.values(), key=lambda e: e.get("ts", ""))


def sample_for_prompt(per_dim: int = PER_DIM_RECENT, cap: int = GLOBAL_CAP) -> list[dict]:
    """挑选注入 prompt 的历史决策：去重 + 按 dimension 平衡 + 上限。"""
    entries = _dedupe_latest_by_key(load_entries())
    by_dim: dict[str, list[dict]] = {}
    for e in entries:
        by_dim.setdefault(e.get("dimension", ""), []).append(e)
    picked: list[dict] = []
    for dim, lst in by_dim.items():
        lst.sort(key=lambda e: e.get("ts", ""), reverse=True)
        picked.extend(lst[:per_dim])
    # 按时间倒序，最近的在前
    picked.sort(key=lambda e: e.get("ts", ""), reverse=True)
    return picked[:cap]


def render_for_prompt() -> str:
    """渲染为简洁的 few-shot 段，作为 {{PRIOR_DECISIONS}} 注入。"""
    rows = sample_for_prompt()
    if not rows:
        return "（暂无历史决策样本。）"
    # 按 dimension 分组排版，每条一行
    by_dim: dict[str, list[dict]] = {}
    for e in rows:
        by_dim.setdefault(e.get("dimension") or "?", []).append(e)
    lines: list[str] = []
    for dim in sorted(by_dim):
        lines.append(f"### dimension: {dim}")
        for e in by_dim[dim]:
            tag = e.get("candidate_tag") or e.get("key", "")
            dec = e.get("decision", "")
            tgts = e.get("target_tags") or []
            tgt_str = " → " + ", ".join(tgts) if tgts else ""
            reason = (e.get("reason") or "").strip()
            reason_str = f"  // {reason}" if reason else ""
            lines.append(f"- `{tag}` => **{dec}**{tgt_str}{reason_str}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="taxonomy decisions log 工具")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("show", help="打印 few-shot 段（即将注入 AI prompt 的内容）")
    sub.add_parser("dump", help="打印全部历史决策")
    sub.add_parser("stats", help="按 decision/dimension 统计")
    args = parser.parse_args()

    if args.cmd == "show":
        print(render_for_prompt())
    elif args.cmd == "dump":
        for e in load_entries():
            print(json.dumps(e, ensure_ascii=False))
    elif args.cmd == "stats":
        from collections import Counter
        entries = load_entries()
        print(f"total: {len(entries)}")
        print("decision:", dict(Counter(e.get("decision", "") for e in entries)))
        print("dimension:", dict(Counter(e.get("dimension", "") for e in entries)))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
