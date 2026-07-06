from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PIPE = Path(__file__).resolve().parents[1]
if str(PIPE) not in sys.path:
    sys.path.insert(0, str(PIPE))

import common
import fetch
import review_taxonomy
import taxonomy
from fetch_conf import cvf_id_for_href


class CommonContractTest(unittest.TestCase):
    def test_norm_id_extracts_arxiv_id(self):
        self.assertEqual(common.norm_id("https://arxiv.org/abs/2606.12345v2"), "2606.12345")
        self.assertEqual(common.norm_id("no id"), "")

    def test_stable_id_is_deterministic(self):
        href = "/content/CVPR2026/html/example.html"
        self.assertEqual(cvf_id_for_href(href), cvf_id_for_href(href))
        self.assertTrue(cvf_id_for_href(href).startswith("cvf:"))
        self.assertNotEqual(cvf_id_for_href(href), cvf_id_for_href(href + "?x=1"))

    def test_locked_atomic_json_update(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"

            def mutate(data):
                data["items"].append({"id": "2606.00001"})
                return len(data["items"])

            count = common.update_json_file(path, {"items": []}, mutate)
            self.assertEqual(count, 1)
            self.assertEqual(common.load_json(path, {})["items"][0]["id"], "2606.00001")


class FetchContractTest(unittest.TestCase):
    def test_dedup_merges_found_via_and_conf_fields(self):
        raw = [
            {
                "id": "2606.00001",
                "title": "A",
                "abstract": "",
                "source": "arxiv",
                "found_via": "arxiv:cs.CL",
            },
            {
                "id": "2606.00001",
                "title": "A",
                "abstract": "filled",
                "source": "hf",
                "found_via": "hf-trending:5",
                "conf": "ICLR-2026",
                "forum_url": "https://openreview.net/forum?id=x",
            },
        ]

        items = fetch.dedup_items(raw, known=set())
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["abstract"], "filled")
        self.assertEqual(items[0]["conf"], "ICLR-2026")
        self.assertIn("arxiv:cs.CL", items[0]["found_via"])
        self.assertIn("hf-trending:5", items[0]["found_via"])


class TaxonomyContractTest(unittest.TestCase):
    def test_legacy_area_agent_memory_splits_to_domain_and_task(self):
        # 依赖 taxonomy.yaml 的 legacy_map 含 area/agent-memory 映射；
        # 模板 legacy_map 为空时跳过（这是个人实例的契约）
        tax = taxonomy.load_taxonomy()
        if "area/agent-memory" not in (tax.get("legacy_map") or {}):
            self.skipTest("legacy_map 无 area/agent-memory（模板 taxonomy）")
        result = taxonomy.normalize_tags(["area/agent-memory"])
        self.assertEqual(result.tags, ["domain/agent", "task/memory"])
        self.assertEqual(result.candidates, [])

    def test_legacy_topic_reward_modeling_maps_to_task(self):
        tax = taxonomy.load_taxonomy()
        if "topic/reward-modeling" not in (tax.get("legacy_map") or {}):
            self.skipTest("legacy_map 无 topic/reward-modeling（模板 taxonomy）")
        result = taxonomy.normalize_tags(["topic/reward-modeling"])
        self.assertEqual(result.tags, ["task/reward-modeling"])
        self.assertEqual(result.candidates, [])

    def test_object_tag_is_not_part_of_active_taxonomy(self):
        result = taxonomy.normalize_tags(["object/memory"])
        self.assertEqual(result.tags, [])
        self.assertEqual(result.candidates[0]["reason"], "unknown tag prefix")

    def test_unknown_legacy_tag_becomes_candidate(self):
        result = taxonomy.normalize_tags(["topic/new-random-thing"])
        self.assertEqual(result.tags, [])
        self.assertEqual(result.candidates[0]["dimension"], "property")

    def test_derive_area_routes_image_edit_above_image_gen(self):
        # task/edit 必须先于 image-gen 命中（规则在 yaml 中顺序敏感）
        self.assertEqual(taxonomy.derive_area(["domain/image", "task/edit"]), "image-edit")
        self.assertEqual(taxonomy.derive_area(["domain/image", "task/generate"]), "image-gen")
        self.assertEqual(taxonomy.derive_area(["domain/image"]), "image-gen")

    def test_derive_area_routes_agent_memory_above_agent(self):
        self.assertEqual(taxonomy.derive_area(["domain/agent", "task/memory"]), "agent-memory")
        self.assertEqual(taxonomy.derive_area(["domain/agent", "task/plan"]), "agent")

    def test_derive_area_multimodal_wins_over_language(self):
        # 同时含 domain/language 和 domain/multimodal 时按规则顺序，multimodal 在前应胜出
        self.assertEqual(
            taxonomy.derive_area(["domain/language", "domain/multimodal", "approach/OPD"]),
            "MLLM",
        )

    def test_derive_area_opd_only_falls_back_to_llm(self):
        # 仅有 approach/OPD 而无 domain，仍归 LLM 桶（兼容历史 OPD 标签）
        # 依赖 taxonomy.yaml 的 area_routing 含 OPD 特例；模板无此规则时跳过
        tax = taxonomy.load_taxonomy()
        llm_rule = next((r for r in tax.get("area_routing", []) if r.get("area") == "LLM"), {})
        if "approach/OPD" not in (llm_rule.get("any") or []):
            self.skipTest("area_routing LLM 规则无 approach/OPD（模板 taxonomy）")
        self.assertEqual(taxonomy.derive_area(["approach/OPD"]), "LLM")

    def test_derive_area_empty_when_no_signal(self):
        self.assertEqual(taxonomy.derive_area([]), "")
        self.assertEqual(taxonomy.derive_area(["artifact/method"]), "")

    def test_derive_area_fallback_overrides_rules(self):
        self.assertEqual(taxonomy.derive_area(["domain/image"], fallback="LLM"), "LLM")


