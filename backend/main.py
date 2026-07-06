#!/usr/bin/env python3
"""本地后端：给前端提供候选/状态/extend/统计，并托管静态前端。

启动：
  ../.venv/bin/python -m uvicorn main:app --port 8765
  （或用 ../run_backend.sh）
"""
import os
import re
import signal
import subprocess
import sys
import json
import threading
import datetime as dt
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

PIPE_DIR = Path(__file__).resolve().parents[1]
if str(PIPE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPE_DIR))

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from common import (
    AREA_LABEL,
    CANDIDATES,
    EXTEND_MODEL,
    OC_TIMEOUT,
    OUT,
    PAPERS,
    PROFILE,
    SCREEN_TLDR_MODEL,
    STATIC,
    TAXONOMY_REVIEW_MODEL,
    VAULT,
    atomic_write_text,
    candidate_defaults,
    derive_stage,
    dump_frontmatter,
    ensure_note_tags,
    load_candidates,
    load_json,
    parse_frontmatter,
    update_candidates,
    update_candidates_if_changed,
)
from taxonomy import active_tags, derive_area, load_taxonomy, normalize_tags
import store

@asynccontextmanager
async def _lifespan(app: FastAPI):
    # 启动后台扫描线程：Obsidian 里勾「深挖公式」→ 自动 append-extend
    threading.Thread(target=_scan_loop, daemon=True).start()
    yield


app = FastAPI(title="PaperRound", lifespan=_lifespan)

PROMPTS = PIPE_DIR / "prompts"
EXTEND_PROMPT_FILE = PROMPTS / "extend.txt"
INTUITION_PROMPT_FILE = PROMPTS / "intuition.txt"
EXTEND_APPEND_PROMPT_FILE = PROMPTS / "extend_append.txt"
EXTEND_LOG_DIR = OUT / "extend_logs"
EXTEND_PARTS_DIR = OUT / "extend_parts"
ID_FROM_URL_RE = re.compile(r"(\d{4}\.\d{4,5})")

# 直觉笔记里的 extend 触发框：读者在 Obsidian 勾上它 → 后台扫描线程自动补全公式级精读
DEEPEN_TRIGGER_RE = re.compile(r"-\s*\[[xX]\]\s*深挖公式")
# 尚未勾选的触发框（用于判断"这确实是一篇 intuition 笔记、有这个入口"）
DEEPEN_BOX_RE = re.compile(r"-\s*\[[ xX]\]\s*深挖公式")


def _kill_proc_tree(proc: subprocess.Popen) -> None:
    """杀整棵进程树。opencode 会派生子进程，只杀父进程会留孤儿继续烧 token。
    依赖 Popen 启动时 start_new_session=True（进程组 = pid）。"""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def note_stage(rel_path: str) -> str:
    """读精读笔记 frontmatter 里的 stage 字段（intuition / extend）。缺失返回 ""。"""
    p = VAULT / rel_path
    if not p.exists():
        return ""
    data, _ = parse_frontmatter(p.read_text(encoding="utf-8", errors="ignore"))
    return str((data or {}).get("stage") or "")

# AI taxonomy review：用强模型给候选标签出决策建议（不直接写回，交前端确认）
# 模型从 config model.taxonomy_review 读取（common.TAXONOMY_REVIEW_MODEL）；留空则禁用。
TAXONOMY_REVIEW_PROMPT_FILE = PROMPTS / "taxonomy_review.txt"
TAXONOMY_AI_TIMEOUT = 600


def render_urls_prompt(prompt_file: Path, urls: list[str]) -> str:
    """读模板文件，渲染 {{URLS}}。tags 由程序在 note 落地后直接写入，LLM 只负责正文。"""
    template = prompt_file.read_text(encoding="utf-8")
    return template.replace("{{URLS}}", "\n".join(urls))


def render_extend_prompt(urls: list[str]) -> str:
    return render_urls_prompt(EXTEND_PROMPT_FILE, urls)


def render_intuition_prompt(urls: list[str]) -> str:
    return render_urls_prompt(INTUITION_PROMPT_FILE, urls)


def render_extend_append_prompt(url: str, note_path: str, out_file: Path) -> str:
    """append-extend：读全文 + 读现有 intuition 笔记，只把重段落写到 out_file。"""
    template = EXTEND_APPEND_PROMPT_FILE.read_text(encoding="utf-8")
    return (template
            .replace("{{URL}}", url)
            .replace("{{NOTE_PATH}}", note_path)
            .replace("{{OUT_FILE}}", str(out_file)))


def _extend_log_path(picked: list[str], started: dt.datetime) -> Path:
    """为本次 extend 任务生成独立 log 文件路径。"""
    EXTEND_LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = started.strftime("%Y%m%d-%H%M%S")
    head = (picked[0] if picked else "extend").replace("/", "_").replace(":", "_")
    suffix = f"+{len(picked) - 1}" if len(picked) > 1 else ""
    return EXTEND_LOG_DIR / f"{stamp}__{head}{suffix}.log"


def _set_extend_fields(ids: list[str], **fields) -> None:
    """把一组字段写回指定候选（线程安全，复用文件锁）。"""
    wanted = set(ids)

    def mutate(data: dict) -> bool:
        changed = False
        for it in data.get("items", []):
            if it.get("id") in wanted:
                for key, value in fields.items():
                    it[key] = value
                changed = True
        return changed

    try:
        update_candidates(mutate)
    except Exception:
        pass


