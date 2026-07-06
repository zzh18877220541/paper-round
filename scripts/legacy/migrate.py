#!/usr/bin/env python3
"""把 OPD/ 旧库迁到 Papers/ 新布局 + v2 taxonomy tag。

用法：
  python3 migrate.py                 # dry-run，只打印计划
  python3 migrate.py --apply-links   # 仅把全库全路径双链改成短链（安全，文件不动）
  python3 migrate.py --apply --limit 8   # 试迁前 8 篇（移动文件 + 改 tag）
  python3 migrate.py --apply         # 全量迁移 + 移动 thinking/ 与 MOC 到 MOC/
"""
import re
import sys
import argparse
from pathlib import Path

from common import PAPERS, VAULT
from taxonomy import normalize_tags

try:
    import yaml
except ImportError:
    print("需要 pyyaml：pip3 install pyyaml")
    sys.exit(1)

OPD = VAULT / "OPD"
MOC = VAULT / "MOC"

# 路径领域 -> (目标文件夹, v2 domain tag)；None 表示需人工补 domain
AREA_MAP = {
    "LLM": ("LLM", "domain/language"),
    "VLM": ("MLLM", "domain/multimodal"),
    "Vision": ("Image-Gen-Edit", "domain/image"),
    "Multimodal": ("_Misc", None),
    "Other": ("_Misc", None),
    "Adjacent": ("_Misc", None),
}

# 原子标签(去 OPD/ 前缀、小写) -> 新 tag
TAG_MAP = {
    "supervised": "topic/supervised-opd",
    "opsd": "topic/opsd",
    "hybrid": "topic/hybrid",
    "pg-opd": "topic/pg-opd",
    "pg": "topic/pg-opd",
    "analysis": "type/analysis",
    "framework": "type/method",
    "survey": "type/survey",
    "rl": "method/RL",
    "grpo": "method/GRPO",
    "diffusion": "method/diffusion",
    "flow": "method/flow",
    "self-distillation": "method/distillation",
}
for _t in [
    "reasoning", "signal-quality", "stability", "efficiency", "alignment",
    "crossmodal", "agent", "multitask", "video", "robotics", "retrieval",
    "privacy", "optimization", "safety", "geometry", "multi-teacher", "multi-turn",
    "black-box", "adversarial", "cross-tokenizer", "cross-architecture", "consensus",
    "k-step", "logit-free", "internalization", "representation", "reliability",
    "privileged", "privileged-context", "self-play", "self-improvement",
    "self-correction", "on-policy", "unified", "architecture",
    "preference-optimization", "gui", "protein", "instruction-tuning",
    "continual-learning", "test-time-adaptation", "reward-model",
    "process-supervision", "policy-distillation", "semantic-guidance",
    "adversarial-distillation",
]:
    TAG_MAP[_t] = f"topic/{_t}"

DROP_DOMAIN = {"llm", "vlm", "vision", "multimodal", "other", "adjacent", "thinking"}

FILE_RE = re.compile(r"^(.*)-(\d{4}\.\d{4,5})$")
LINK_RE = re.compile(r"\[\[OPD/[^\]|]*/([^/\]|]+)")  # 全路径双链 -> 捕获文件名


def domain_of(path: Path):
    rel = path.relative_to(OPD).parts
    return rel[0] if rel else None


def is_noise(sub: str) -> bool:
    return bool(re.search(r"\d{3,}", sub)) or sub.endswith("-opd") or sub in {
        "topd", "exopd", "reopold", "vision-opd"}


def map_tags(raw_tags, area, is_opd=True):
    """返回 (new_tags, unrecognized)。"""
    new, unrec = [], []
    if area:
        new.append(area)
    new.append("approach/OPD" if is_opd else "domain/misc")
    for t in raw_tags:
        if not isinstance(t, str):
            continue
        if t.strip() == "OPD":
            continue
        sub = t.split("OPD/", 1)[-1].strip().lower() if "OPD/" in t else t.strip().lower()
        if sub in DROP_DOMAIN:
            continue
        if sub in TAG_MAP:
            new.append(TAG_MAP[sub])
        elif is_noise(sub):
            continue  # 论文代号误当 tag，丢弃
        else:
            unrec.append(t.strip())
    normalized = normalize_tags(new)
    unrec.extend(c.get("source_tag", "") for c in normalized.candidates if c.get("source_tag"))

    # 去重保序
    seen, out = set(), []
    for t in normalized.tags:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out, unrec


