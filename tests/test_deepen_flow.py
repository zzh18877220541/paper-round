"""Phase 1 契约测试：直觉层 + append-extend 的确定性部分（不触发 opencode）。

覆盖：intuition 触发框正则、note_stage 读取、_splice_extend 拼接与 stage 翻转、
过短重段落拒绝（不破坏原笔记）。这些是"在 Obsidian 内勾选自动续写"闭环的地基。
"""
import sys
import tempfile
import unittest
from pathlib import Path

PIPE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPE))
sys.path.insert(0, str(PIPE / "backend"))

try:
    import main  # noqa: E402
    HAVE_MAIN = True
except Exception:  # fastapi 缺失等
    HAVE_MAIN = False

from common import parse_frontmatter  # noqa: E402

INTUITION_NOTE = """---
tags: [domain/language, approach/OPD]
arxiv: "2606.00001"
stage: intuition
---

# Foo: A Test Paper

- [ ] 已精读
- [ ] 深挖公式（extend）：读完直觉觉得值得深挖，就勾这个

> TL;DR 直觉一句话。

## 心智模型
一个类比。

## 核心直觉：它凭什么work
关键想法。
"""

DEEP_PART = """## Definition
名词解释。

## Method
$$L = \\alpha x + \\beta$$
符号说明与直觉。

## Experiment
AIME 提升到 43.9。

## Conclusion
结论。

## Related
和 GKD 同路线。
"""


@unittest.skipUnless(HAVE_MAIN, "backend/main 依赖不可用（缺 fastapi）")
class DeepenTriggerRegexTest(unittest.TestCase):
    def test_checked_box_matches(self):
        self.assertTrue(main.DEEPEN_TRIGGER_RE.search("- [x] 深挖公式（extend）"))
        self.assertTrue(main.DEEPEN_TRIGGER_RE.search("- [X] 深挖公式"))

    def test_unchecked_box_no_match(self):
        self.assertIsNone(main.DEEPEN_TRIGGER_RE.search("- [ ] 深挖公式（extend）"))

    def test_id_from_filename(self):
        self.assertEqual(main.ID_FROM_URL_RE.search("SomeMethod-2306.12345.md").group(1), "2306.12345")


@unittest.skipUnless(HAVE_MAIN, "backend/main 依赖不可用（缺 fastapi）")
class SpliceExtendTest(unittest.TestCase):
    def setUp(self):
        self._orig_vault = main.VAULT
        self._tmp = tempfile.TemporaryDirectory()
        main.VAULT = Path(self._tmp.name)

    def tearDown(self):
        main.VAULT = self._orig_vault
        self._tmp.cleanup()

    def _write(self, rel, text):
        p = main.VAULT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_note_stage_reads_frontmatter(self):
        self._write("n.md", INTUITION_NOTE)
        self.assertEqual(main.note_stage("n.md"), "intuition")

    def test_note_stage_missing_file(self):
        self.assertEqual(main.note_stage("nope.md"), "")

    def test_splice_appends_and_flips_stage(self):
        self._write("n.md", INTUITION_NOTE)
        out = self._write("part.md", DEEP_PART)
        ok = main._splice_extend("n.md", out)
        self.assertTrue(ok)
        text = (main.VAULT / "n.md").read_text(encoding="utf-8")
        data, body = parse_frontmatter(text)
        self.assertEqual(data["stage"], "extend")
        # 直觉部分保留
        self.assertIn("## 心智模型", text)
        self.assertIn("## 核心直觉", text)
        # 深段落追加，公式完整（单反斜杠）
        self.assertIn("## Method", text)
        self.assertIn("\\alpha", text)
        self.assertIn("## Related", text)
        # 有分隔线
        self.assertIn("\n---\n", body)

    def test_splice_rejects_short_part(self):
        self._write("n.md", INTUITION_NOTE)
        out = self._write("short.md", "太短")
        self.assertFalse(main._splice_extend("n.md", out))
        # 原笔记不被破坏
        self.assertEqual(main.note_stage("n.md"), "intuition")

    def test_splice_missing_out_file(self):
        self._write("n.md", INTUITION_NOTE)
        self.assertFalse(main._splice_extend("n.md", main.VAULT / "does-not-exist.md"))


if __name__ == "__main__":
    unittest.main()