def _finalize_extend(
    proc: subprocess.Popen,
    picked: list[str],
    log_path: Path,
    log_file,
) -> None:
    """监管线程：等待 opencode 退出（带超时），按结果把状态回写为 extended / failed。

    判定优先级：
      1. 超时被杀 → failed（timeout）
      2. 退出码非 0 → failed（exit code + log 末尾摘要）
      3. 退出码 0 但 Papers/ 里没出现对应笔记 → failed（未生成笔记）
      4. 否则 → extended（最终路径由 reconcile 对账补 note_path）
    """
    rel_log = str(log_path.relative_to(OUT))
    error = ""
    timed_out = False
    try:
        proc.wait(timeout=OC_TIMEOUT)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_proc_tree(proc)  # 杀整棵进程树，防 opencode 子进程变孤儿
    finally:
        try:
            log_file.close()
        except Exception:
            pass

    code = proc.returncode
    if timed_out:
        error = f"扩写超时（>{OC_TIMEOUT}s），进程已被终止"
    elif code not in (0, None):
        error = f"opencode 退出码 {code}：{_log_tail(log_path)}"

    idx = papers_index()
    finished = dt.datetime.now().isoformat()

    def mutate(data: dict) -> bool:
        changed = False
        for it in data.get("items", []):
            if it.get("id") not in picked:
                continue
            if it.get("status") not in ("extending", "deepening"):
                continue  # 已被对账/其它流程改过，不覆盖
            it["extend_finished"] = finished
            note = idx.get(it.get("id"))
            if error:
                it["status"] = "failed"
                it["extend_error"] = error
            elif note:
                it["status"] = "extended"
                it["note_path"] = note
                it["stage"] = note_stage(note) or "extend"
                it["extend_error"] = ""
                # 把粗筛 tag 直接写入 note 的 YAML，不再让 LLM 生成
                try:
                    ensure_note_tags(VAULT / note, list(it.get("tags_suggested") or []))
                except Exception:
                    pass
            else:
                it["status"] = "failed"
                it["extend_error"] = f"扩写进程已结束但未生成笔记，请查看日志：{rel_log}"
            changed = True
        return changed

    try:
        update_candidates(mutate)
    except Exception:
        pass

    # 同步 extended/failed 项到 DB（精读库索引），供 Library/Dashboard 查询
    try:
        data = load_cand()
        for it in data.get("items", []):
            if it.get("id") in picked and it.get("status") in ("extended", "failed"):
                store.upsert(it)
    except Exception:
        pass

    with log_file_safe(log_path) as f:
        f.write(f"\n=== {finished} finalize picked={picked} code={code} timed_out={timed_out} error={error!r} ===\n")


def _log_tail(path: Path, limit: int = 400) -> str:
    """取 log 末尾片段（去掉 ANSI 控制符），用于错误摘要。"""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    text = re.sub(r"\x1b\[[0-9;]*m", "", text).strip()
    return text[-limit:]


@contextmanager
def log_file_safe(path: Path):
    f = open(path, "a", encoding="utf-8")
    try:
        yield f
    finally:
        f.close()


def _run_notegen_async(urls: list[str], picked: list[str], prompt: str, kind: str) -> str:
    """后台异步触发 opencode 生成笔记（extend 或 intuition 共用）；返回 log 相对路径。

    - 每次任务写独立 log 文件，便于按篇排查失败原因。
    - 启动监管线程 _finalize_extend：带 OC_TIMEOUT 超时；笔记落地后 status=extended、
      stage 从笔记 frontmatter 读（extend / intuition 都适用）。
    - stdin 接 /dev/null 防止 agent 挂起等待输入。
    - tag 落地后由监督线程/reconcile 直接把 tags_suggested 写入 YAML。
    """
    started = dt.datetime.now()
    log_path = _extend_log_path(picked, started)
    rel_log = str(log_path.relative_to(OUT))

    log = open(log_path, "a", encoding="utf-8")
    log.write(f"=== {started.isoformat()} {kind} {picked} ===\n")
    log.write("urls:\n" + "\n".join(urls) + "\n")
    log.write(f"model: {EXTEND_MODEL} · timeout: {OC_TIMEOUT}s\n\n")
    log.flush()

    _set_extend_fields(
        picked,
        extend_log=rel_log,
        extend_error="",
        extend_started=started.isoformat(),
        extend_finished="",
    )

    proc = subprocess.Popen(
        ["opencode", "run", prompt, "--dir", str(VAULT), "-m", EXTEND_MODEL],
        stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=str(VAULT),
        start_new_session=True,  # 独立进程组，超时可 os.killpg 杀整棵树
    )

    watcher = threading.Thread(
        target=_finalize_extend,
        args=(proc, picked, log_path, log),
        daemon=True,
    )
    watcher.start()
    return rel_log


def run_extend_async(urls: list[str], picked: list[str]) -> str:
    """整篇 extend（add-paper / 直接精读路径）：一次前向读全文写完整九段。"""
    return _run_notegen_async(urls, picked, render_extend_prompt(urls), "extend")


def run_deepen_async(urls: list[str], picked: list[str]) -> str:
    """直觉层：读全文写轻量直觉笔记（stage=intuition）。"""
    return _run_notegen_async(urls, picked, render_intuition_prompt(urls), "intuition")


# ---------- append-extend：intuition 笔记原地续写成完整九段 ----------
def _splice_extend(note_rel: str, out_file: Path) -> bool:
    """把 opencode 写到 out_file 的重段落续接到现有 intuition 笔记末尾，翻 stage=extend。

    程序做确定性文件手术：不改动 intuition 已有内容，只在末尾追加 + 翻 frontmatter stage。
    返回 True 表示成功拼接。
    """
    note_abs = VAULT / note_rel
    if not note_abs.exists() or not out_file.exists():
        return False
    part = out_file.read_text(encoding="utf-8", errors="ignore").strip()
    if len(part) < 80:  # 重段落过短，视为生成失败，不动原笔记
        return False
    text = note_abs.read_text(encoding="utf-8", errors="ignore")
    data, body = parse_frontmatter(text)
    appended = body.rstrip() + "\n\n---\n\n" + part + "\n"
    if data is None:
        atomic_write_text(note_abs, appended, encoding="utf-8")
    else:
        data["stage"] = "extend"
        atomic_write_text(note_abs, dump_frontmatter(data, appended), encoding="utf-8")
    return True