def fmt_val(v):
    if isinstance(v, str):
        return f'"{v}"' if re.match(r"^[\d.]+$", v) else v
    return str(v)


def build_fm(new_tags, extra, needs_review, unrecognized):
    lines = ["---", "tags: [" + ", ".join(new_tags) + "]"]
    for k, v in extra.items():
        if k == "tags":
            continue
        lines.append(f"{k}: {fmt_val(v)}")
    if needs_review:
        lines.append("needs-review: true")
    if unrecognized:
        lines.append("unrecognized-tags: [" + ", ".join(unrecognized) + "]")
    lines.append("---\n")
    return "\n".join(lines)


def parse_note(text):
    m = re.match(r"^---\n(.*?)\n---\n?", text, re.S)
    if not m:
        return {}, text
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except Exception:
        data = {}
    return data, text[m.end():]


def collect_notes():
    out = []
    for p in sorted(OPD.rglob("*.md")):
        d = domain_of(p)
        if d in ("thinking",) or p.name == "OPD MOC.md":
            continue
        out.append(p)
    return out


def plan_note(p: Path):
    d = domain_of(p)
    folder, area = AREA_MAP.get(d, ("_Misc", None))
    data, body = parse_note(p.read_text(encoding="utf-8"))
    raw_tags = data.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    new_tags, unrec = map_tags(raw_tags, area, is_opd=(d != "Adjacent"))
    needs_review = area is None
    dest = PAPERS / folder / p.name
    extra = {k: v for k, v in data.items() if k != "tags"}
    return dest, new_tags, unrec, needs_review, extra, body


def apply_links():
    n_files, n_links = 0, 0
    for p in VAULT.rglob("*.md"):
        if any(part.startswith(".") for part in p.parts):
            continue
        txt = p.read_text(encoding="utf-8")
        new = LINK_RE.sub(r"[[\1", txt)
        if new != txt:
            n_files += 1
            n_links += len(LINK_RE.findall(txt))
            p.write_text(new, encoding="utf-8")
    return n_files, n_links


def count_links():
    n = 0
    for p in VAULT.rglob("*.md"):
        if any(part.startswith(".") for part in p.parts):
            continue
        n += len(LINK_RE.findall(p.read_text(encoding="utf-8")))
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--apply-links", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    if args.apply_links:
        f, l = apply_links()
        print(f"双链改短链：{l} 处，涉及 {f} 个文件。")
        return

    notes = collect_notes()
    if args.limit:
        notes = notes[: args.limit]

    by_folder, n_review = {}, 0
    print(f"{'='*70}\n{'DRY-RUN（不动文件）' if not args.apply else '执行迁移'} · 共 {len(notes)} 篇\n{'='*70}")
    for p in notes:
        dest, tags, unrec, review, extra, body = plan_note(p)
        by_folder[dest.parent.name] = by_folder.get(dest.parent.name, 0) + 1
        if review:
            n_review += 1
        flag = " ⚠️needs-review" if review else ""
        print(f"\n• {p.relative_to(OPD)}{flag}")
        print(f"    → Papers/{dest.parent.name}/{dest.name}")
        print(f"    tags: [{', '.join(tags)}]")
        if unrec:
            print(f"    unrecognized: {unrec}")
        if args.apply:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(build_fm(tags, extra, review, unrec) + body, encoding="utf-8")
            p.unlink()

    print(f"\n{'='*70}\n按目标文件夹：{by_folder}\nneeds-review：{n_review} 篇")
    print(f"全库待改全路径双链：{count_links()} 处" + ("（已随上面 apply 改？否，用 --apply-links 单独改）" if args.apply else ""))

    if args.apply and not args.limit:
        # finalize：移动 thinking/ 与 MOC
        (MOC / "thinking").mkdir(parents=True, exist_ok=True)
        for p in (OPD / "thinking").glob("*.md"):
            p.rename(MOC / "thinking" / p.name)
        moc = OPD / "OPD MOC.md"
        if moc.exists():
            moc.rename(MOC / "OPD MOC.md")
        print("已移动 thinking/ 与 OPD MOC.md 到 MOC/")


if __name__ == "__main__":
    main()