class TaxonomyReviewContractTest(unittest.TestCase):
    def test_review_queue_merge_is_idempotent_by_batch_id(self):
        queue = review_taxonomy.empty_queue()
        latest = {
            "date": "2026-06-30",
            "items": [
                {
                    "dimension": "property",
                    "name": "explainability",
                    "source_tag": "topic/explainability",
                    "count": 2,
                    "examples": [{"id": "2606.00001", "title": "A"}],
                }
            ],
        }

        self.assertTrue(review_taxonomy.merge_latest(queue, latest, "same-batch"))
        self.assertFalse(review_taxonomy.merge_latest(queue, latest, "same-batch"))
        self.assertEqual(queue["items"][0]["candidate_tag"], "property/explainability")
        self.assertEqual(queue["items"][0]["count"], 2)

    def test_review_suggests_alias_from_taxonomy_alias(self):
        taxonomy_data = {
            "dimensions": {
                "property": {
                    "values": {
                        "interpretability": {
                            "label": "Interpretability",
                            "aliases": ["explainability"],
                        }
                    }
                }
            }
        }
        item = {"dimension": "property", "name": "explainability", "source_tags": ["topic/explainability"]}

        suggestions = review_taxonomy.suggest_targets(item, taxonomy_data)
        self.assertEqual(suggestions[0]["tag"], "property/interpretability")


# ---------------------------------------------------------------------------
# candidate_defaults 契约：这是防止 "Discretizing Reward Models 每天出现" 那类
# bug 的第一道防线——任何写入 candidates.json 的 item 都必须过一遍它。
# ---------------------------------------------------------------------------
class CandidateDefaultsContractTest(unittest.TestCase):
    REQUIRED_KEYS = {
        "tier", "tldr", "reason", "tags_suggested", "tag_candidates",
        "area", "status", "date_added",
    }

    def test_defaults_fill_all_required_keys_including_date_added(self):
        item = {"id": "2606.00001", "title": "x", "url": "u"}
        out = common.candidate_defaults(item, "2026-06-30")
        for key in self.REQUIRED_KEYS:
            self.assertIn(key, out, f"缺字段 {key} 会导致该项无法被前端正确按日期过滤")
        self.assertEqual(out["date_added"], "2026-06-30")
        self.assertEqual(out["status"], "new")
        self.assertEqual(out["tags_suggested"], [])
        self.assertEqual(out["tag_candidates"], [])

    def test_defaults_do_not_clobber_existing_fields(self):
        # 已有值不能被 default 覆盖（否则 add 端点的 tier=strong 会被抹掉）
        item = {
            "id": "2606.00002", "tier": "strong", "status": "extending",
            "date_added": "2026-05-20", "tags_suggested": ["approach/OPD"],
        }
        out = common.candidate_defaults(item, "2026-06-30")
        self.assertEqual(out["tier"], "strong")
        self.assertEqual(out["status"], "extending")
        self.assertEqual(out["date_added"], "2026-05-20")
        self.assertEqual(out["tags_suggested"], ["approach/OPD"])

    def test_defaults_returns_same_dict_reference(self):
        # 现在实现是原地改。若哪天改成返回新 dict，调用方（fetch/main.py）需一起更新。
        item = {"id": "x"}
        self.assertIs(common.candidate_defaults(item, "2026-06-30"), item)

    def test_defaults_include_stage_and_citations(self):
        item = {"id": "2606.00003", "title": "x", "url": "u"}
        out = common.candidate_defaults(item, "2026-06-30")
        self.assertEqual(out["stage"], "")
        self.assertIsNone(out["citations"])
        self.assertEqual(out["citations_updated"], "")


