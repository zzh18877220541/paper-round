#!/usr/bin/env python3
"""从权威源拉取顶会论文完整列表 → state/conf_queue.json。

数据源（按会议类型分流）：
  - ICLR：本地 JSON（从 OpenReview API 预抓，因 API 现被 Cloudflare Turnstile 拦）
           数据文件：state/iclr{year}_papers.json
  - CVPR/ECCV/ICCV/WACV：爬 CVF openaccess HTML
  - ICML：PMLR proceedings（暂未实现，等数据发布）

arxiv id 补全：S2 标题搜索（跨源去重关键）。
会议范围从 profile.md 的「在追顶会」段落解析。

增量运行：已有 conf_queue.json 的会议只追加新论文，不重复。

用法：
  python3 fetch_conf.py                  # 拉取 profile 里所有会议
  python3 fetch_conf.py --conf CVPR-2026 # 只拉指定会议
  python3 fetch_conf.py --dry-run        # 只打印不写文件
  python3 fetch_conf.py --no-arxiv       # 跳过 S2 补 arxiv id（快速建队列）
"""
import argparse
import re
import sys
import time

import requests

from common import PROFILE, STATE, atomic_write_json, load_json, source_config, stable_id

QUEUE_FILE = STATE / "conf_queue.json"

S2_SEARCH = "https://api.semanticscholar.org/graph/v1/paper/search"
CVF_BASE = "https://openaccess.thecvf.com"
CONF_CFG = source_config("conference")
S2_RATE = float(CONF_CFG.get("s2_rate", 1.2))

CVF_CONFS = set(CONF_CFG.get("cvf_confs") or ["CVPR", "ECCV", "ICCV", "WACV"])

# CVF：<dt class="ptitle"><br><a href="/content/...html">Title</a>
CVF_ITEM_RE = re.compile(
    r'<dt[^>]*class=["\']ptitle["\'][^>]*>\s*(?:<br>)?\s*<a[^>]*href="(/content/[^"]+\.html)"[^>]*>(.*?)</a>',
    re.DOTALL,
)


def cvf_id_for_href(href: str) -> str:
    return stable_id("cvf", href, length=10)


def parse_profile_confs() -> list[tuple[str, int]]:
    """从 profile.md 的「在追顶会」段落解析 (conf_name, year) 列表。"""
    text = PROFILE.read_text(encoding="utf-8")
    m = re.search(r"##\s*在追顶会\s*\n((?:.+\n?)*?)(?=\n##|\Z)", text)
    if not m:
        return []
    out = []
    for line in m.group(1).splitlines():
        lm = re.match(r"-\s*([A-Z]+)\s+(\d{4})", line.strip())
        if lm:
            out.append((lm.group(1), int(lm.group(2))))
    return out


# ---- ICLR: 本地 JSON ----
def iclr_fetch(year: int) -> list[dict]:
    """从本地预抓的 OpenReview JSON 读取 ICLR 论文。

    文件格式（每篇）：{id, forum, title, authors, abstract, openreview_url, pdf_url, ...}
    """
    json_path = STATE / f"iclr{year}_papers.json"
    if not json_path.exists():
        print(f"  [iclr] 数据文件不存在: {json_path}", file=sys.stderr)
        print(f"  [iclr] OpenReview API 现被 Cloudflare 拦，需手动准备 JSON", file=sys.stderr)
        return []
    data = load_json(json_path, [])
    out = []
    for p in data:
        fid = p.get("forum") or p.get("id") or ""
        out.append({
            "id": f"or:{fid}" if fid else "",
            "title": (p.get("title") or "").strip(),
            "url": p.get("openreview_url") or f"https://openreview.net/forum?id={fid}",
            "abstract": (p.get("abstract") or "").strip(),
            "authors": p.get("authors") or [],
            "forum_id": fid,
            "source": "iclr",
        })
    return out


# ---- CVF: 爬 HTML ----
def cvf_fetch(conf: str, year: int) -> list[dict]:
    """爬 CVF openaccess 列表页，返回 [{id, title, url, source}]。"""
    conf_year = f"{conf}{year}"
    try:
        r = requests.get(f"{CVF_BASE}/{conf_year}?day=all", timeout=30)
    except Exception as e:
        print(f"  [cvf] {conf_year} 请求失败: {e}", file=sys.stderr)
        return []
    if r.status_code == 404:
        print(f"  [cvf] {conf_year} 页面不存在（会议可能还没发布）", file=sys.stderr)
        return []
    if r.status_code != 200:
        print(f"  [cvf] {conf_year} HTTP {r.status_code}", file=sys.stderr)
        return []
    out = []
    for m in CVF_ITEM_RE.finditer(r.text):
        href = m.group(1)
        title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        title = " ".join(title.split())
        if not title:
            continue
        url = f"{CVF_BASE}/{href}"
        out.append({
            "id": cvf_id_for_href(href),
            "title": title,
            "url": url,
            "abstract": "",
            "authors": [],
            "source": "cvf",
        })
    return out