def _finalize_append(proc, aid: str, note_rel: str, out_file: Path, log_path: Path, log_file) -> None:
    """append-extend 监管线程：等 opencode 退出后拼接重段落，回写 extended / failed。"""
    timed_out = False
    try:
        proc.wait(timeout=OC_TIMEOUT)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_proc_tree(proc)  # 杀整棵进程树，防 opencode 子进程变孤儿
    finally:
        try:
            log_file.close()
        except Exception:
            pass

    code = proc.returncode
    error = ""
    spliced = False
    if timed_out:
        error = f"append-extend 超时（>{OC_TIMEOUT}s），进程已被终止"
    elif code not in (0, None):
        error = f"opencode 退出码 {code}：{_log_tail(log_path)}"
    else:
        try:
            spliced = _splice_extend(note_rel, out_file)
        except Exception as exc:  # noqa: BLE001
            error = f"拼接重段落失败：{exc}"
        if not spliced and not error:
            error = "未生成有效重段落（out 为空或过短），原直觉笔记未改动"

    finished = dt.datetime.now().isoformat()

    def mutate(data: dict) -> bool:
        changed = False
        for it in data.get("items", []):
            if it.get("id") != aid or it.get("status") != "appending":
                continue
            it["extend_finished"] = finished
            if error:
                it["status"] = "failed"
                it["extend_error"] = error
            else:
                it["status"] = "extended"
                it["stage"] = "extend"
                it["extend_error"] = ""
                try:
                    ensure_note_tags(VAULT / note_rel, list(it.get("tags_suggested") or []))
                except Exception:
                    pass
            changed = True
        return changed

    try:
        update_candidates(mutate)
    except Exception:
        pass
    with log_file_safe(log_path) as f:
        f.write(f"\n=== {finished} finalize-append aid={aid} code={code} spliced={spliced} error={error!r} ===\n")


def run_append_extend_async(aid: str, url: str, note_rel: str) -> str:
    """后台异步：读全文 + 现有 intuition 笔记 → 只产重段落 → 程序拼接进原笔记。"""
    started = dt.datetime.now()
    EXTEND_PARTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = EXTEND_PARTS_DIR / f"{aid}.md"
    if out_file.exists():
        try:
            out_file.unlink()
        except Exception:
            pass
    prompt = render_extend_append_prompt(url, note_rel, out_file)
    log_path = _extend_log_path([aid], started)
    rel_log = str(log_path.relative_to(OUT))

    log = open(log_path, "a", encoding="utf-8")
    log.write(f"=== {started.isoformat()} extend-append {aid} ===\n")
    log.write(f"url: {url}\nnote: {note_rel}\nout: {out_file}\n")
    log.write(f"model: {EXTEND_MODEL} · timeout: {OC_TIMEOUT}s\n\n")
    log.flush()

    _set_extend_fields(
        [aid],
        extend_log=rel_log,
        extend_error="",
        extend_started=started.isoformat(),
        extend_finished="",
    )

    proc = subprocess.Popen(
        ["opencode", "run", prompt, "--dir", str(VAULT), "-m", EXTEND_MODEL],
        stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=str(VAULT),
        start_new_session=True,  # 独立进程组，超时可 os.killpg 杀整棵树
    )
    watcher = threading.Thread(
        target=_finalize_append,
        args=(proc, aid, note_rel, out_file, log_path, log),
        daemon=True,
    )
    watcher.start()
    return rel_log


# ---------- 后台扫描：Obsidian 里勾选「深挖公式」→ 自动 append-extend ----------
def scan_deepen_triggers() -> int:
    """扫 Papers/** 找"stage=intuition 且已勾选深挖公式框"的笔记，触发 append-extend。

    这是"在 Obsidian 内触发 extend"的实现：读者读完直觉笔记、勾一下复选框即可，
    无需回前端。触发条件要求候选 status 不在 {extending, appending, failed}，避免重复触发 /
    失败后死循环（失败需人工重试）。用独立的 appending 状态而非 extending，是因为 intuition
    笔记此刻已在磁盘上，若复用 extending 会被 reconcile 误判为"extend 已完成"而抢标。
    """
    if not PAPERS.exists():
        return 0
    hits: list[tuple[str, str]] = []  # (aid, note_rel)
    for p in PAPERS.rglob("*.md"):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if "深挖公式" not in text or not DEEPEN_TRIGGER_RE.search(text):
            continue
        data, _ = parse_frontmatter(text)
        if str((data or {}).get("stage") or "") != "intuition":
            continue
        m = ID_FROM_URL_RE.search(p.name)
        if m:
            hits.append((m.group(1), str(p.relative_to(VAULT))))
    if not hits:
        return 0

    picked: list[tuple[str, str, str]] = []  # (aid, url, note_rel)
    # 预取 DB 中归档的条目，供 mutate 里找不到时回注入 candidates.json
    archived_map: dict[str, dict] = {}
    try:
        for it in store.query():
            archived_map[it.get("id", "")] = it
    except Exception:
        pass

    def mutate(data: dict) -> list:
        by_id = {it.get("id"): it for it in data.get("items", [])}
        for aid, note_rel in hits:
            it = by_id.get(aid)
            if not it:
                # 归档后不在 candidates.json：从 DB 取回注入，避免深挖公式失效
                it = archived_map.get(aid)
                if not it:
                    continue
                data["items"].append(it)
                by_id[aid] = it
            if it.get("status") in ("extending", "appending", "failed"):
                continue
            it["status"] = "appending"
            it["extend_error"] = ""
            it["extend_finished"] = ""
            url = it.get("url") or f"https://arxiv.org/abs/{aid}"
            picked.append((aid, url, note_rel))
        return picked

    got = update_candidates(mutate)
    for aid, url, note_rel in got:
        run_append_extend_async(aid, url, note_rel)
    return len(got)


