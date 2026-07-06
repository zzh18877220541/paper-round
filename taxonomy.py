#!/usr/bin/env python3
"""Taxonomy loading and legacy tag normalization."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from common import PIPE, yaml

TAXONOMY_FILE = PIPE / "taxonomy.yaml"
LEGACY_PREFIXES = ("area/", "method/", "type/", "topic/")
LEGACY_TO_DIMENSION = {
    "area": "domain",
    "method": "approach",
    "type": "artifact",
    "topic": "property",
}


@dataclass(frozen=True)
class NormalizedTags:
    tags: list[str]
    candidates: list[dict[str, Any]]


def load_taxonomy(path: Path = TAXONOMY_FILE) -> dict[str, Any]:
    if yaml is None:
        raise RuntimeError("pyyaml is required to read taxonomy.yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def active_tags(taxonomy: dict[str, Any]) -> set[str]:
    tags: set[str] = set()
    for dimension, spec in (taxonomy.get("dimensions") or {}).items():
        for key, data in (spec.get("values") or {}).items():
            if (data or {}).get("status", "active") == "active":
                tags.add(f"{dimension}/{key}")
    return tags


def active_prefixes(taxonomy: dict[str, Any]) -> tuple[str, ...]:
    return tuple(f"{dimension}/" for dimension in (taxonomy.get("dimensions") or {}))


def legacy_map(taxonomy: dict[str, Any]) -> dict[str, list[str]]:
    return {k: list(v or []) for k, v in (taxonomy.get("legacy_map") or {}).items()}


def dedupe(seq: list[str]) -> list[str]:
    seen = set()
    out = []
    for item in seq:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def derive_area(tags: list[str], fallback: str = "", taxonomy: dict[str, Any] | None = None) -> str:
    """5 维 tag -> 落库桶（area 命名空间）。

    area 是【落库文件夹 + 前端分组】的稳定桶名，不是 tag 体系的一部分。
    规则数据化在 taxonomy.yaml 的 `area_routing` 段，按序匹配，第一条命中即返回。
    新增/调整桶请改 yaml，不要在这里写 if-else。
    """
    if fallback:
        return fallback

    taxonomy = taxonomy or load_taxonomy()
    tagset = set(tags or [])
    for rule in (taxonomy.get("area_routing") or []):
        area = rule.get("area")
        if not area:
            continue
        require = set(rule.get("require") or [])
        any_of = set(rule.get("any") or [])
        if require and not require.issubset(tagset):
            continue
        if any_of and not (any_of & tagset):
            continue
        if not require and not any_of:
            continue  # 空规则不命中，避免误兜底
        return area
    return ""


def normalize_tag(tag: str, taxonomy: dict[str, Any] | None = None) -> NormalizedTags:
    taxonomy = taxonomy or load_taxonomy()
    tag = (tag or "").strip()
    if not tag:
        return NormalizedTags([], [])

    allowed = active_tags(taxonomy)
    if tag in allowed:
        return NormalizedTags([tag], [])

    mapped = legacy_map(taxonomy).get(tag)
    if mapped:
        valid = [t for t in mapped if t in allowed]
        invalid = [t for t in mapped if t not in allowed]
        candidates = [
            {
                "source_tag": tag,
                "candidate_tag": t,
                "reason": "mapped target is not in active taxonomy",
            }
            for t in invalid
        ]
        return NormalizedTags(dedupe(valid), candidates)

    if tag.startswith(active_prefixes(taxonomy)):
        dim, name = tag.split("/", 1)
        return NormalizedTags([], [{
            "dimension": dim,
            "name": name,
            "source_tag": tag,
            "reason": "new taxonomy tag is not active",
        }])

    if tag.startswith(LEGACY_PREFIXES):
        old_dim, name = tag.split("/", 1)
        suggested = LEGACY_TO_DIMENSION.get(old_dim, "")
        return NormalizedTags([], [{
            "dimension": suggested,
            "name": name,
            "source_tag": tag,
            "reason": "legacy tag has no migration mapping",
        }])

    return NormalizedTags([], [{
        "dimension": "",
        "name": tag,
        "source_tag": tag,
        "reason": "unknown tag prefix",
    }])


def normalize_tags(tags: list[str], taxonomy: dict[str, Any] | None = None) -> NormalizedTags:
    taxonomy = taxonomy or load_taxonomy()
    out: list[str] = []
    candidates: list[dict[str, Any]] = []
    for tag in tags or []:
        normalized = normalize_tag(tag, taxonomy)
        out.extend(normalized.tags)
        candidates.extend(normalized.candidates)
    return NormalizedTags(dedupe(out), candidates)


def main() -> None:
    import argparse
    import json

    parser = argparse.ArgumentParser()
    parser.add_argument("tags", nargs="*")
    args = parser.parse_args()

    result = normalize_tags(args.tags)
    print(json.dumps({"tags": result.tags, "candidates": result.candidates}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
