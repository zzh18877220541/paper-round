from __future__ import annotations

import sys

from common import norm_id, source_config, source_enabled


def _openalex_arxiv_id(work: dict) -> str:
    for loc in work.get("locations", []) or []:
        if "arxiv.org/abs/" in (loc.get("landing_page_url") or ""):
            return norm_id(loc["landing_page_url"])
    return ""


def _reconstruct_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = {}
    for word, idxs in inv.items():
        for i in idxs:
            pos[i] = word
    return " ".join(pos[i] for i in sorted(pos))[:1500]


def fetch() -> list[dict]:
    if not source_enabled("openalex"):
        return []

    cfg = source_config("openalex")
    seed_ids = sorted(set(cfg.get("seed_arxiv_ids") or []))
    per_seed = int(cfg.get("citing_per_seed", 50))
    mailto = cfg.get("mailto") or ""  # 空时走默认池（配额低但能跑）

    out = []
    try:
        import requests
    except Exception as e:
        print(f"[openalex] requests 缺失: {e}", file=sys.stderr)
        return out

    base = "https://api.openalex.org/works"
    for sid in seed_ids:
        try:
            doi = f"10.48550/arXiv.{sid}"
            work = requests.get(
                f"{base}/doi:{doi}",
                params={"mailto": mailto},
                timeout=20,
            )
            if work.status_code != 200:
                continue
            oid = (work.json().get("id") or "").split("/")[-1]
            if not oid:
                continue
            citing = requests.get(
                base,
                params={
                    "filter": f"cites:{oid}",
                    "sort": "publication_date:desc",
                    "per_page": per_seed,
                    "mailto": mailto,
                },
                timeout=20,
            )
            for item in citing.json().get("results", []):
                aid = _openalex_arxiv_id(item)
                if not aid:
                    continue
                out.append({
                    "id": aid,
                    "title": (item.get("title") or "").strip(),
                    "url": f"https://arxiv.org/abs/{aid}",
                    "authors": [
                        a["author"]["display_name"]
                        for a in item.get("authorships", [])
                    ][:8],
                    "abstract": _reconstruct_abstract(item.get("abstract_inverted_index")),
                    "source": "openalex",
                    "found_via": f"citation:{sid}",
                })
        except Exception as e:
            print(f"[openalex] {sid} 失败: {e}", file=sys.stderr)
    return out