def _scan_loop(interval: int = 45) -> None:
    import time

    while True:
        time.sleep(interval)
        try:
            n = scan_deepen_triggers()
            if n:
                print(f"[scan] 检测到勾选，触发 {n} 篇 append-extend")
        except Exception as exc:  # noqa: BLE001
            print(f"[scan] 扫描出错：{exc}", file=sys.stderr)


# ---------- 手动添加：先 TLDR 再 extend ----------
def render_tldr_one_prompt(aid: str) -> str:
    """读 prompts/tldr_one.txt 模板，渲染单篇 TLDR 的占位符（含 {{ID}}）。"""
    template = (PROMPTS / "tldr_one.txt").read_text(encoding="utf-8")
    try:
        pipe_rel = PIPE_DIR.relative_to(VAULT)
    except ValueError:
        pipe_rel = PIPE_DIR
    return (template
            .replace("{{VAULT}}", str(VAULT))
            .replace("{{PIPE}}", str(pipe_rel))
            .replace("{{CANDIDATES_JSON}}", str(CANDIDATES))
            .replace("{{PROFILE_MD}}", str(PROFILE))
            .replace("{{OUT_DIR}}", str(OUT))
            .replace("{{ID}}", aid))


def _merge_tldr_one(aid: str) -> bool:
    """把 out/tldr_manual_<aid>.json 合并回 candidates.json 该条目，置 status=digested。"""
    tldr_path = OUT / f"tldr_manual_{aid}.json"
    if not tldr_path.exists():
        return False
    try:
        blob = json.loads(tldr_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    entry = blob.get(aid) if isinstance(blob, dict) else None
    if not isinstance(entry, dict):
        return False
    normalized = normalize_tags(entry.get("tags_suggested", []))

    def mutate(data: dict) -> bool:
        for it in data.get("items", []):
            if it.get("id") != aid:
                continue
            it["tldr"] = entry.get("tldr", "") or it.get("tldr", "")
            it["reason"] = entry.get("reason", "") or it.get("reason", "")
            it["tags_suggested"] = normalized.tags or it.get("tags_suggested", [])
            if normalized.candidates:
                it["tag_candidates"] = normalized.candidates
            it["area"] = derive_area(normalized.tags, entry.get("area", ""))
            it["status"] = "digested"
            return True
        return False

    update_candidates(mutate)
    return True


def _tldr_then_extend(aid: str, url: str, log_path: Path) -> None:
    """手动添加的后台串联：单篇 TLDR → 合并回 candidates → extend。

    - TLDR 阶段：opencode run tldr_one prompt，写 out/tldr_manual_<aid>.json。
    - 合并：_merge_tldr_one 把 tldr/reason/tags_suggested/area 写回 candidates，status=digested。
    - extend 阶段：status=extending，调 run_extend_async（它有自己的监管线程收尾）。
    - TLDR 失败不阻断 extend：tldr 留空，直接转 extending 继续精读。
    """
    started = dt.datetime.now().isoformat()
    log = open(log_path, "a", encoding="utf-8")
    try:
        log.write(f"=== {started} tldr_one aid={aid} ===\n")
        log.write(f"model: {SCREEN_TLDR_MODEL} · timeout: {OC_TIMEOUT}s\n\n")
        log.flush()
        prompt = render_tldr_one_prompt(aid)
        try:
            # Popen + start_new_session，超时走 _kill_proc_tree 杀整棵进程树
            # （subprocess.run(timeout=) 只杀直接子进程，opencode 的孙进程会变孤儿）
            proc = subprocess.Popen(
                ["opencode", "run", prompt, "--dir", str(VAULT), "-m", SCREEN_TLDR_MODEL],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=str(VAULT),
                start_new_session=True, text=True,
            )
            proc.wait(timeout=OC_TIMEOUT)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            _kill_proc_tree(proc)
            code = -1
            log.write(f"\n[warn] TLDR 超时（>{OC_TIMEOUT}s），跳过 TLDR 直接进入 extend\n")
    finally:
        try:
            log.close()
        except Exception:
            pass

    merged = _merge_tldr_one(aid)
    if not merged:
        with log_file_safe(log_path) as f:
            f.write(f"\n[warn] 未合并到 TLDR（opencode 未产出 tldr_manual_{aid}.json，code={code}），tldr 留空继续 extend\n")

    # 转入 extend（无论 TLDR 是否成功，精读是主目的）
    def to_extending(data: dict) -> bool:
        for it in data.get("items", []):
            if it.get("id") == aid:
                it["status"] = "extending"
                it["extend_error"] = ""
                it["extend_finished"] = ""
                return True
        return False

    update_candidates(to_extending)
    run_extend_async([url], [aid])


def run_tldr_then_extend_async(aid: str, url: str) -> str:
    """后台异步：先跑单篇 TLDR，再触发 extend。返回本次 log 相对路径。"""
    started = dt.datetime.now()
    log_path = _extend_log_path([aid], started)
    rel_log = str(log_path.relative_to(OUT))
    _set_extend_fields(
        [aid],
        extend_log=rel_log,
        extend_error="",
        extend_started=started.isoformat(),
        extend_finished="",
    )
    t = threading.Thread(target=_tldr_then_extend, args=(aid, url, log_path), daemon=True)
    t.start()
    return rel_log


# ---------- candidates 读写 ----------
def load_cand() -> dict:
    return load_candidates()

def papers_index() -> dict:
    """Papers/ 里已落库 arxiv id → 相对 vault 的笔记路径。"""
    idx = {}
    if PAPERS.exists():
        for p in PAPERS.rglob("*.md"):
            m = ID_RE.search(p.name)
            if m:
                idx[m.group(1)] = str(p.relative_to(VAULT))
    return idx


def reconcile(data: dict) -> bool:
    """对账：
    - extending/failed 的候选若已在 Papers/ 出现对应笔记 → 翻成 extended 并记录 note_path。
    - extended 的候选若 note_path 为空或指向已不存在的文件（文件夹重组/移动后常见），
      用 papers_index 重建到正确路径，避免前端「在 Obsidian 打开」死链。
    """
    idx = papers_index()
    changed = False
    for it in data["items"]:
        aid = it.get("id")
        if aid not in idx:
            continue
        cur_path = it.get("note_path") or ""
        correct_path = idx[aid]
        if it.get("status") in ("extending", "deepening", "failed"):
            it["status"] = "extended"
            it["note_path"] = correct_path
            it["stage"] = note_stage(correct_path) or "extend"
            it["extend_error"] = ""
            try:
                ensure_note_tags(VAULT / correct_path, list(it.get("tags_suggested") or []))
            except Exception:
                pass
            changed = True
        elif it.get("status") == "extended":
            # note_path 为空，或指向已不存在的文件 → 重建到 papers_index 给的真实路径
            if not cur_path or not (VAULT / cur_path).exists():
                if cur_path != correct_path:
                    it["note_path"] = correct_path
                    changed = True
                try:
                    ensure_note_tags(VAULT / correct_path, list(it.get("tags_suggested") or []))
                except Exception:
                    pass
            # stage 以笔记 frontmatter 为准（intuition/extend），保持前端深度维度准确
            st = note_stage(correct_path)
            if st and it.get("stage") != st:
                it["stage"] = st
                changed = True
    return changed


def load_reconciled_candidates() -> dict:
    update_candidates_if_changed(lambda data: reconcile(data))
    return load_cand()


def load_library_items() -> list[dict]:
    """精读库视图数据源 = candidates.json 活跃项 + DB 归档项（extended/extending/skipped）。

    candidates.json 只留活跃（new/screened/digested），DB 归档已精读/已忽略。
    Library/Dashboard 需要全量，故合并。去重以 candidates.json 为准（更新鲜）。
    """
    active = load_cand().get("items", [])
    active_ids = {it.get("id") for it in active}
    archived = store.query()
    return active + [it for it in archived if it.get("id") not in active_ids]


READ_RE = re.compile(r"-\s*\[([ xX])\]\s*已精读")


def note_read_status(rel_path: str):
    """读取精读笔记里的「已精读」复选框：True=已勾，False=未勾，None=无此行/文件缺失。"""
    p = VAULT / rel_path
    if not p.exists():
        return None
    m = READ_RE.search(p.read_text(encoding="utf-8", errors="ignore"))
    if not m:
        return None
    return m.group(1).lower() == "x"


# ---------- API ----------
@app.get("/api/candidates")
def get_candidates():
    """返回候选（前端 Triage + Library 用）。

    candidates.json 存活跃项（new/screened/digested），DB 归档 extended/skipped。
    合并两者返回全量，前端按 view 自行过滤。顺带对账 extending→extended。
    """
    data = load_reconciled_candidates()
    active_ids = {it.get("id") for it in data["items"]}
    archived = store.query()
    # 合并：活跃项 + DB 中不在活跃的归档项
    data["items"] = data["items"] + [it for it in archived if it.get("id") not in active_ids]
    for it in data["items"]:
        if it.get("status") == "extended" and it.get("note_path"):
            it["read"] = note_read_status(it["note_path"])
    data["vault"] = VAULT.name
    return data


class StatusBody(BaseModel):
    status: str


# set_status 允许的状态白名单（前端手动改 status 用，不含 in-flight 的 extending/appending/deepening）
_ALLOWED_STATUSES = {"new", "screened", "digested", "skipped", "extended", "failed", "ignored"}


@app.post("/api/candidates/{cid}/status")
def set_status(cid: str, body: StatusBody):
    if body.status not in _ALLOWED_STATUSES:
        raise HTTPException(400, f"invalid status: {body.status}（允许: {sorted(_ALLOWED_STATUSES)}）")
    def mutate(data: dict) -> bool:
        for it in data["items"]:
            if it["id"] == cid:
                it["status"] = body.status
                return True
        return False

    if update_candidates(mutate):
        return {"ok": True, "id": cid, "status": body.status}
    raise HTTPException(404, "candidate not found")


class ExtendBody(BaseModel):
    ids: list[str]


@app.get("/api/config")
def frontend_config():
    """Frontend-facing stable config。"""
    tax = load_taxonomy()
    dom_values = (tax.get("dimensions", {}).get("domain", {}) or {}).get("values", {}) or {}
    domain_label = {k: (v or {}).get("label", k) for k, v in dom_values.items()}
    return {"area_label": AREA_LABEL, "domain_label": domain_label}


@app.post("/api/extend")
def extend(body: ExtendBody):
    """把选中的候选标记 extending，后台异步调用 opencode /extend。"""
    def mutate(data: dict) -> tuple[list[str], list[str]]:
        urls, picked = [], []
        wanted = set(body.ids)
        for it in data["items"]:
            if it["id"] in wanted and it.get("status") not in ("extending", "deepening", "appending"):
                it["status"] = "extending"
                it["extend_error"] = ""
                it["extend_finished"] = ""
                urls.append(it["url"])
                picked.append(it["id"])
        return urls, picked

    urls, picked = update_candidates(mutate)
    if not urls:
        raise HTTPException(400, "no matching candidates（可能已在处理中）")

    rel_log = run_extend_async(urls, picked)
    return {"ok": True, "extending": picked, "log": rel_log}


@app.post("/api/deepen")
def deepen(body: ExtendBody):
    """把选中的候选标记 in-flight，后台异步生成【直觉层】笔记（stage=intuition）。

    这是"读 TLDR 觉得有意思 → 先读核心直觉/心智模型"的入口，比直接 extend 负担小。
    读完直觉若想深挖，在 Obsidian 里勾「深挖公式」框即可自动升级（见 scan_deepen_triggers）。
    """
    def mutate(data: dict) -> tuple[list[str], list[str]]:
        urls, picked = [], []
        wanted = set(body.ids)
        for it in data["items"]:
            if it["id"] in wanted and it.get("status") not in ("extending", "deepening", "appending", "extended"):
                it["status"] = "deepening"
                it["extend_error"] = ""
                it["extend_finished"] = ""
                urls.append(it["url"])
                picked.append(it["id"])
        return urls, picked

    urls, picked = update_candidates(mutate)
    if not urls:
        raise HTTPException(400, "no matching candidates (可能已在处理或已入库)")

    rel_log = run_deepen_async(urls, picked)
    return {"ok": True, "deepening": picked, "log": rel_log}


@app.post("/api/candidates/{cid}/extend-append")
def extend_append(cid: str):
    """手动触发 append-extend（把某篇 intuition 笔记原地续写成完整九段）。

    Obsidian 内勾「深挖公式」框会由后台扫描自动触发；这个端点用于前端按钮 / 测试。
    """
    item = next((it for it in load_cand()["items"] if it.get("id") == cid), None)
    if item is None:
        raise HTTPException(404, "candidate not found")
    note_rel = item.get("note_path") or ""
    if not note_rel or note_stage(note_rel) != "intuition":
        raise HTTPException(400, "该候选没有 intuition 笔记，无法 append-extend")
    if item.get("status") in ("extending", "appending"):
        raise HTTPException(409, "正在处理中")

    def mutate(data: dict) -> bool:
        for it in data["items"]:
            if it["id"] == cid:
                it["status"] = "appending"
                it["extend_error"] = ""
                it["extend_finished"] = ""
                return True
        return False

    update_candidates(mutate)
    url = item.get("url") or f"https://arxiv.org/abs/{cid}"
    rel_log = run_append_extend_async(cid, url, note_rel)
    return {"ok": True, "id": cid, "log": rel_log}


@app.get("/api/candidates/{cid}/extend-log")
def extend_log(cid: str):
    """返回某篇候选的扩写日志（用于排查失败原因）。"""
    item = next((it for it in load_cand()["items"] if it.get("id") == cid), None)
    if item is None:
        raise HTTPException(404, "candidate not found")
    rel = item.get("extend_log") or ""
    if not rel:
        raise HTTPException(404, "该论文没有扩写日志（可能尚未触发扩写）")
    path = (OUT / rel).resolve()
    # 防目录穿越：必须落在 extend_logs 下
    try:
        path.relative_to(EXTEND_LOG_DIR.resolve())
    except ValueError:
        raise HTTPException(400, "非法日志路径")
    if not path.exists():
        raise HTTPException(404, "日志文件不存在或已被清理")
    text = path.read_text(encoding="utf-8", errors="ignore")
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)  # 去掉 ANSI 颜色码
    return {
        "ok": True,
        "id": cid,
        "log": rel,
        "status": item.get("status", ""),
        "error": item.get("extend_error", ""),
        "started": item.get("extend_started", ""),
        "finished": item.get("extend_finished", ""),
        "content": text,
    }


