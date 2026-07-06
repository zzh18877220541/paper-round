# 一次性迁移脚本（仅历史用）

这些脚本是从旧版 OPD 库结构迁移到新五维度标签体系时用的，**新用户不需要跑**。

- `migrate.py` — 旧 `OPD/` 目录结构 → 新 `Papers/<领域>/` 布局 + 旧 tag 归一
- `migrate_taxonomy.py` — 批量重写历史论文笔记的 frontmatter tag
- `backfill_library.py` — 把 `Papers/` 下存量精读笔记并入 candidates.json
- `backfill_note_tags.py` — 把 candidates.json 的 tags_suggested 回填到 note YAML

保留它们只为参考。如果你是新用户，忽略这个目录。
