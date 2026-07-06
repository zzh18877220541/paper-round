#!/usr/bin/env python3
"""SQLite 存储层：精读库索引 + 全量历史。

职责划分：
- candidates.json：活跃工作集（new/screened/digested 待处理），AI 和 apply.py 读写
- papers.db：精读库索引（extended 项），前端 Library/Dashboard/Stats 查询

为什么不是全量进 DB：AI 筛选/TLDR 需要一个紧凑文件快速读取；精读库需要可查询索引。
两者访问模式不同，分开比单文件喂两种模式更高效。

表结构：
- papers：每篇论文一行，主键 id。含 candidates.json 的所有字段（tags/note_path 等）。
- 自动维护：extend 完成时 upsert；candidates.json 清理 extended 项时不动 DB（DB 是归档）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from common import OUT, PIPE, atomic_write_json

DB_PATH = OUT / "papers.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    authors TEXT NOT NULL DEFAULT '[]',
    abstract TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    found_via TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '',
    tldr TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    tags_suggested TEXT NOT NULL DEFAULT '[]',
    tag_candidates TEXT NOT NULL DEFAULT '[]',
    area TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    note_path TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    date_added TEXT NOT NULL DEFAULT '',
    digested_date TEXT NOT NULL DEFAULT '',
    citations INTEGER,
    citations_updated TEXT NOT NULL DEFAULT '',
    conf TEXT NOT NULL DEFAULT '',
    forum_url TEXT NOT NULL DEFAULT '',
    extend_started TEXT NOT NULL DEFAULT '',
    extend_finished TEXT NOT NULL DEFAULT '',
    extend_error TEXT NOT NULL DEFAULT '',
    raw TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_papers_status ON papers(status);
CREATE INDEX IF NOT EXISTS idx_papers_area ON papers(area);
CREATE INDEX IF NOT EXISTS idx_papers_stage ON papers(stage);
CREATE INDEX IF NOT EXISTS idx_papers_date_added ON papers(date_added);
"""

# 列名（顺序与 schema 一致）。raw/updated_at 总是覆盖；其它列新值非空才覆盖。
_COLS = [
    "id", "title", "url", "authors", "abstract", "source", "found_via",
    "tier", "tldr", "reason", "tags_suggested", "tag_candidates", "area",
    "status", "note_path", "stage", "date_added", "digested_date",
    "citations", "citations_updated", "conf", "forum_url",
    "extend_started", "extend_finished", "extend_error", "raw", "updated_at",
]
# 更新时"新值非空才覆盖旧值"的列（raw/updated_at 除外，它们总是覆盖）
_PRESERVE_COLS = [c for c in _COLS if c not in ("id", "raw", "updated_at")]


def _build_upsert_sql() -> str:
    placeholders = ",".join(["?"] * len(_COLS))
    # 非空才覆盖：COALESCE(NULLIF(excluded.x,''), papers.x)
    # 对 citations（integer，可能 NULL）特殊处理：新值非 NULL 才覆盖
    parts = []
    for c in _PRESERVE_COLS:
        if c == "citations":
            parts.append(f"{c}=COALESCE(excluded.{c}, papers.{c})")
        else:
            parts.append(f"{c}=COALESCE(NULLIF(excluded.{c},''), papers.{c})")
    parts.append("raw=excluded.raw")
    parts.append("updated_at=excluded.updated_at")
    updates = ",".join(parts)
    return f"INSERT INTO papers ({','.join(_COLS)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}"


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path | None = None) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()


def _to_jsonable(v: Any) -> Any:
    """确保值可 JSON 序列化（list/dict 转 JSON 字符串，其它原样）。"""
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return v


def upsert(item: dict[str, Any], db_path: Path | None = None) -> None:
    """upsert 一条 item 到 papers 表。未知字段进 raw（JSON）。新值非空才覆盖旧值。"""
    init_db(db_path)
    conn = connect(db_path)
    try:
        import datetime as dt
        now = dt.datetime.now().isoformat()
        known = {k: _to_jsonable(item.get(k, "")) for k in _COLS
                 if k not in ("raw", "updated_at")}
        unknown = {k: v for k, v in item.items() if k not in _COLS}
        known["raw"] = json.dumps(unknown, ensure_ascii=False)
        known["updated_at"] = now
        if known["citations"] in ("", None):
            known["citations"] = None
        elif not isinstance(known["citations"], int):
            try:
                known["citations"] = int(known["citations"])
            except (TypeError, ValueError):
                known["citations"] = None

        conn.execute(_build_upsert_sql(), [known.get(c) for c in _COLS])
        conn.commit()
    finally:
        conn.close()