ID_RE = re.compile(r"(\d{4}\.\d{4,5})")
TAG_RE = re.compile(r"tags:\s*\[([^\]]*)\]")
TAG_BLOCK_RE = re.compile(r"tags:\s*\n((?:\s*-\s*.+\n)+)")


class AddBody(BaseModel):
    query: str  # arxiv id 或 abs url


@app.post("/api/candidates/add")
def add_candidate(body: AddBody):
    """手动添加一篇论文：抓 arxiv 元数据 → 先写 TLDR → 再触发 opencode 精读。

    流程：抓元数据 → candidates.json(tier=strong, status=screened)
    → 后台单篇 TLDR(status=digested) → extend(status=extending→extended)。
    与每日管线一致地走 TLDR，只是跳过批量筛选（用户主动添加即视为 strong）。
    """
    from sources import arxiv_source

    raw = (body.query or "").strip()
    aid = ID_RE.search(raw)
    if not aid:
        raise HTTPException(400, "无法从输入解析 arxiv id（请给 abs 链接或 2509.12345 形式）")
    aid = aid.group(1)

    # 已落库？
    if aid in papers_index():
        raise HTTPException(409, f"{aid} 已在 Papers/ 中精读入库")

    existing = next((it for it in load_cand()["items"] if it.get("id") == aid), None)
    if existing and existing.get("status") in ("screened", "digested", "extending", "deepening", "appending", "extended"):
        return {"ok": True, "id": aid, "already": True, "status": existing.get("status")}

    item = arxiv_source.fetch_one(raw)
    if not item:
        raise HTTPException(502, f"抓取 {aid} 元数据失败（arxiv 无此论文或网络问题）")

    today = dt.date.today().isoformat()
    candidate_defaults(item, today)
    item["tier"] = "strong"
    item["status"] = "screened"   # 先进入 screened，让 TLDR 环节能挑到
    item["found_via"] = "manual"

    def mutate(data: dict) -> None:
        data.setdefault("items", [])
        if not data.get("date"):
            data["date"] = today
        # 若候选已存在，重置为 screened 重新走 TLDR；否则追加
        for it in data["items"]:
            if it.get("id") == aid:
                it["status"] = "screened"
                it["tier"] = it.get("tier") or "strong"
                it["tldr"] = ""
                it["reason"] = ""
                it["extend_error"] = ""
                it["extend_finished"] = ""
                return
        data["items"].append(item)

    update_candidates(mutate)
    run_tldr_then_extend_async(aid, item["url"])
    return {"ok": True, "id": aid, "title": item["title"], "status": "screened"}


