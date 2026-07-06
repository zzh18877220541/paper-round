#!/usr/bin/env python3
"""把 opencode 输出的紧凑决策合并回 candidates.json，并生成日报。

LLM 不直接改大 JSON——它只写两个小文件：
  out/decisions.json  = {id: "strong|edge|skip"}        (筛选阶段)
  out/tldr.json       = {id: {tldr,reason,tags_suggested,area}}  (TLDR 阶段)

用法：
  python3 apply.py tiers     # 读 decisions.json，写回 candidates 的 tier/status
  python3 apply.py digest    # 读 tldr.json，写回字段 + 生成 Inbox 日报
"""
import sys
import datetime as dt

from common import (
    AREA_LABEL,
    EDGE_CAP,
    INBOX,
    OUT,
    atomic_write_json,
    atomic_write_text,
    load_json,
    update_candidates,
)
from taxonomy import derive_area, normalize_tags


TAG_CANDIDATES = OUT / "tag_candidates.json"
VISIBLE_DIGEST_PREFIXES = ("approach/", "task/", "property/", "artifact/", "method/", "type/")


def load(p):
    return load_json(p, {})


def load_shards(stem):
    """合并 out/<stem>.json 与所有 out/<stem>_*.json 分片为一个 dict。"""
    merged = {}
    files = sorted(OUT.glob(f"{stem}.json")) + sorted(OUT.glob(f"{stem}_*.json"))
    for f in files:
        try:
            merged.update(load(f))
        except Exception as e:
            print(f"  [warn] 跳过损坏分片 {f.name}: {e}")
    return merged


def build_tag_candidate_queue(items, fresh_ids, date):
    grouped = {}
    for it in items:
        if it.get("id") not in fresh_ids:
            continue
        for candidate in it.get("tag_candidates", []) or []:
            key = (
                candidate.get("dimension", ""),
                candidate.get("name", ""),
                candidate.get("source_tag", ""),
            )
            entry = grouped.setdefault(
                key,
                {
                    "dimension": key[0],
                    "name": key[1],
                    "source_tag": key[2],
                    "reason": candidate.get("reason", ""),
                    "count": 0,
                    "examples": [],
                },
            )
            entry["count"] += 1
            if len(entry["examples"]) < 8:
                entry["examples"].append({
                    "id": it.get("id", ""),
                    "title": it.get("title", ""),
                })

    atomic_write_json(TAG_CANDIDATES, {
        "date": date,
        "items": list(grouped.values()),
    })


def apply_tiers(sweep=False):
    """把筛选决策应用回库。

    分片增量：默认只处理「已决」的 new 条目（有 strong/edge/skip 决策的），
    未决的留在 new，交给下一轮 opencode 重试——这样单轮超时不会丢全部进度。
    sweep=True 为最后一轮兜底：把仍未决的 new 一律降级为 edge，保证不遗漏、能进入 TLDR。
    """
    dec = load_shards("decisions")

    def mutate(cand):
        n = {"strong": 0, "edge": 0, "skip": 0, "pending": 0}
        for it in cand["items"]:
            if it["status"] != "new":
                continue
            t = dec.get(it["id"])
            if t not in ("strong", "edge", "skip"):
                if not sweep:
                    n["pending"] += 1
                    continue  # 本轮未决，保留 new 等下一轮
                t = "edge"  # 兜底：未决降级为 edge，避免永久滞留
            it["tier"] = t
            it["status"] = "skipped" if t == "skip" else "screened"
            n[t] += 1
        return n

    n = update_candidates(mutate)
    tail = "（兜底降级 edge）" if sweep else ""
    print(f"应用 tier{tail}：strong={n['strong']} edge={n['edge']} skip={n['skip']} 待重试={n['pending']}")


def apply_digest():
    tldr = load_shards("tldr")

    def mutate(cand):
        date = cand.get("date") or dt.date.today().isoformat()
        cnt = 0
        for it in cand["items"]:
            if it["status"] != "screened":
                continue
            d = tldr.get(it["id"])
            if not d:
                continue
            normalized = normalize_tags(d.get("tags_suggested", []))
            it["tldr"] = d.get("tldr", "")
            it["reason"] = d.get("reason", "")
            it["tags_suggested"] = normalized.tags
            if normalized.candidates:
                it["tag_candidates"] = normalized.candidates
            else:
                it.pop("tag_candidates", None)
            it["area"] = derive_area(normalized.tags, d.get("area", ""))
            it["status"] = "digested"
            it["digested_date"] = date  # 标记「今日 digest」，日报据此选取（跨轮累计，不因多轮覆盖丢项）
            cnt += 1
        # 日报收录所有 digested_date==date 的项：分片增量多轮调用时累计，避免只剩最后一轮
        today_ids = {it["id"] for it in cand["items"] if it.get("digested_date") == date}
        return cnt, today_ids, date, list(cand["items"])

    cnt, fresh_ids, date, all_items = update_candidates(mutate)

    # 只收录【今日 digest 的】，避免历史 digested 项每天重复堆进日报
    items = [it for it in all_items if it["id"] in fresh_ids]
    build_tag_candidate_queue(items, fresh_ids, date)
    strong = [it for it in items if it["tier"] == "strong"]
    edge = [it for it in items if it["tier"] == "edge"][:EDGE_CAP]
    show = strong + edge

    groups = {}
    for it in show:
        g = AREA_LABEL.get(it.get("area", ""), it.get("area") or "其它")
        groups.setdefault(g, []).append(it)

    lines = [f"# 📥 {date} 论文速递（共 {len(show)} 篇 · strong {len(strong)} / edge {len(edge)}）", "",
             "## 📄 今日论文", ""]
    for g, lst in groups.items():
        lines.append(f"### {g} · {len(lst)}")
        for it in lst:
            tags = " ".join(f"`#{t}`" for t in it.get("tags_suggested", [])
                            if t.startswith(VISIBLE_DIGEST_PREFIXES))
            lines.append(f"- **[{it['title']}]({it['url']})** {tags}")
            lines.append(f"  - TLDR：{it.get('tldr','')}")
            if it.get("reason"):
                lines.append(f"  - 相关：{it['reason']}")
        lines.append("")

    INBOX.mkdir(parents=True, exist_ok=True)
    atomic_write_text(INBOX / f"{date}.md", "\n".join(lines), encoding="utf-8")
    print(f"写回 TLDR {cnt} 篇；日报 → Inbox/{date}.md（strong {len(strong)} + edge {len(edge)}）")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "tiers":
        apply_tiers(sweep="--sweep" in sys.argv[2:])
    elif cmd == "digest":
        apply_digest()
    else:
        print("用法: apply.py [tiers [--sweep]|digest]")
        sys.exit(1)