def upsert_many(items: list[dict[str, Any]], db_path: Path | None = None) -> int:
    """批量 upsert。返回写入条数。新值非空才覆盖旧值。"""
    init_db(db_path)
    conn = connect(db_path)
    try:
        import datetime as dt
        now = dt.datetime.now().isoformat()
        sql = _build_upsert_sql()
        for item in items:
            known = {k: _to_jsonable(item.get(k, "")) for k in _COLS
                     if k not in ("raw", "updated_at")}
            unknown = {k: v for k, v in item.items() if k not in _COLS}
            known["raw"] = json.dumps(unknown, ensure_ascii=False)
            known["updated_at"] = now
            if known["citations"] in ("", None):
                known["citations"] = None
            elif not isinstance(known["citations"], int):
                try:
                    known["citations"] = int(known["citations"])
                except (TypeError, ValueError):
                    known["citations"] = None
            conn.execute(sql, [known.get(c) for c in _COLS])
        conn.commit()
        return len(items)
    finally:
        conn.close()


def get(aid: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """按 id 取一条，还原 list/dict 字段。"""
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM papers WHERE id=?", (aid,)).fetchone()
        return _row_to_item(row) if row else None
    finally:
        conn.close()


def query(
    status: str | None = None,
    area: str | None = None,
    stage: str | None = None,
    limit: int = 0,
    offset: int = 0,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """按条件查询精读库。"""
    conn = connect(db_path)
    try:
        clauses, args = [], []
        if status:
            clauses.append("status=?"); args.append(status)
        if area:
            clauses.append("area=?"); args.append(area)
        if stage:
            clauses.append("stage=?"); args.append(stage)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM papers{where} ORDER BY date_added DESC"
        if limit and limit > 0:
            sql += f" LIMIT {limit} OFFSET {offset}"
        rows = conn.execute(sql, args).fetchall()
        return [_row_to_item(r) for r in rows]
    finally:
        conn.close()


def count_by_status(db_path: Path | None = None) -> dict[str, int]:
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT status, COUNT(*) as n FROM papers GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}
    finally:
        conn.close()


def all_ids(db_path: Path | None = None) -> set[str]:
    conn = connect(db_path)
    try:
        return {r["id"] for r in conn.execute("SELECT id FROM papers").fetchall()}
    finally:
        conn.close()


def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    """把 DB row 还原成 item dict（list/dict 字段反序列化）。"""
    item = {}
    for k in _COLS:
        if k in ("raw", "updated_at"):
            continue
        v = row[k] if k in row.keys() else ""
        if v is None:
            item[k] = None
            continue
        if k in ("authors", "tags_suggested", "tag_candidates"):
            try:
                item[k] = json.loads(v)
            except (json.JSONDecodeError, TypeError):
                item[k] = []
        else:
            item[k] = v
    # 还原 raw 里的未知字段
    try:
        raw = json.loads(row["raw"]) if row["raw"] else {}
        item.update(raw)
    except (json.JSONDecodeError, TypeError):
        pass
    return item


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法: store.py [migrate <candidates.json> | stats | query <status>]")
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "stats":
        print(json.dumps(count_by_status(), ensure_ascii=False, indent=2))
    elif cmd == "query":
        status = sys.argv[2] if len(sys.argv) > 2 else None
        items = query(status=status)
        print(f"共 {len(items)} 条")
        for it in items[:5]:
            print(f"  {it['id']} {it.get('title','')[:50]} [{it.get('status')}]")
    elif cmd == "migrate":
        src = Path(sys.argv[2]) if len(sys.argv) > 2 else OUT / "candidates.json"
        data = json.loads(src.read_text(encoding="utf-8"))
        n = upsert_many(data.get("items", []))
        print(f"迁移 {n} 条 → {DB_PATH}")