# ---------- taxonomy 审核 ----------
TAXONOMY_REVIEW_JSON = OUT / "taxonomy_review.json"


@app.get("/api/taxonomy/review")
def taxonomy_review():
    """返回 review_taxonomy.py 产出的候选队列（含建议目标 + 决策模板）。"""
    data = load_json(TAXONOMY_REVIEW_JSON, {"items": [], "updated": "", "queue_size": 0})
    return data


def _render_taxonomy_prompt(items: list[dict]) -> str:
    """渲染 AI 评审 prompt：注入 active tags 和待审候选（精简字段）。"""
    taxonomy = load_taxonomy()
    active = sorted(active_tags(taxonomy))
    # 建 id -> tldr 索引，给 examples 补上我们整理的 TLDR，帮模型判语义
    tldr_by_id = {}
    for it in load_cand().get("items", []):
        tldr = (it.get("tldr") or "").strip()
        if it.get("id") and tldr:
            tldr_by_id[it["id"]] = tldr
    # 给候选瘦身，只留对决策有用的字段，省 token
    slim = []
    for it in items:
        examples = []
        for e in (it.get("examples") or [])[:4]:
            ex = {"title": e.get("title", "")}
            tldr = tldr_by_id.get(e.get("id", ""))
            if tldr:
                ex["tldr"] = tldr[:300]  # 截断，控制 token
            examples.append(ex)
        slim.append({
            "key": it.get("key"),
            "candidate_tag": it.get("candidate_tag"),
            "dimension": it.get("dimension"),
            "count": it.get("count"),
            "source_tags": it.get("source_tags", []),
            "suggested_targets": [s.get("tag") for s in (it.get("suggested_targets") or [])],
            "examples": examples,
        })
    template = TAXONOMY_REVIEW_PROMPT_FILE.read_text(encoding="utf-8")
    from decisions_log import render_for_prompt as render_prior_decisions
    return (
        template
        .replace("{{ACTIVE_TAGS}}", "\n".join(f"- {t}" for t in active))
        .replace("{{PRIOR_DECISIONS}}", render_prior_decisions())
        .replace("{{CANDIDATES}}", json.dumps(slim, ensure_ascii=False, indent=2))
    )


