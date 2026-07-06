#!/usr/bin/env python3
"""把人工对 taxonomy 候选标签的决策写回 taxonomy.yaml / legacy_map / 拒绝表。

决策动作（对应 review_taxonomy.py 的 decision_template）：
  - alias / compose: 把 source_tags（旧/未知 tag）映射到 target_tags（已有 active tag），写进 legacy_map。
  - create:          在 dimensions[dimension].values 下新增一个 value（成为新的 active tag）。
  - reject:          记进 rejected 表，避免后续再进 review 队列。

写完后从 taxonomy_review_queue.json 移除对应 key，并刷新 review 报告。
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from common import OUT, PIPE, atomic_write_json, atomic_write_text, file_lock, load_json, yaml

TAXONOMY_FILE = PIPE / "taxonomy.yaml"
QUEUE_FILE = OUT / "taxonomy_review_queue.json"
VALID_DIMENSIONS = ("domain", "task", "approach", "property", "artifact")


def _slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "-", str(value or "").strip()).strip("-").lower()


def _load_taxonomy_doc() -> dict[str, Any]:
    if yaml is None:
        raise RuntimeError("pyyaml is required to edit taxonomy.yaml")
    return yaml.safe_load(TAXONOMY_FILE.read_text(encoding="utf-8")) or {}


def _dump_taxonomy_doc(doc: dict[str, Any]) -> None:
    # default_flow_style=None 让叶子序列内联成 [a, b]，尽量贴近原文件紧凑风格
    text = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, default_flow_style=None, width=4096)
    atomic_write_text(TAXONOMY_FILE, text, encoding="utf-8")


def _parse_tag(tag: str) -> tuple[str, str]:
    tag = str(tag or "").strip()
    if "/" in tag:
        dim, name = tag.split("/", 1)
        return dim, name
    return "", tag


def _apply_one(doc: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    action = str(decision.get("decision") or "").strip().lower()
    source_tags = [str(t).strip() for t in (decision.get("source_tags") or []) if str(t).strip()]
    if not source_tags and decision.get("candidate_tag"):
        source_tags = [str(decision["candidate_tag"]).strip()]
    target_tags = [str(t).strip() for t in (decision.get("target_tags") or []) if str(t).strip()]
    reason = str(decision.get("reason") or "").strip()

    result: dict[str, Any] = {"key": decision.get("key", ""), "action": action, "applied": False}

    if action in ("alias", "compose"):
        if not source_tags or not target_tags:
            result["error"] = "alias/compose 需要 source_tags 和 target_tags"
            return result
        legacy = doc.setdefault("legacy_map", {})
        for src in source_tags:
            legacy[src] = list(dict.fromkeys(target_tags))
        result["applied"] = True
        result["legacy_added"] = {src: target_tags for src in source_tags}

    elif action == "create":
        dim = str(decision.get("dimension") or "").strip()
        name = decision.get("name") or ""
        if not dim and target_tags:
            dim, name = _parse_tag(target_tags[0])
        if not name and decision.get("candidate_tag"):
            _, name = _parse_tag(decision["candidate_tag"])
        name = _slug(name)
        if dim not in VALID_DIMENSIONS or not name:
            result["error"] = f"create 需要合法 dimension({VALID_DIMENSIONS}) 和 name"
            return result
        dims = doc.setdefault("dimensions", {})
        spec = dims.setdefault(dim, {"values": {}})
        values = spec.setdefault("values", {})
        new_tag = f"{dim}/{name}"
        if name not in values:
            values[name] = {
                "label": decision.get("label") or name.replace("-", " ").title(),
                "aliases": list(dict.fromkeys(source_tags)),
            }
        # 让旧 source_tag 也能映射到新 tag
        if source_tags:
            legacy = doc.setdefault("legacy_map", {})
            for src in source_tags:
                if src != new_tag:
                    legacy[src] = [new_tag]
        result["applied"] = True
        result["created"] = new_tag

    elif action == "reject":
        rejected = doc.setdefault("rejected", {})
        for src in source_tags or [decision.get("key", "")]:
            if src:
                rejected[src] = {"reason": reason, "date": dt.date.today().isoformat()}
        result["applied"] = True
        result["rejected"] = source_tags

    else:
        result["error"] = f"未知 decision: {action!r}（应为 alias|compose|create|reject）"

    return result


def _remove_from_queue(keys: set[str]) -> None:
    def mutate(queue: Any) -> None:
        items = queue.get("items", []) if isinstance(queue, dict) else []
        queue["items"] = [it for it in items if it.get("key") not in keys]
        queue["updated"] = dt.date.today().isoformat()

    with file_lock(QUEUE_FILE):
        queue = load_json(QUEUE_FILE, {"updated": "", "ingested_batches": [], "items": []})
        mutate(queue)
        atomic_write_json(QUEUE_FILE, queue)


def apply_decisions(decisions: list[dict[str, Any]]) -> dict[str, Any]:
    """应用一批决策。返回每条结果 + 汇总。"""
    if not decisions:
        return {"applied": 0, "results": []}

    with file_lock(TAXONOMY_FILE):
        doc = _load_taxonomy_doc()
        results = [_apply_one(doc, d) for d in decisions]
        if any(r.get("applied") for r in results):
            _dump_taxonomy_doc(doc)

    applied_keys = {r["key"] for r in results if r.get("applied") and r.get("key")}
    if applied_keys:
        _remove_from_queue(applied_keys)

    return {
        "applied": sum(1 for r in results if r.get("applied")),
        "failed": sum(1 for r in results if not r.get("applied")),
        "results": results,
    }


def main() -> None:
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="apply taxonomy review decisions from a json file or stdin")
    parser.add_argument("path", nargs="?", help="json 文件，含 decisions 数组；缺省读 stdin")
    args = parser.parse_args()

    raw = Path(args.path).read_text(encoding="utf-8") if args.path else sys.stdin.read()
    payload = json.loads(raw)
    decisions = payload.get("decisions", payload) if isinstance(payload, dict) else payload
    print(json.dumps(apply_decisions(decisions), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