class DeriveStageContractTest(unittest.TestCase):
    """stage（阅读深度）与 status（瞬时）正交，且只升不降。"""

    def test_extended_status_is_extend(self):
        self.assertEqual(common.derive_stage({"status": "extended"}), "extend")

    def test_note_path_implies_extend(self):
        self.assertEqual(common.derive_stage({"status": "digested", "note_path": "Papers/x.md"}), "extend")

    def test_tldr_implies_tldr_stage(self):
        self.assertEqual(common.derive_stage({"status": "digested", "tldr": "两句话"}), "tldr")

    def test_empty_when_no_asset(self):
        self.assertEqual(common.derive_stage({"status": "new"}), "")
        self.assertEqual(common.derive_stage({"status": "screened", "tldr": ""}), "")

    def test_intuition_stage_preserved(self):
        self.assertEqual(common.derive_stage({"status": "digested", "stage": "intuition", "tldr": "x"}), "intuition")

    def test_never_downgrades(self):
        # 已到 extend 的项，即便当前 status 不是 extended 也不该被降级
        self.assertEqual(common.derive_stage({"status": "failed", "stage": "extend"}), "extend")


# ---------------------------------------------------------------------------
# candidates 集合级不变量：防止历史遗留缺字段项污染视图
# ---------------------------------------------------------------------------
class CandidatesInvariantTest(unittest.TestCase):
    """扫描真实 out/candidates.json，若字段缺失即报错。
    未来任何写入路径漏掉 candidate_defaults 都会被这个测试逮住。
    """

    def test_every_item_has_date_added(self):
        path = common.CANDIDATES
        if not path.exists():
            self.skipTest("尚无 candidates.json（新克隆的仓库）")
        data = common.load_json(path, {"items": []})
        missing = [
            it.get("id", "<no-id>") for it in data.get("items", [])
            if not it.get("date_added")
        ]
        self.assertEqual(missing, [],
            f"以下候选缺 date_added，会在前端每天误挤进「今日」：{missing[:5]} …")

    def test_every_item_has_status(self):
        path = common.CANDIDATES
        if not path.exists():
            self.skipTest("尚无 candidates.json")
        data = common.load_json(path, {"items": []})
        missing = [it.get("id") for it in data.get("items", []) if not it.get("status")]
        self.assertEqual(missing, [], f"缺 status 的候选：{missing[:5]}")

    def test_every_item_has_id(self):
        path = common.CANDIDATES
        if not path.exists():
            self.skipTest("尚无 candidates.json")
        data = common.load_json(path, {"items": []})
        no_id = [i for i, it in enumerate(data.get("items", [])) if not it.get("id")]
        self.assertEqual(no_id, [], f"无 id 的候选（会破坏去重与前端 key）：索引 {no_id[:5]}")


# ---------------------------------------------------------------------------
# fetch.merge_candidates：新旧合并时不能丢字段
# ---------------------------------------------------------------------------
class FetchMergeCandidatesTest(unittest.TestCase):
    def test_merge_preserves_date_added_on_new_items(self):
        """fetch 主流程：抓到的新项必须走 candidate_defaults 拿到 date_added。"""
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "candidates.json"
            original = common.CANDIDATES
            common.CANDIDATES = path
            try:
                common.write_candidates({"date": "", "items": []})
                today = "2026-06-30"
                new_item = {
                    "id": "2606.99999", "title": "t", "url": "u",
                    "source": "arxiv", "found_via": "arxiv:cs.CL",
                }
                common.candidate_defaults(new_item, today)
                fresh, total = fetch.merge_candidates([new_item], today)
                self.assertEqual(len(fresh), 1)
                self.assertEqual(fresh[0]["date_added"], today)
                # 从磁盘重读，date_added 也在
                on_disk = common.load_candidates()
                self.assertEqual(on_disk["items"][0]["date_added"], today)
            finally:
                common.CANDIDATES = original


