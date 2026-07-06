#!/usr/bin/env python3
"""Shared config, paths, ids, and JSON persistence for the paper pipeline."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

try:
    import fcntl
except ImportError:  # pragma: no cover - macOS/Linux path uses fcntl.
    fcntl = None

try:
    import yaml
except ImportError:  # pragma: no cover - requirements.txt includes pyyaml.
    yaml = None


PIPE_DIR = Path(__file__).resolve().parent
# 默认 vault = pipeline 上两级（兼容旧布局：vault/<子目录>/pipeline）；
# 独立部署时由 config.yaml 或 --vault 指定。
DEFAULT_VAULT = PIPE_DIR.parent.parent
CONFIG_FILE = Path(os.environ.get("PAPER_ROUND_CONFIG", PIPE_DIR / "config.yaml"))

ID_RE = re.compile(r"(\d{4}\.\d{4,5})")


DEFAULT_CONFIG: dict[str, Any] = {
    "paths": {
        "vault": "",
        "pipeline": "",
        "papers": "Papers",
        "inbox": "Inbox",
        "profile": "profile.md",  # 相对 vault；init.py 会在 vault 下生成
    },
    "model": {
        "screen_tldr": "",
        "extend": "",
        "taxonomy_review": "",
    },
    "daily": {
        "edge_cap": 12,
        "oc_timeout": 2400,
        "screen_passes": 3,
        "giveup_threshold": 3,
    },
    "sources": {
        "arxiv": {"enabled": True},
        "openalex": {"enabled": True},
        "hf": {"enabled": True},
        "conference": {"enabled": True},
    },
    "taxonomy": {
        "area_label": {
            "image-gen": "Image Generation & Edit",
            "image-edit": "Image Generation & Edit",
            "MLLM": "MLLM",
            "agent-memory": "Agent Memory",
            "agent": "Agent",
            "video": "Video",
            "3d": "3D",
            "robotics": "Robotics",
            "audio": "Audio",
            "science": "Science",
            "misc": "Other",
            "LLM": "LLM",
        }
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config() -> dict[str, Any]:
    if not CONFIG_FILE.exists():
        return copy.deepcopy(DEFAULT_CONFIG)
    if yaml is None:
        # pyyaml 缺失时降级用默认配置（系统 python3 跑 init.py 时可能没装）
        print("[warn] pyyaml 缺失，用默认配置（请用 .venv/bin/python 跑完整功能）",
              file=sys.stderr)
        return copy.deepcopy(DEFAULT_CONFIG)
    data = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    return _deep_merge(DEFAULT_CONFIG, data)


CONFIG = load_config()


def config_value(path: str, default: Any = "") -> Any:
    cur: Any = CONFIG
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _resolve(base: Path, value: str | Path | None, default: str | Path) -> Path:
    raw = Path(value or default)
    return raw if raw.is_absolute() else base / raw


VAULT = _resolve(DEFAULT_VAULT, config_value("paths.vault"), DEFAULT_VAULT)
PIPE = _resolve(VAULT, config_value("paths.pipeline"), PIPE_DIR)
PAPERS = _resolve(VAULT, config_value("paths.papers"), "Papers")
INBOX = _resolve(VAULT, config_value("paths.inbox"), "Inbox")
PROFILE = _resolve(VAULT, config_value("paths.profile"), "profile.md")
OUT = PIPE / "out"
STATE = PIPE / "state"
STATIC = PIPE / "backend" / "static"
CANDIDATES = OUT / "candidates.json"

SCREEN_TLDR_MODEL = str(config_value("model.screen_tldr"))
EXTEND_MODEL = str(config_value("model.extend"))
TAXONOMY_REVIEW_MODEL = str(config_value("model.taxonomy_review"))
EDGE_CAP = int(config_value("daily.edge_cap", 12))
OC_TIMEOUT = int(config_value("daily.oc_timeout", 2400))
SCREEN_PASSES = int(config_value("daily.screen_passes", 3))
GIVEUP_THRESHOLD = int(config_value("daily.giveup_threshold", 3))
AREA_LABEL = dict(config_value("taxonomy.area_label", {}))


def source_config(name: str) -> dict[str, Any]:
    return dict(config_value(f"sources.{name}", {}))


def source_enabled(name: str) -> bool:
    return bool(source_config(name).get("enabled", True))


def norm_id(raw: str) -> str:
    m = ID_RE.search(raw or "")
    return m.group(1) if m else ""


def stable_id(prefix: str, value: str, length: int = 10) -> str:
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:length]
    return f"{prefix}:{digest}"


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return copy.deepcopy(default)
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------- YAML frontmatter helpers ----------
FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?", re.S)


def parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str]:
    """解析 markdown 头部 YAML frontmatter，返回 (data, body)。无 fm 返回 (None, text)。"""
    m = FRONTMATTER_RE.match(text)
    if not m or yaml is None:
        return None, text
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except Exception:
        return None, text
    return data, text[m.end():]


def dump_frontmatter(data: dict[str, Any], body: str) -> str:
    """把 data 序列化为 --- yaml --- 头，拼回 body。"""
    if yaml is None:
        raise RuntimeError("pyyaml is required to write frontmatter")
    frontmatter = yaml.safe_dump(data, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{frontmatter}\n---\n{body}"


def ensure_note_tags(note_path: Path, tags: list[str]) -> bool:
    """把 tags 幂等写入 note 的 YAML frontmatter。相等则不写；有变化才回写并返回 True。

    - 若 note 无 frontmatter：不做任何改动，返回 False（避免破坏无 fm 的文件）。
    - 保留 frontmatter 其它字段的顺序。
    - tags 归一为 list[str]。
    """
    if not note_path.exists():
        return False
    text = note_path.read_text(encoding="utf-8", errors="ignore")
    data, body = parse_frontmatter(text)
    if data is None:
        return False
    want = [str(t) for t in (tags or []) if t]
    have = data.get("tags")
    have_list = [str(t) for t in have or []] if not isinstance(have, str) else [have]
    if have_list == want:
        return False
    # 把 tags 放到最前面，其它字段顺序保留
    new_data: dict[str, Any] = {"tags": want}
    for k, v in data.items():
        if k == "tags":
            continue
        new_data[k] = v
    atomic_write_text(note_path, dump_frontmatter(new_data, body), encoding="utf-8")
    return True


@contextmanager
def file_lock(path: Path):
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as f:
        if fcntl is not None:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def update_json_file(
    path: Path,
    default: Any,
    mutate: Callable[[Any], Any],
    *,
    write_if_changed: bool = False,
) -> Any:
    with file_lock(path):
        data = load_json(path, default)
        before = None
        if write_if_changed:
            before = json.dumps(data, ensure_ascii=False, sort_keys=True)
        result = mutate(data)
        if not write_if_changed or json.dumps(data, ensure_ascii=False, sort_keys=True) != before:
            atomic_write_json(path, data)
        return result


def load_candidates() -> dict[str, Any]:
    return load_json(CANDIDATES, {"date": "", "items": []})


def write_candidates(data: dict[str, Any]) -> None:
    with file_lock(CANDIDATES):
        atomic_write_json(CANDIDATES, data)


def update_candidates(mutate: Callable[[dict[str, Any]], Any]) -> Any:
    return update_json_file(CANDIDATES, {"date": "", "items": []}, mutate)


def update_candidates_if_changed(mutate: Callable[[dict[str, Any]], Any]) -> Any:
    return update_json_file(
        CANDIDATES,
        {"date": "", "items": []},
        mutate,
        write_if_changed=True,
    )


def candidate_defaults(item: dict[str, Any], today: str) -> dict[str, Any]:
    defaults = {
        "tier": "",
        "tldr": "",
        "reason": "",
        "tags_suggested": [],
        "tag_candidates": [],
        "area": "",
        "status": "new",
        # stage = 已达到的阅读深度（与瞬时 status 正交）：
        #   "" 仅抓取 → tldr 有两句话 → intuition 读过直觉 → extend 完整九段
        "stage": "",
        # citations = OpenAlex cited_by_count（可抓维度）；None 表示尚未抓取
        "citations": None,
        "citations_updated": "",
        "date_added": today,
        "extend_log": "",
        "extend_error": "",
        "extend_started": "",
        "extend_finished": "",
    }
    for key, value in defaults.items():
        item.setdefault(key, copy.deepcopy(value))
    return item


# stage（阅读深度）与 status（瞬时生命周期）正交。
# stage 由"已产出的语义资产"数据化推导，避免和 status 语义纠缠。
def derive_stage(item: dict[str, Any]) -> str:
    """从一条候选已有的资产推断它到达的最深阅读层。

    - extend：已落库完整精读笔记
    - intuition：只落到直觉层
    - tldr：有两句话 TLDR
    - ""：仅抓取
    显式 stage 权威（intuition/extend 由笔记 frontmatter 写入），因为 intuition 笔记同样
    status=extended、带 note_path，不能仅凭"有笔记"就判成 extend。只在 stage 未定时推断，
    且规则只升不降。
    """
    order = {"": 0, "tldr": 1, "intuition": 2, "extend": 3}
    current = item.get("stage") or ""
    if current in ("intuition", "extend"):
        return current  # 已由笔记 frontmatter 确定深度，权威，不再由"有笔记"覆盖
    inferred = ""
    if item.get("status") == "extended" or item.get("note_path"):
        inferred = "extend"
    elif (item.get("tldr") or "").strip():
        inferred = "tldr"
    return inferred if order.get(inferred, 0) >= order.get(current, 0) else current


def known_ids_from_papers_and_seen() -> set[str]:
    ids: set[str] = set()
    if PAPERS.exists():
        for p in PAPERS.rglob("*.md"):
            aid = norm_id(p.name)
            if aid:
                ids.add(aid)
    ids |= set(load_json(STATE / "seen.json", []))
    return ids


def main() -> None:
    import sys

    if len(sys.argv) < 2:
        print(json.dumps(CONFIG, ensure_ascii=False, indent=2))
        return
    value = config_value(sys.argv[1], "")
    if isinstance(value, (dict, list)):
        print(json.dumps(value, ensure_ascii=False))
    else:
        print(value)


if __name__ == "__main__":
    main()