# ---- S2: 标题搜索补 arxiv id ----
def s2_title_to_arxiv(title: str) -> str:
    """用 S2 搜索按标题查 arxiv id，带简单相似度校验。"""
    if len(title) < 10:
        return ""
    try:
        r = requests.get(S2_SEARCH, params={
            "query": title[:200], "limit": 1,
            "fields": "externalIds,title",
        }, timeout=15)
    except Exception:
        return ""
    if r.status_code == 429:
        time.sleep(3)
        return ""
    if r.status_code != 200:
        return ""
    data = r.json().get("data", [])
    if not data:
        return ""
    got = (data[0].get("title") or "").lower()
    # 标题前 30 字符必须匹配，过滤误命中
    if title.lower()[:30] not in got and got[:30] not in title.lower():
        return ""
    return (data[0].get("externalIds") or {}).get("ArXiv") or ""


def enrich_arxiv(papers: list[dict]) -> int:
    """为没有 arxiv id 的论文补查 S2，返回成功补到的数量。"""
    need = [p for p in papers if not p.get("arxiv_id")]
    if not need:
        return 0
    print(f"  [s2] 为 {len(need)} 篇补查 arxiv id...")
    found = 0
    for i, p in enumerate(need):
        aid = s2_title_to_arxiv(p["title"])
        if aid:
            p["arxiv_id"] = aid
            p["url"] = f"https://arxiv.org/abs/{aid}"
            found += 1
        if (i + 1) % 50 == 0:
            print(f"    已补 {i+1}/{len(need)}（命中 {found}）")
        time.sleep(S2_RATE)
    return found


def fetch_conf(conf: str, year: int, no_arxiv: bool = False) -> list[dict]:
    """拉取单个会议的全部论文，返回统一格式。"""
    print(f"\n[{conf}-{year}] 开始拉取...")
    papers = []

    if conf == "ICLR":
        papers = iclr_fetch(year)
        print(f"  [iclr] 读取 {len(papers)} 篇")
    elif conf in CVF_CONFS:
        papers = cvf_fetch(conf, year)
        print(f"  [cvf] 解析到 {len(papers)} 篇")
    else:
        print(f"  [{conf}] 暂不支持的会议类型")
        return []

    if not papers:
        return []

    # 初始化 arxiv_id 字段
    for p in papers:
        p.setdefault("arxiv_id", "")

    # 补 arxiv id（跨源去重关键）
    if no_arxiv:
        print(f"  [skip] 跳过 arxiv id 补全")
    else:
        found = enrich_arxiv(papers)
        total = sum(1 for p in papers if p.get("arxiv_id"))
        print(f"  [s2] 补全完成，{total}/{len(papers)} 篇有 arxiv id")

    # 统一主键：有 arxiv id 的用 arxiv id，否则用源前缀 id
    for p in papers:
        aid = p.get("arxiv_id", "")
        if aid:
            p["id"] = aid

    return papers


def load_queue() -> dict:
    return load_json(QUEUE_FILE, {})


def save_queue(q: dict):
    STATE.mkdir(parents=True, exist_ok=True)
    atomic_write_json(QUEUE_FILE, q)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--conf", help="只拉指定会议（格式 CVPR-2026）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-arxiv", action="store_true", help="跳过 S2 补 arxiv id")
    args = ap.parse_args()

    confs = parse_profile_confs()
    if not confs:
        print("[conf] profile.md 未解析到任何会议", file=sys.stderr)
        sys.exit(1)
    print(f"从 profile 解析到 {len(confs)} 个会议: {confs}")

    if args.conf:
        cm = re.match(r"([A-Z]+)-(\d{4})", args.conf)
        if not cm:
            print(f"--conf 格式错误: {args.conf}", file=sys.stderr)
            sys.exit(1)
        confs = [(cm.group(1), int(cm.group(2)))]

    queue = load_queue()
    total_new = 0

    for conf, year in confs:
        conf_key = f"{conf}-{year}"
        papers = fetch_conf(conf, year, no_arxiv=args.no_arxiv)
        if not papers:
            continue

        # 增量合并：保留已有队列，只追加新 id
        existing = set(queue.get(conf_key, []))
        new_papers = [p for p in papers if p["id"] not in existing]
        queue[conf_key] = list(queue.get(conf_key, [])) + [p["id"] for p in new_papers]

        # 存元数据（id → paper），供 fetch.py 取队列时查
        meta_file = STATE / f"conf_meta_{conf_key}.json"
        meta = {}
        if meta_file.exists():
            meta = load_json(meta_file, {})
        for p in papers:
            meta[p["id"]] = {
                "title": p["title"], "url": p["url"],
                "arxiv_id": p.get("arxiv_id", ""),
                "source": p["source"], "conf": conf_key,
                "authors": p.get("authors", []),
                "abstract": p.get("abstract", ""),
            }
        if not args.dry_run:
            atomic_write_json(meta_file, meta)

        arxiv_count = sum(1 for p in new_papers if p.get("arxiv_id"))
        print(f"  [{conf_key}] 新增 {len(new_papers)} 篇（{arxiv_count} 篇有 arxiv id），"
              f"队列总计 {len(queue[conf_key])} 篇")
        total_new += len(new_papers)

    if not args.dry_run:
        save_queue(queue)
        print(f"\n已写入 {QUEUE_FILE}，本次新增 {total_new} 篇")
    else:
        print(f"\n[dry-run] 本次新增 {total_new} 篇，未写入文件")

    print("\n队列状态：")
    for k in sorted(queue):
        print(f"  {k}: {len(queue[k])} 篇待推送")


if __name__ == "__main__":
    main()
