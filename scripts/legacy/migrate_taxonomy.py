#!/usr/bin/env python3
"""Migrate legacy area/method/type/topic tags to the v2 taxonomy."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from common import (
    CANDIDATES,
    OUT,
    PAPERS,
    VAULT,
    atomic_write_json,
    atomic_write_text,
    load_candidates,
    write_candidates,
    yaml,
)
from taxonomy import derive_area, load_taxonomy, normalize_tags


FM_RE = re.compile(r"^---\n(.*?)\n---\n?", re.S)
LEGACY_PREFIXES = ("area/", "method/", "type/", "topic/", "object/")
ACTIVE_PREFIXES = ("domain/", "task/", "approach/", "property/", "artifact/")
TAG_CANDIDATES = OUT / "tag_candidates.json"


@dataclass
class TagRecord:
    source: str
    kind: str
    tags: list[str]
    title: str = ""


def parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str]:
    m = FM_RE.match(text)
    if not m or yaml is None:
        return None, text
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except Exception:
        return None, text
    return data, text[m.end():]


def dump_frontmatter(data: dict[str, Any], body: str) -> str:
    if yaml is None:
        raise RuntimeError("pyyaml is required to write frontmatter")
    frontmatter = yaml.safe_dump(data, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{frontmatter}\n---\n{body}"


def normalize_tag_list(tags: Any) -> list[str]:
    if isinstance(tags, str):
        return [tags]
    return [str(t) for t in tags or [] if t]


def parse_frontmatter_tags(text: str) -> list[str]:
    data, _ = parse_frontmatter(text)
    if not data:
        return []
    return normalize_tag_list(data.get("tags") or [])


def iter_paper_records() -> list[TagRecord]:
    records = []
    if not PAPERS.exists():
        return records
    for path in sorted(PAPERS.rglob("*.md")):
        tags = parse_frontmatter_tags(path.read_text(encoding="utf-8", errors="ignore"))
        if tags:
            records.append(TagRecord(str(path.relative_to(PAPERS.parent)), "paper", tags))
    return records


def iter_candidate_records() -> list[TagRecord]:
    if not CANDIDATES.exists():
        return []
    data = load_candidates()
    records = []
    for item in data.get("items", []):
        tags = item.get("tags_suggested") or []
        if tags:
            records.append(TagRecord(item.get("id", ""), "candidate", list(tags), item.get("title", "")))
    return records


def backup_file(path: Path, backup_dir: Path) -> None:
    if not path.exists():
        return
    rel = path.relative_to(VAULT) if path.is_relative_to(VAULT) else Path(path.name)
    dest = backup_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(dest, path.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")


def backup_dir() -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return OUT / "backups" / f"taxonomy-migration-{stamp}"


def has_legacy(tags: list[str]) -> bool:
    return any(str(tag).startswith(LEGACY_PREFIXES) for tag in tags or [])


def collect_candidate(grouped: dict[tuple[str, str, str], dict[str, Any]], candidate: dict[str, Any], record: TagRecord) -> None:
    source_tag = str(candidate.get("source_tag") or candidate.get("candidate_tag") or "")
    dimension = str(candidate.get("dimension") or "")
    name = str(candidate.get("name") or "")
    if not dimension and "/" in source_tag:
        dimension, name_from_source = source_tag.split("/", 1)
        name = name or name_from_source

    key = (dimension, name, source_tag)
    entry = grouped.setdefault(
        key,
        {
            "dimension": dimension,
            "name": name,
            "source_tag": source_tag,
            "reason": candidate.get("reason", ""),
            "count": 0,
            "examples": [],
        },
    )
    entry["count"] += 1
    if len(entry["examples"]) < 12:
        entry["examples"].append({
            "id": record.source,
            "title": record.title,
        })


def write_tag_candidates(candidates: list[dict[str, Any]]) -> None:
    atomic_write_json(TAG_CANDIDATES, {
        "date": dt.date.today().isoformat(),
        "items": candidates,
    })


def migrate_papers(taxonomy: dict[str, Any], backup: Path | None) -> tuple[dict[str, int], list[TagRecord], list[dict[str, Any]]]:
    stats = Counter()
    records: list[TagRecord] = []
    candidate_groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    if not PAPERS.exists():
        return dict(stats), records, []

    for path in sorted(PAPERS.rglob("*.md")):
        stats["scanned"] += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        data, body = parse_frontmatter(text)
        if data is None:
            stats["without_frontmatter"] += 1
            continue
        tags = normalize_tag_list(data.get("tags") or [])
        if not tags:
            stats["without_tags"] += 1
            continue

        record = TagRecord(str(path.relative_to(PAPERS.parent)), "paper", tags, path.stem)
        records.append(record)
        normalized = normalize_tags(tags, taxonomy)
        for candidate in normalized.candidates:
            collect_candidate(candidate_groups, candidate, record)

        if normalized.tags == tags and not has_legacy(tags):
            stats["unchanged"] += 1
            continue

        stats["changed"] += 1
        if backup is not None:
            backup_file(path, backup)
            data["tags"] = normalized.tags
            atomic_write_text(path, dump_frontmatter(data, body), encoding="utf-8")

    return dict(stats), records, list(candidate_groups.values())


def migrate_candidates(taxonomy: dict[str, Any], backup: Path | None) -> tuple[dict[str, int], list[TagRecord], list[dict[str, Any]]]:
    stats = Counter()
    records: list[TagRecord] = []
    candidate_groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    data = load_candidates()
    items = data.get("items", [])
    stats["scanned"] = len(items)
    changed = False

    for item in items:
        tags = normalize_tag_list(item.get("tags_suggested") or [])
        if not tags:
            stats["without_tags"] += 1
            continue

        record = TagRecord(item.get("id", ""), "candidate", tags, item.get("title", ""))
        records.append(record)
        normalized = normalize_tags(tags, taxonomy)
        for candidate in normalized.candidates:
            collect_candidate(candidate_groups, candidate, record)

        if normalized.tags == tags and not has_legacy(tags):
            stats["unchanged"] += 1
            continue

        stats["changed"] += 1
        changed = True
        if backup is not None:
            item["tags_suggested"] = normalized.tags
            if normalized.candidates:
                item["tag_candidates"] = normalized.candidates
            else:
                item.pop("tag_candidates", None)
            item["area"] = derive_area(normalized.tags)

    if backup is not None and changed:
        backup_file(CANDIDATES, backup)
        write_candidates(data)

    return dict(stats), records, list(candidate_groups.values())


def merge_candidate_groups(groups: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for group in groups:
        for item in group:
            key = (item.get("dimension", ""), item.get("name", ""), item.get("source_tag", ""))
            entry = merged.setdefault(
                key,
                {
                    "dimension": key[0],
                    "name": key[1],
                    "source_tag": key[2],
                    "reason": item.get("reason", ""),
                    "count": 0,
                    "examples": [],
                },
            )
            entry["count"] += int(item.get("count") or 0)
            for example in item.get("examples") or []:
                if len(entry["examples"]) >= 12:
                    break
                if example not in entry["examples"]:
                    entry["examples"].append(example)
    return sorted(merged.values(), key=lambda item: (-item.get("count", 0), item.get("source_tag", "")))


def build_report(records: list[TagRecord], *, applied: bool = False, apply_summary: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    taxonomy = load_taxonomy()
    tag_counts = Counter()
    mapped_counts = Counter()
    candidate_counts = Counter()
    examples = defaultdict(list)
    dim_counts = Counter()
    total_records = 0

    for record in records:
        total_records += 1
        normalized = normalize_tags(record.tags, taxonomy)
        for tag in record.tags:
            tag_counts[tag] += 1
        for tag in normalized.tags:
            mapped_counts[tag] += 1
            dim_counts[tag.split("/", 1)[0]] += 1
        for candidate in normalized.candidates:
            key = candidate.get("source_tag") or candidate.get("name") or ""
            candidate_counts[key] += 1
            if len(examples[key]) < 5:
                examples[key].append(record.source)

    lines = [
        "# Taxonomy Migration",
        "",
        f"- applied: {str(applied).lower()}",
        f"- records scanned: {total_records}",
        f"- distinct source tags: {len(tag_counts)}",
        f"- mapped target tags: {sum(mapped_counts.values())}",
        f"- unmapped/candidate tags: {sum(candidate_counts.values())}",
        "",
        "## Target Dimension Counts",
        "",
    ]
    if apply_summary:
        lines += ["## Apply Summary", ""]
        for section, values in apply_summary.items():
            if isinstance(values, dict):
                compact = ", ".join(f"{k}={v}" for k, v in values.items())
                lines.append(f"- `{section}`: {compact}")
            else:
                lines.append(f"- `{section}`: {values}")
        lines.append("")

    for dim, count in dim_counts.most_common():
        lines.append(f"- `{dim}`: {count}")

    lines += ["", "## Top Mapped Tags", ""]
    for tag, count in mapped_counts.most_common(80):
        lines.append(f"- `{tag}`: {count}")

    lines += ["", "## Unmapped / Needs Review", ""]
    for tag, count in candidate_counts.most_common(120):
        sample = ", ".join(examples[tag])
        lines.append(f"- `{tag}`: {count}  \n  examples: {sample}")

    summary = {
        "records_scanned": total_records,
        "source_tags": dict(tag_counts),
        "mapped_tags": dict(mapped_counts),
        "candidate_tags": dict(candidate_counts),
        "target_dimensions": dict(dim_counts),
        "applied": applied,
    }
    if apply_summary:
        summary["apply_summary"] = apply_summary
    return "\n".join(lines) + "\n", summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["all", "papers", "candidates"], default="all")
    parser.add_argument("--apply", action="store_true", help="rewrite historical paper notes and candidates.json")
    parser.add_argument("--report", default=str(OUT / "taxonomy_migration_report.md"))
    parser.add_argument("--json-report", default=str(OUT / "taxonomy_migration_report.json"))
    args = parser.parse_args()

    records: list[TagRecord] = []
    apply_summary: dict[str, Any] = {}
    taxonomy = load_taxonomy()

    if args.apply:
        backup = backup_dir()
        candidate_groups: list[list[dict[str, Any]]] = []
        if args.source in ("all", "papers"):
            paper_stats, paper_records, paper_candidates = migrate_papers(taxonomy, backup)
            records.extend(paper_records)
            candidate_groups.append(paper_candidates)
            apply_summary["papers"] = paper_stats
        if args.source in ("all", "candidates"):
            candidate_stats, candidate_records, candidate_candidates = migrate_candidates(taxonomy, backup)
            records.extend(candidate_records)
            candidate_groups.append(candidate_candidates)
            apply_summary["candidates"] = candidate_stats
        review_candidates = merge_candidate_groups(candidate_groups)
        write_tag_candidates(review_candidates)
        apply_summary["backup_dir"] = str(backup)
        apply_summary["review_candidates"] = len(review_candidates)
    else:
        if args.source in ("all", "papers"):
            records.extend(iter_paper_records())
        if args.source in ("all", "candidates"):
            records.extend(iter_candidate_records())

    report, summary = build_report(records, applied=args.apply, apply_summary=apply_summary)
    atomic_write_text(Path(args.report), report, encoding="utf-8")
    atomic_write_text(Path(args.json_report), json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"migration report -> {args.report}")
    print(f"json summary   -> {args.json_report}")
    if args.apply:
        print(f"backup dir     -> {apply_summary.get('backup_dir')}")
        print(f"tag candidates -> {TAG_CANDIDATES}")
    print(f"records={summary['records_scanned']} mapped={sum(summary['mapped_tags'].values())} candidates={sum(summary['candidate_tags'].values())}")


if __name__ == "__main__":
    main()