def _parse_ai_decisions(stdout: str) -> list[dict]:
    """从 opencode 输出里抠出 decisions JSON 数组（容忍 markdown 包裹/前后噪声）。"""
    text = re.sub(r"\x1b\[[0-9;]*m", "", stdout)  # 去 ANSI
    # 优先找 ```json ... ``` 代码块
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    blob = m.group(1) if m else None
    if blob is None:
        # 退而求其次：截取第一个 { 到最后一个 } 之间
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            blob = text[start:end + 1]
    if not blob:
        raise ValueError("模型输出里没有找到 JSON")
    obj = json.loads(blob)
    decisions = obj.get("decisions") if isinstance(obj, dict) else obj
    if not isinstance(decisions, list):
        raise ValueError("JSON 里没有 decisions 数组")
    return decisions


class AiReviewBody(BaseModel):
    keys: list[str] = []   # 留空 = 评审当前队列里展示的全部候选
    limit: int = 40        # 单次最多评审多少条，控制时延/token


@app.post("/api/taxonomy/ai-review")
def taxonomy_ai_review(body: AiReviewBody):
    """用强模型（opus）给待审标签候选出决策建议。

    只返回决策数组给前端预填，**不写回 taxonomy.yaml**——是否应用由用户在前端确认。
    """
    data = load_json(TAXONOMY_REVIEW_JSON, {"items": []})
    items = data.get("items", [])
    if body.keys:
        wanted = set(body.keys)
        items = [it for it in items if it.get("key") in wanted]
    if body.limit and body.limit > 0:
        items = items[: body.limit]
    if not items:
        raise HTTPException(400, "没有待审候选可供评审")
    if not TAXONOMY_REVIEW_MODEL:
        raise HTTPException(400, "未配置 AI 评审模型，请在 config.yaml 的 model.taxonomy_review 填写")

    prompt = _render_taxonomy_prompt(items)
    log_dir = OUT / "taxonomy_ai_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = log_dir / f"{stamp}.log"

    try:
        # 用 Popen + start_new_session，超时时 os.killpg 杀整棵树
        # （subprocess.run(timeout=) 只杀直接子进程，opencode 的孙进程会变孤儿）
        proc = subprocess.Popen(
            ["opencode", "run", prompt, "--dir", str(VAULT), "-m", TAXONOMY_REVIEW_MODEL],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(VAULT), start_new_session=True, text=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=TAXONOMY_AI_TIMEOUT)
        except subprocess.TimeoutExpired:
            _kill_proc_tree(proc)
            raise HTTPException(504, f"AI 评审超时（>{TAXONOMY_AI_TIMEOUT}s）")
        proc_stdout, proc_stderr = stdout, stderr
        proc_rc = proc.returncode
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"AI 评审启动失败：{e}")

    raw = (proc_stdout or "") + "\n----- stderr -----\n" + (proc_stderr or "")
    log_path.write_text(raw, encoding="utf-8")

    if proc_rc != 0:
        raise HTTPException(502, f"opencode 退出码 {proc_rc}，详见 {log_path.name}")

    try:
        decisions = _parse_ai_decisions(proc_stdout or "")
    except Exception as exc:
        raise HTTPException(502, f"解析模型输出失败：{exc}（详见 {log_path.name}）")

    # 只保留 key 在本次候选里的决策，避免模型乱编 key
    valid_keys = {it.get("key") for it in items}
    decisions = [d for d in decisions if isinstance(d, dict) and d.get("key") in valid_keys]

    # 一致性修正：若 decision=create 但 target_tags 全是已有 active 标签，
    # 说明模型本意是归并，纠正为 alias，避免误新建。
    active = active_tags(load_taxonomy())
    for d in decisions:
        tgts = [t for t in (d.get("target_tags") or []) if t]
        if d.get("decision") == "create" and tgts and all(t in active for t in tgts):
            d["decision"] = "alias" if len(tgts) == 1 else "compose"
            d["auto_fixed"] = True

    return {
        "ok": True,
        "reviewed": len(items),
        "decisions": decisions,
        "log": f"taxonomy_ai_logs/{log_path.name}",
    }