# ---------------------------------------------------------------------------
# taxonomy_edit.apply_decisions：四种动作在真实 yaml 上都能正确落地
# ---------------------------------------------------------------------------
class TaxonomyEditContractTest(unittest.TestCase):
    def _fresh_taxonomy_doc(self, tmp_path: Path) -> Path:
        import yaml as _yaml
        doc = {
            "version": 1,
            "area_routing": [],
            "dimensions": {
                "approach": {"values": {
                    "RAG": {"label": "RAG", "aliases": []},
                    "diffusion": {"label": "Diffusion", "aliases": []},
                }},
                "domain": {"values": {"image": {"label": "Image"}}},
                "property": {"values": {}},
            },
            "legacy_map": {},
        }
        tmp_path.write_text(_yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return tmp_path

    def _swap_taxonomy_files(self, path: Path, queue_path: Path):
        import taxonomy_edit
        self._orig_tax = taxonomy_edit.TAXONOMY_FILE
        self._orig_q = taxonomy_edit.QUEUE_FILE
        taxonomy_edit.TAXONOMY_FILE = path
        taxonomy_edit.QUEUE_FILE = queue_path
        # taxonomy.load_taxonomy 用的是它自己的常量
        self._orig_tax_load = taxonomy.TAXONOMY_FILE
        taxonomy.TAXONOMY_FILE = path

    def _restore(self):
        import taxonomy_edit
        taxonomy_edit.TAXONOMY_FILE = self._orig_tax
        taxonomy_edit.QUEUE_FILE = self._orig_q
        taxonomy.TAXONOMY_FILE = self._orig_tax_load

    def test_alias_writes_legacy_map_entry(self):
        import taxonomy_edit
        with tempfile.TemporaryDirectory() as td:
            tax_path = self._fresh_taxonomy_doc(Path(td) / "tax.yaml")
            queue_path = Path(td) / "queue.json"
            queue_path.write_text('{"items":[{"key":"approach/graph-rag"}]}', encoding="utf-8")
            self._swap_taxonomy_files(tax_path, queue_path)
            try:
                r = taxonomy_edit.apply_decisions([{
                    "key": "approach/graph-rag", "decision": "alias",
                    "target_tags": ["approach/RAG"],
                    "source_tags": ["approach/graph-rag", "topic/graph-rag"],
                }])
                self.assertEqual(r["applied"], 1)
                # 注意：load_taxonomy 有默认参数 = TAXONOMY_FILE（定义时求值），
                # 后续 patch module 属性不生效。测试里必须显式传 path。
                doc = taxonomy.load_taxonomy(tax_path)
                self.assertEqual(doc["legacy_map"]["approach/graph-rag"], ["approach/RAG"])
                self.assertEqual(doc["legacy_map"]["topic/graph-rag"], ["approach/RAG"])
                # 队列里的对应 key 被移除
                import json as _json
                remaining = _json.loads(queue_path.read_text())["items"]
                self.assertEqual([it.get("key") for it in remaining], [])
            finally:
                self._restore()

    def test_create_adds_new_value_and_legacy_map(self):
        import taxonomy_edit
        with tempfile.TemporaryDirectory() as td:
            tax_path = self._fresh_taxonomy_doc(Path(td) / "tax.yaml")
            queue_path = Path(td) / "queue.json"
            queue_path.write_text('{"items":[]}', encoding="utf-8")
            self._swap_taxonomy_files(tax_path, queue_path)
            try:
                r = taxonomy_edit.apply_decisions([{
                    "key": "approach/flow-matching", "decision": "create",
                    "target_tags": ["approach/flow-matching"],
                    "source_tags": ["approach/flow", "method/flow-matching"],
                    "dimension": "approach", "name": "flow-matching",
                }])
                self.assertEqual(r["applied"], 1)
                doc = taxonomy.load_taxonomy(tax_path)
                self.assertIn("flow-matching", doc["dimensions"]["approach"]["values"])
                # 旧 tag 映射到新 tag
                self.assertEqual(doc["legacy_map"]["approach/flow"], ["approach/flow-matching"])
            finally:
                self._restore()

    def test_reject_writes_to_rejected_bucket(self):
        import taxonomy_edit
        with tempfile.TemporaryDirectory() as td:
            tax_path = self._fresh_taxonomy_doc(Path(td) / "tax.yaml")
            queue_path = Path(td) / "queue.json"
            queue_path.write_text('{"items":[]}', encoding="utf-8")
            self._swap_taxonomy_files(tax_path, queue_path)
            try:
                r = taxonomy_edit.apply_decisions([{
                    "key": "approach/foobar", "decision": "reject",
                    "source_tags": ["approach/foobar"], "reason": "too narrow",
                }])
                self.assertEqual(r["applied"], 1)
                doc = taxonomy.load_taxonomy(tax_path)
                self.assertIn("approach/foobar", doc.get("rejected", {}))
                self.assertEqual(doc["rejected"]["approach/foobar"]["reason"], "too narrow")
            finally:
                self._restore()

    def test_invalid_decision_reports_error_and_does_not_write(self):
        import taxonomy_edit
        with tempfile.TemporaryDirectory() as td:
            tax_path = self._fresh_taxonomy_doc(Path(td) / "tax.yaml")
            queue_path = Path(td) / "queue.json"
            queue_path.write_text('{"items":[]}', encoding="utf-8")
            before = tax_path.read_text()
            self._swap_taxonomy_files(tax_path, queue_path)
            try:
                r = taxonomy_edit.apply_decisions([{
                    "key": "approach/x", "decision": "alias",
                    "target_tags": [],  # 少 target_tags
                    "source_tags": ["approach/x"],
                }])
                self.assertEqual(r["applied"], 0)
                self.assertIn("error", r["results"][0])
                # 文件未被改写
                self.assertEqual(tax_path.read_text(), before)
            finally:
                self._restore()


# ---------------------------------------------------------------------------
# decisions_log：追写 + 去重 + 采样
# ---------------------------------------------------------------------------
class DecisionsLogTest(unittest.TestCase):
    def setUp(self):
        import decisions_log
        self.mod = decisions_log
        self._orig_log = decisions_log.LOG_FILE
        self._tmp = tempfile.TemporaryDirectory()
        decisions_log.LOG_FILE = Path(self._tmp.name) / "log.jsonl"

    def tearDown(self):
        self.mod.LOG_FILE = self._orig_log
        self._tmp.cleanup()

    def test_append_writes_jsonl_with_required_fields(self):
        n = self.mod.append_entries([
            {"key": "a/x", "decision": "alias", "target_tags": ["a/y"], "reason": "r"},
        ])
        self.assertEqual(n, 1)
        entries = self.mod.load_entries()
        self.assertEqual(entries[0]["key"], "a/x")
        self.assertEqual(entries[0]["decision"], "alias")
        self.assertIn("ts", entries[0])

    def test_skip_incomplete_entries(self):
        n = self.mod.append_entries([
            {"decision": "alias"},        # 无 key
            {"key": "a/x"},                # 无 decision
            {"key": "a/y", "decision": "reject"},
        ])
        self.assertEqual(n, 1)

    def test_dedupe_keeps_latest_by_key(self):
        # 用手写多行 jsonl 模拟"同 key 多决策"
        import json as _json, time
        with self.mod.LOG_FILE.open("w", encoding="utf-8") as f:
            f.write(_json.dumps({"ts": "2026-06-01T00:00:00", "key": "a/x",
                                 "decision": "alias", "target_tags": ["a/y"],
                                 "dimension": "a"}) + "\n")
            f.write(_json.dumps({"ts": "2026-06-30T00:00:00", "key": "a/x",
                                 "decision": "reject", "target_tags": [],
                                 "dimension": "a"}) + "\n")
        sample = self.mod.sample_for_prompt()
        self.assertEqual(len(sample), 1)
        self.assertEqual(sample[0]["decision"], "reject", "同 key 应保留最新的决策")

    def test_render_for_prompt_empty_returns_placeholder(self):
        out = self.mod.render_for_prompt()
        self.assertIn("暂无历史决策", out)


# ---------------------------------------------------------------------------
# ensure_note_tags: extend 落地后由程序把 tags_suggested 写入 note YAML
# 而不是让 LLM 自己生成 tag（省 token + 保证一致性）
# ---------------------------------------------------------------------------
class EnsureNoteTagsTest(unittest.TestCase):
    def _write_note(self, path: Path, fm: str, body: str = "\n# Title\n\ncontent\n") -> None:
        path.write_text(f"---\n{fm}\n---\n{body}", encoding="utf-8")

    def test_writes_tags_into_yaml(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "note.md"
            self._write_note(p, 'tags: []\narxiv: "2606.31650"\nstage: extend')
            changed = common.ensure_note_tags(p, ["domain/agent", "task/memory", "approach/RL"])
            self.assertTrue(changed)
            data, _ = common.parse_frontmatter(p.read_text(encoding="utf-8"))
            self.assertEqual(data["tags"], ["domain/agent", "task/memory", "approach/RL"])
            # 其它字段保留
            self.assertEqual(data["arxiv"], "2606.31650")
            self.assertEqual(data["stage"], "extend")

    def test_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "note.md"
            self._write_note(p, 'tags: []\narxiv: "x"\nstage: extend')
            common.ensure_note_tags(p, ["domain/agent"])
            mtime1 = p.stat().st_mtime_ns
            changed = common.ensure_note_tags(p, ["domain/agent"])
            self.assertFalse(changed)
            self.assertEqual(p.stat().st_mtime_ns, mtime1)  # 未写入

    def test_overwrites_existing_tags(self):
        # 覆盖前 LLM 可能已经打了错的 tag（比如 ECHO 被误标 approach/OPD）
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "note.md"
            self._write_note(p, "tags:\n- approach/OPD\n- property/reliability\narxiv: x\nstage: extend")
            common.ensure_note_tags(p, ["domain/agent", "approach/RL"])
            data, _ = common.parse_frontmatter(p.read_text(encoding="utf-8"))
            self.assertEqual(data["tags"], ["domain/agent", "approach/RL"])

    def test_skips_when_no_frontmatter(self):
        # 没有 fm 的 note 不动它，避免把不相关文件搞坏
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "note.md"
            p.write_text("# Just a note\n\nno frontmatter here\n", encoding="utf-8")
            original = p.read_text(encoding="utf-8")
            changed = common.ensure_note_tags(p, ["domain/agent"])
            self.assertFalse(changed)
            self.assertEqual(p.read_text(encoding="utf-8"), original)

    def test_missing_file_returns_false(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "does-not-exist.md"
            self.assertFalse(common.ensure_note_tags(p, ["domain/agent"]))

    def test_empty_tags_list_clears_field(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "note.md"
            self._write_note(p, "tags:\n- domain/old\narxiv: x\nstage: extend")
            changed = common.ensure_note_tags(p, [])
            self.assertTrue(changed)
            data, _ = common.parse_frontmatter(p.read_text(encoding="utf-8"))
            self.assertEqual(data["tags"], [])


# ---------------------------------------------------------------------------
# 前端 date filter 逻辑：直接跑 state.js 的 visibleItems
# ---------------------------------------------------------------------------
class FrontendVisibleItemsTest(unittest.TestCase):
    """用 node 跑真实 state.js，验证 date_added 缺失时不会挤进"今日"视图。
    这是 "Discretizing Reward Models 每天出现" bug 的直接回归测试。
    """

    JS_DIR = PIPE / "backend" / "static" / "js"

    def _run(self, script: str) -> str:
        import subprocess, shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("node 不在 PATH")
        r = subprocess.run(
            [node, "--input-type=module", "-e", script],
            capture_output=True, text=True, cwd=str(self.JS_DIR),
            timeout=30,
        )
        if r.returncode != 0:
            self.fail(f"node exited {r.returncode}:\n{r.stderr}")
        return r.stdout.strip()

    def test_date_added_missing_item_does_not_show_when_date_filter_set(self):
        script = f"""
          const {{ state, visibleItems, setCandidates }} = await import('./state.js');
          setCandidates({{
            date: '2026-06-30',
            items: [
              {{ id: 'ok',   status: 'digested', tier: 'strong', date_added: '2026-06-30' }},
              {{ id: 'bad',  status: 'extended', tier: 'strong' }},   // 缺 date_added
              {{ id: 'old',  status: 'digested', tier: 'strong', date_added: '2026-06-01' }},
            ]
          }});
          state.view = 'daily';          // date filter 只在 daily 视图生效
          state.dateFilter = '2026-06-30';
          state.filter = 'all';
          state.confFilter = null;
          console.log(visibleItems().map(i => i.id).join(','));
        """
        self.assertEqual(self._run(script), "ok",
            "缺 date_added 的项不能因 fallback 到 candidates.date 而挤进今日视图")

    def test_missing_date_shows_only_when_date_filter_cleared(self):
        script = """
          const { state, visibleItems, setCandidates } = await import('./state.js');
          setCandidates({
            date: '2026-06-30',
            items: [
              { id: 'ok',  status: 'digested', tier: 'strong', date_added: '2026-06-30' },
              { id: 'bad', status: 'extended', tier: 'strong' },
            ]
          });
          state.view = 'daily';
          state.dateFilter = null;
          state.filter = 'all';
          state.confFilter = null;
          console.log(visibleItems().map(i => i.id).sort().join(','));
        """
        self.assertEqual(self._run(script), "bad,ok")

    def test_library_view_ignores_date_and_applies_stage_facet(self):
        # 新增：library 总视图无视 dateFilter，且能按 stage / facet 任意维度筛
        script = """
          const { state, visibleItems, setCandidates, clearFacets } = await import('./state.js');
          setCandidates({
            date: '2026-06-30',
            items: [
              { id: 'a', status: 'extended', stage: 'extend', tier: 'strong', date_added: '2026-06-30',
                tags_suggested: ['domain/language','approach/OPD'] },
              { id: 'b', status: 'digested', tier: 'strong', tldr: 'x', date_added: '2026-06-01',
                tags_suggested: ['domain/image'] },
              { id: 'c', status: 'extended', stage: 'intuition', tier: 'edge', date_added: '2026-05-01',
                tags_suggested: ['domain/language'] },
            ]
          });
          state.view = 'library';
          state.dateFilter = '2026-06-30';   // library 应忽略它
          state.stageFilter = 'all';
          state.confFilter = null;
          clearFacets();
          const all = visibleItems().map(i => i.id).sort().join(',');
          // 按 stage=extend 只留 a
          state.stageFilter = 'extend';
          const onlyExtend = visibleItems().map(i => i.id).join(',');
          // 叠加 facet domain/language（清 stage）→ a,c
          state.stageFilter = 'all';
          state.facets.domain = ['domain/language'];
          const lang = visibleItems().map(i => i.id).sort().join(',');
          console.log([all, onlyExtend, lang].join('|'));
        """
        self.assertEqual(self._run(script), "a,b,c|a|a,c")

    def test_library_raw_stage_filter_matches_only_fetch_only(self):
        # 回归："未读"(raw) chip 对应 itemStage()==="" 的项；筛选须与计数口径一致做 raw 归一
        script = """
          const { state, visibleItems, setCandidates, clearFacets, itemStage } = await import('./state.js');
          setCandidates({ date: '2026-06-30', items: [
            { id: 'rawitem', status: 'screened', tier: 'strong', date_added: '2026-06-30' },  // 无 tldr/note → raw
            { id: 'tldritem', status: 'digested', tier: 'strong', tldr: 'x', date_added: '2026-06-30' },
            { id: 'extitem', status: 'extended', stage: 'extend', tier: 'strong', date_added: '2026-06-30' },
          ]});
          state.view = 'library';
          state.confFilter = null;
          clearFacets();
          state.stageFilter = 'raw';
          const raw = visibleItems().map(i => i.id).join(',');
          console.log([itemStage({status:'screened'}), raw].join('|'));
        """
        # itemStage 对 raw 返回 ""，但 raw 筛选应命中该项
        self.assertEqual(self._run(script), "|rawitem")


class ResumableApplyTest(unittest.TestCase):
    """分片增量可续跑：单轮只应用已决分片，未决留待重试；兜底降级不遗漏。"""

    def _setup(self, td, items, date="2026-07-02"):
        import apply as apply_mod

        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        inbox = Path(td) / "inbox"
        cand = out / "candidates.json"
        common.atomic_write_json(cand, {"date": date, "items": items})
        self._patch = [
            (common, "CANDIDATES", common.CANDIDATES),
            (apply_mod, "OUT", apply_mod.OUT),
            (apply_mod, "INBOX", apply_mod.INBOX),
            (apply_mod, "TAG_CANDIDATES", apply_mod.TAG_CANDIDATES),
        ]
        common.CANDIDATES = cand
        apply_mod.OUT = out
        apply_mod.INBOX = inbox
        apply_mod.TAG_CANDIDATES = out / "tag_candidates.json"
        return apply_mod, out, inbox, cand

    def _restore(self):
        for obj, name, val in self._patch:
            setattr(obj, name, val)

    def _statuses(self, cand):
        return {it["id"]: it["status"] for it in common.load_json(cand, {})["items"]}

    def test_tiers_strict_leaves_undecided_new_then_sweep_promotes(self):
        with tempfile.TemporaryDirectory() as td:
            items = [
                {"id": "a", "status": "new", "title": "A", "url": ""},
                {"id": "b", "status": "new", "title": "B", "url": ""},
                {"id": "c", "status": "new", "title": "C", "url": ""},
            ]
            apply_mod, out, _inbox, cand = self._setup(td, items)
            try:
                # 只有 a、b 有决策，c 未决
                common.atomic_write_json(out / "decisions_1.json", {"a": "strong", "b": "skip"})
                apply_mod.apply_tiers(sweep=False)
                st = self._statuses(cand)
                self.assertEqual(st["a"], "screened")
                self.assertEqual(st["b"], "skipped")
                self.assertEqual(st["c"], "new")  # 未决——保留 new 等下一轮

                # 兜底轮：无新分片，c 应降级为 edge/screened
                for f in out.glob("decisions*.json"):
                    f.unlink()
                apply_mod.apply_tiers(sweep=True)
                st = self._statuses(cand)
                self.assertEqual(st["c"], "screened")
                c = next(it for it in common.load_json(cand, {})["items"] if it["id"] == "c")
                self.assertEqual(c["tier"], "edge")
            finally:
                self._restore()

    def test_digest_marks_date_and_report_accumulates_across_passes(self):
        with tempfile.TemporaryDirectory() as td:
            items = [
                {"id": "a", "status": "screened", "tier": "strong", "title": "A", "url": "u", "tags_suggested": []},
                {"id": "b", "status": "screened", "tier": "strong", "title": "B", "url": "u", "tags_suggested": []},
            ]
            apply_mod, out, inbox, cand = self._setup(td, items, date="2026-07-02")
            try:
                # 第一轮只有 a 的 TLDR
                common.atomic_write_json(out / "tldr_1.json", {"a": {"tldr": "TA", "tags_suggested": []}})
                apply_mod.apply_digest()
                report = (inbox / "2026-07-02.md").read_text(encoding="utf-8")
                self.assertIn("TA", report)
                st = self._statuses(cand)
                self.assertEqual(st["a"], "digested")
                self.assertEqual(st["b"], "screened")  # 未写 TLDR，保留

                # 第二轮补上 b —— 日报应同时含 a、b（跨轮累计，不覆盖）
                for f in out.glob("tldr*.json"):
                    f.unlink()
                common.atomic_write_json(out / "tldr_1.json", {"b": {"tldr": "TB", "tags_suggested": []}})
                apply_mod.apply_digest()
                report = (inbox / "2026-07-02.md").read_text(encoding="utf-8")
                self.assertIn("TA", report)
                self.assertIn("TB", report)
                a = next(it for it in common.load_json(cand, {})["items"] if it["id"] == "a")
                self.assertEqual(a["digested_date"], "2026-07-02")
            finally:
                self._restore()


class StoreContractTest(unittest.TestCase):
    """SQLite 精读库：upsert 保留旧值、query 过滤、归档不丢数据。"""
    def setUp(self):
        import store
        self.mod = store
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "test.db"
        store.init_db(self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def test_upsert_preserves_fields_when_new_is_empty(self):
        self.mod.upsert({
            "id": "2606.00001", "title": "T", "status": "extended",
            "tags_suggested": ["domain/x"], "authors": ["A"], "citations": 5,
        }, self.db)
        # 再 upsert，新值部分字段为空 → 应保留旧值
        self.mod.upsert({
            "id": "2606.00001", "title": "T2", "status": "extended", "citations": 10,
        }, self.db)
        it = self.mod.get("2606.00001", self.db)
        self.assertEqual(it["title"], "T2")
        self.assertEqual(it["citations"], 10)
        self.assertEqual(it["tags_suggested"], ["domain/x"])
        self.assertEqual(it["authors"], ["A"])

    def test_query_filters_by_status(self):
        self.mod.upsert({"id": "a", "status": "extended"}, self.db)
        self.mod.upsert({"id": "b", "status": "skipped"}, self.db)
        self.mod.upsert({"id": "c", "status": "extended"}, self.db)
        ext = self.mod.query(status="extended", db_path=self.db)
        self.assertEqual({it["id"] for it in ext}, {"a", "c"})

    def test_count_by_status(self):
        self.mod.upsert({"id": "a", "status": "extended"}, self.db)
        self.mod.upsert({"id": "b", "status": "skipped"}, self.db)
        self.mod.upsert({"id": "c", "status": "extended"}, self.db)
        self.assertEqual(self.mod.count_by_status(self.db), {"extended": 2, "skipped": 1})

    def test_all_ids(self):
        self.mod.upsert({"id": "2606.00001", "status": "extended"}, self.db)
        self.mod.upsert({"id": "2606.00002", "status": "skipped"}, self.db)
        self.assertEqual(self.mod.all_ids(self.db), {"2606.00001", "2606.00002"})

    def test_unknown_fields_preserved_in_raw(self):
        self.mod.upsert({"id": "x", "status": "extended", "custom_field": "hello"}, self.db)
        it = self.mod.get("x", self.db)
        self.assertEqual(it.get("custom_field"), "hello")


if __name__ == "__main__":
    unittest.main()
