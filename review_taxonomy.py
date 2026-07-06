#!/usr/bin/env python3
"""Maintain a manual review queue for new taxonomy candidates."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from common import OUT, atomic_write_json, atomic_write_text, load_json
from taxonomy import active_tags, load_taxonomy


LATEST_CANDIDATES = OUT / "tag_candidates.json"
QUEUE_FILE = OUT / "taxonomy_review_queue.json"
REPORT_FILE = OUT / "taxonomy_review.md"
JSON_REPORT_FILE = OUT / "taxonomy_review.json"
DIMENSION_ORDER = ["domain", "task", "approach", "property", "artifact"]


def slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "-", str(value or "").strip()).strip("-").lower()


def tokens(value: str) -> set[str]:
    return {part for part in slug(value).split("-") if part}


def today() -> str:
    return dt.date.today().isoformat()


def empty_queue() -> dict[str, Any]:
    return {"updated": "", "ingested_batches": [], "items": []}


def load_queue(path: Path = QUEUE_FILE) -> dict[str, Any]:
    data = load_json(path, empty_queue())
    data.setdefault("ingested_batches", [])
    data.setdefault("items", [])
    return data


def candidate_identity(candidate: dict[str, Any]) -> tuple[str, str, str, str]:
    dimension = str(candidate.get("dimension") or "").strip()
    name = str(candidate.get("name") or "").strip()
    source_tag = str(candidate.get("source_tag") or candidate.get("candidate_tag") or "").strip()

    if not dimension and source_tag and "/" in source_tag:
        dimension, raw_name = source_tag.split("/", 1)
        name = name or raw_name
    name_slug = slug(name)
    if dimension and name_slug:
        key = f"{dimension}/{name_slug}"
    else:
        key = source_tag or name_slug or "unknown"
    display_tag = f"{dimension}/{name_slug}" if dimension and name_slug else key
    return key, dimension, name_slug, display_tag


def merge_latest(queue: dict[str, Any], latest: dict[str, Any], batch_id: str, rejected: set[str] | None = None) -> bool:
    if not latest.get("items"):
        queue["updated"] = today()
        return False
    if batch_id in set(queue.get("ingested_batches", [])):
        queue["updated"] = today()
        return False

    rejected = rejected or set()
    date = latest.get("date") or today()
    by_key = {item.get("key"): item for item in queue.get("items", []) if item.get("key")}

    for candidate in latest.get("items", []):
        key, dimension, name, display_tag = candidate_identity(candidate)
        source_tag = candidate.get("source_tag") or candidate.get("candidate_tag") or display_tag
        if key in rejected or source_tag in rejected or display_tag in rejected:
            continue
        entry = by_key.setdefault(
            key,
            {
                "key": key,
                "candidate_tag": display_tag,
                "dimension": dimension,
                "name": name,
                "source_tags": [],
                "count": 0,
                "first_seen": date,
                "last_seen": date,
                "reasons": [],
                "examples": [],
            },
        )
        entry["last_seen"] = date
        entry["count"] += int(candidate.get("count") or max(1, len(candidate.get("examples") or [])))
        if source_tag and source_tag not in entry["source_tags"]:
            entry["source_tags"].append(source_tag)
        reason = candidate.get("reason", "")
        if reason and reason not in entry["reasons"]:
            entry["reasons"].append(reason)
        merge_examples(entry, candidate.get("examples") or [])

    queue["items"] = sorted(by_key.values(), key=lambda item: (-item.get("count", 0), item.get("key", "")))
    queue["updated"] = today()
    queue.setdefault("ingested_batches", []).append(batch_id)
    queue["ingested_batches"] = queue["ingested_batches"][-30:]
    return True


def merge_examples(entry: dict[str, Any], examples: list[dict[str, Any]]) -> None:
    seen = {(ex.get("id", ""), ex.get("title", "")) for ex in entry.get("examples", [])}
    for example in examples:
        key = (example.get("id", ""), example.get("title", ""))
        if key in seen:
            continue
        entry.setdefault("examples", []).append({"id": key[0], "title": key[1]})
        seen.add(key)
        if len(entry["examples"]) >= 12:
            break


def batch_id_for(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha1(path.read_bytes()).hexdigest()[:16]


def taxonomy_terms(taxonomy: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for dimension, spec in (taxonomy.get("dimensions") or {}).items():
        for key, data in (spec.get("values") or {}).items():
            if (data or {}).get("status", "active") != "active":
                continue
            terms = [key, data.get("label", "")]
            terms.extend(data.get("aliases") or [])
            rows.append({
                "tag": f"{dimension}/{key}",
                "dimension": dimension,
                "terms": [str(term) for term in terms if term],
            })
    return rows


def suggest_targets(item: dict[str, Any], taxonomy: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    query_terms = [item.get("name", ""), item.get("candidate_tag", "")]
    query_terms.extend(item.get("source_tags") or [])
    query_tokens = set()
    for term in query_terms:
        query_tokens |= tokens(term)
    if not query_tokens:
        return []

    scored = []
    for row in taxonomy_terms(taxonomy):
        if item.get("dimension") and row["dimension"] != item.get("dimension"):
            continue
        best = 0.0
        for term in row["terms"]:
            term_tokens = tokens(term)
            if not term_tokens:
                continue
            best = max(best, len(query_tokens & term_tokens) / max(len(query_tokens), len(term_tokens)))
        if best >= 0.5:
            scored.append({"tag": row["tag"], "score": round(best, 2)})
    return sorted(scored, key=lambda row: (-row["score"], row["tag"]))[:limit]


def decision_hint(item: dict[str, Any], suggestions: list[dict[str, Any]], active: set[str]) -> str:
    if item.get("candidate_tag") in active:
        return "already-active"
    if suggestions:
        return "alias-or-compose"
    if int(item.get("count") or 0) >= 3:
        return "create-or-reject"
    return "wait"


def build_review(queue: dict[str, Any], taxonomy: dict[str, Any], max_items: int = 80) -> tuple[str, dict[str, Any]]:
    active = active_tags(taxonomy)
    items = queue.get("items", [])
    reviewed = []
    for item in items[:max_items]:
        suggestions = suggest_targets(item, taxonomy)
        reviewed.append({
            **item,
            "suggested_targets": suggestions,
            "decision_hint": decision_hint(item, suggestions, active),
            "decision_template": {
                "key": item.get("key", ""),
                "decision": "alias|compose|create|reject",
                "target_tags": [s["tag"] for s in suggestions[:3]],
                "reason": "",
            },
        })

    lines = [
        "# Taxonomy Review",
        "",
        f"- updated: {queue.get('updated') or today()}",
        f"- queued candidates: {len(items)}",
        f"- shown candidates: {len(reviewed)}",
        f"- active dimensions: {', '.join((taxonomy.get('dimensions') or {}).keys())}",
        "",
        "## Review Rules",
        "",
        "- alias: covered by one existing tag.",
        "- compose: covered by a combination of existing tags.",
        "- create: stable reusable concept that deserves a new seed tag.",
        "- reject: paper-specific, random, too narrow, or not useful for filtering.",
        "",
        "## Candidates",
        "",
    ]
    if not reviewed:
        lines.append("No taxonomy candidates need review.")

    for item in reviewed:
        sources = ", ".join(f"`{tag}`" for tag in item.get("source_tags", [])) or "-"
        suggestions = item.get("suggested_targets") or []
        suggested_text = ", ".join(f"`{s['tag']}` ({s['score']})" for s in suggestions) or "-"
        lines.extend([
            f"### `{item.get('candidate_tag', item.get('key', ''))}` · {item.get('count', 0)}",
            "",
            f"- hint: `{item.get('decision_hint')}`",
            f"- dimension: `{item.get('dimension') or 'unknown'}`",
            f"- first/last seen: {item.get('first_seen', '-')} / {item.get('last_seen', '-')}",
            f"- source tags: {sources}",
            f"- suggested targets: {suggested_text}",
        ])
        if item.get("reasons"):
            lines.append(f"- reasons: {'; '.join(item['reasons'][:3])}")
        if item.get("examples"):
            example_text = "; ".join(
                f"{ex.get('id', '')} {ex.get('title', '')}".strip()
                for ex in item["examples"][:5]
            )
            lines.append(f"- examples: {example_text}")
        lines.extend([
            "- decision template:",
            "```json",
            json.dumps(item["decision_template"], ensure_ascii=False, indent=2),
            "```",
            "",
        ])

    summary = {
        "updated": queue.get("updated") or today(),
        "queue_size": len(items),
        "shown": len(reviewed),
        "items": reviewed,
    }
    return "\n".join(lines), summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--latest", default=str(LATEST_CANDIDATES))
    parser.add_argument("--queue", default=str(QUEUE_FILE))
    parser.add_argument("--report", default=str(REPORT_FILE))
    parser.add_argument("--json-report", default=str(JSON_REPORT_FILE))
    parser.add_argument("--max-items", type=int, default=80)
    args = parser.parse_args()

    latest_path = Path(args.latest)
    queue_path = Path(args.queue)
    queue = load_queue(queue_path)
    latest = load_json(latest_path, {"items": []})
    batch_id = batch_id_for(latest_path)
    taxonomy = load_taxonomy()
    rejected = set((taxonomy.get("rejected") or {}).keys())
    # 已被人工拒绝的候选，从现有队列里也清掉
    if rejected:
        queue["items"] = [
            it for it in queue.get("items", [])
            if it.get("key") not in rejected
            and it.get("candidate_tag") not in rejected
            and not (set(it.get("source_tags") or []) & rejected)
        ]
    if batch_id:
        merge_latest(queue, latest, batch_id, rejected)
    else:
        queue["updated"] = today()

    report, summary = build_review(queue, taxonomy, max_items=args.max_items)
    atomic_write_json(queue_path, queue)
    atomic_write_text(Path(args.report), report + "\n", encoding="utf-8")
    atomic_write_json(Path(args.json_report), summary)

    print(f"taxonomy review -> {args.report}")
    print(f"json summary    -> {args.json_report}")
    print(f"queue={summary['queue_size']} shown={summary['shown']}")


if __name__ == "__main__":
    main()