class TaxonomyDecision(BaseModel):
    key: str
    decision: str  # alias | compose | create | reject
    target_tags: list[str] = []
    source_tags: list[str] = []
    dimension: str = ""
    name: str = ""
    candidate_tag: str = ""
    reason: str = ""


class TaxonomyDecideBody(BaseModel):
    decisions: list[TaxonomyDecision]


@app.post("/api/taxonomy/decide")
def taxonomy_decide(body: TaxonomyDecideBody):
    """应用一批 taxonomy 决策，写回 taxonomy.yaml/legacy_map/rejected，并刷新队列。

    成功应用的条目会追加到 out/taxonomy_decisions_log.jsonl，
    作为下次 AI 评审的 few-shot 历史。
    """
    from taxonomy_edit import apply_decisions
    from decisions_log import append_entries

    decisions = [d.model_dump() for d in body.decisions]
    if not decisions:
        raise HTTPException(400, "no decisions")
    result = apply_decisions(decisions)

    # 把已成功 apply 的决策写入历史日志（with 原始字段，含 reason）
    applied_keys = {r.get("key") for r in result.get("results", []) if r.get("applied")}
    if applied_keys:
        try:
            append_entries(d for d in decisions if d.get("key") in applied_keys)
        except Exception as exc:
            # 写日志失败不影响主流程，仅打印
            print(f"[warn] decisions_log append failed: {exc}", file=sys.stderr)

    # 重新生成 review 报告，让前端拿到最新队列
    try:
        subprocess.run(
            [sys.executable, str(PIPE_DIR / "review_taxonomy.py")],
            cwd=str(PIPE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=60,
        )
    except Exception:
        pass
    return result





def paper_tags(text: str) -> list[str]:
    m = TAG_RE.search(text)
    if m:
        return [t.strip().strip('"\'') for t in m.group(1).split(",") if t.strip()]
    m = TAG_BLOCK_RE.search(text)
    if m:
        return [ln.split("-", 1)[1].strip().strip('"\'')
                for ln in m.group(1).splitlines() if "-" in ln]
    return []


@app.get("/api/stats")
def stats():
    """Dashboard 统计：精读库规模 + 候选今日分布。"""
    by_folder = Counter()
    domains, tasks, approaches, properties, artifacts = Counter(), Counter(), Counter(), Counter(), Counter()
    total = 0
    recent = 0
    weekago = (dt.date.today() - dt.timedelta(days=7)).isoformat()
    taxonomy = load_taxonomy()
    if PAPERS.exists():
        for p in PAPERS.rglob("*.md"):
            total += 1
            by_folder[p.parent.name] += 1
            txt = p.read_text(encoding="utf-8", errors="ignore")
            normalized = normalize_tags(paper_tags(txt), taxonomy)
            for t in normalized.tags:
                if t.startswith("domain/"):
                    domains[t] += 1
                elif t.startswith("task/"):
                    tasks[t] += 1
                elif t.startswith("approach/"):
                    approaches[t] += 1
                elif t.startswith("property/"):
                    properties[t] += 1
                elif t.startswith("artifact/"):
                    artifacts[t] += 1
            mc = re.search(r"created:\s*([\d-]+)", txt)
            if mc and mc.group(1) >= weekago:
                recent += 1

    data = load_reconciled_candidates()
    all_items = load_library_items()
    cand_status = Counter(it.get("status", "") for it in all_items)
    cand_tier = Counter(it.get("tier", "") for it in all_items if it.get("tier"))

    # stage 分布（阅读深度一等维度）：只统计"可见库"里的候选
    _VISIBLE = ("digested", "screened", "extending", "deepening", "appending", "extended")
    by_stage = Counter()
    cited = 0
    for it in all_items:
        if it.get("status") not in _VISIBLE:
            continue
        by_stage[derive_stage(it) or "raw"] += 1
        if (it.get("citations") or 0) > 0:
            cited += 1

    return {
        "papers_total": total,
        "papers_recent7d": recent,
        "by_stage": {k: by_stage.get(k, 0) for k in ("raw", "tldr", "intuition", "extend")},
        "cited_count": cited,
        "by_folder": dict(by_folder.most_common()),
        "by_domain": dict(domains.most_common()),
        "top_tasks": dict(tasks.most_common(15)),
        "top_approaches": dict(approaches.most_common(12)),
        "top_properties": dict(properties.most_common(15)),
        "top_artifacts": dict(artifacts.most_common(12)),
        "top_methods": dict(approaches.most_common(12)),
        "top_topics": dict(properties.most_common(15)),
        "by_area": dict(domains.most_common()),
        "candidates_date": data.get("date", ""),
        "candidates_status": dict(cand_status),
        "candidates_tier": dict(cand_tier),
    }


@app.get("/api/calendar")
def calendar():
    """按天统计可见论文数（candidates 的 date_added）+ Inbox 报告日期，给前端日历用。"""
    all_items = load_library_items()
    cand_days = Counter()
    for it in all_items:
        if it.get("status") in ("digested", "screened", "extending", "deepening", "appending", "extended"):
            d = it.get("date_added")
            if d:
                cand_days[d] += 1
    reports = {}
    inbox = VAULT / "Inbox"
    if inbox.exists():
        for p in inbox.glob("*.md"):
            m = re.match(r"(\d{4}-\d{2}-\d{2})", p.stem)
            if m:
                reports[m.group(1)] = str(p.relative_to(VAULT))
    days = {}
    for d in set(cand_days) | set(reports):
        days[d] = {
            "count": cand_days.get(d, 0),
            "has_candidates": d in cand_days,
            "report": reports.get(d),
        }
    return {"days": days, "vault": VAULT.name, "candidates_date": load_cand().get("date", "")}


# ---------- 静态前端 ----------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
