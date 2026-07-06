import { state, todayStr } from "./state.js";
import { jumpToCandidate } from "./nav.js";

const $ = (s) => document.querySelector(s);
const MAX_RESULTS = 30;

// ---------- 搜索 ----------
function tokenize(query) {
  return (query || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
}

function itemHaystack(item) {
  // 不含 abstract，控制噪声
  return [
    item.title || "",
    item.tldr || "",
    item.reason || "",
    item.id || "",
    (item.tags_suggested || []).join(" "),
    (item.authors || []).join(" "),
  ].join(" \n ").toLowerCase();
}

function score(item, tokens) {
  const hay = itemHaystack(item);
  let s = 0;
  for (const t of tokens) {
    if (!hay.includes(t)) return -1; // 任一 token 不命中即剔除
    // 标题命中加分（让命中标题的排前面）
    if ((item.title || "").toLowerCase().includes(t)) s += 5;
    if ((item.id || "").toLowerCase().includes(t)) s += 8;
    if ((item.tldr || "").toLowerCase().includes(t)) s += 2;
    s += 1;
  }
  // 近期项稍微加分
  const d = item.date_added || "";
  if (d) s += d >= todayStr() ? 1.2 : 0;
  return s;
}

export function runSearch(query) {
  const tokens = tokenize(query);
  state.search.query = query;
  if (!tokens.length) {
    state.search.results = [];
    state.search.cursor = 0;
    return;
  }
  const items = state.candidates.items || [];
  const scored = [];
  for (const it of items) {
    const s = score(it, tokens);
    if (s < 0) continue;
    scored.push({ item: it, s });
  }
  scored.sort((a, b) => b.s - a.s || ((b.item.date_added || "") > (a.item.date_added || "") ? 1 : -1));
  state.search.results = scored.slice(0, MAX_RESULTS).map((r) => r.item);
  state.search.cursor = 0;
}

// ---------- 渲染 ----------
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function highlight(text, tokens) {
  let html = esc(text || "");
  for (const t of tokens) {
    if (!t) continue;
    // 转义正则元字符
    const safe = t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    html = html.replace(new RegExp(`(${safe})`, "ig"), "<mark>$1</mark>");
  }
  return html;
}

function statusLabel(item) {
  const m = {
    digested: "候选",
    screened: "待写TLDR",
    extending: "精读中",
    extended: "已入库",
    failed: "扩写失败",
    skipped: "跳过",
    ignored: "忽略",
    new: "新",
  };
  return m[item.status] || item.status || "";
}

export function renderSearchResults() {
  const box = $("#searchResults");
  const hint = $("#searchHint");
  if (!box) return;
  const { query, results, cursor } = state.search;
  if (!query.trim()) {
    box.innerHTML = `<div class="search-empty">输入关键词开始搜索（支持多词，全部命中才算匹配）</div>`;
    hint.textContent = `范围：全部 ${(state.candidates.items || []).length} 篇候选 · 不含 abstract`;
    return;
  }
  if (!results.length) {
    box.innerHTML = `<div class="search-empty">未找到匹配「${esc(query)}」的论文</div>`;
    hint.textContent = `0 条结果`;
    return;
  }
  const tokens = tokenize(query);
  box.innerHTML = results.map((it, i) => {
    const date = it.date_added || state.candidates.date || "";
    const tier = it.tier || "";
    const status = it.status || "";
    const snippet = it.tldr || it.reason || (it.authors || []).slice(0, 3).join(", ");
    return `
      <div class="sr-item ${i === cursor ? "on" : ""}" data-action="search-pick" data-idx="${i}">
        <div class="sr-row1">
          <div class="sr-title">${highlight(it.title || "", tokens)}</div>
          <div class="sr-date">${esc(date)}</div>
        </div>
        <div class="sr-row2">
          <span class="sr-status ${esc(tier)} ${esc(status)}">${esc(statusLabel(it))}${tier ? " · " + esc(tier) : ""}</span>
          <span>${esc(it.id || "")}</span>
        </div>
        ${snippet ? `<div class="sr-snippet">${highlight(snippet, tokens)}</div>` : ""}
      </div>`;
  }).join("");
  hint.textContent = `${results.length} 条结果（最多 ${MAX_RESULTS}）`;

  // 滚动选中项到视口
  const onEl = box.querySelector(".sr-item.on");
  if (onEl) onEl.scrollIntoView({ block: "nearest" });
}

// ---------- open / close ----------
export function openSearch() {
  state.search.open = true;
  state.search.query = "";
  state.search.results = [];
  state.search.cursor = 0;
  $("#searchOverlay").classList.add("show");
  renderSearchResults();
  setTimeout(() => {
    const input = $("#searchInput");
    if (input) { input.value = ""; input.focus(); }
  }, 30);
}

export function closeSearch() {
  state.search.open = false;
  $("#searchOverlay").classList.remove("show");
}

// ---------- 键盘 / 选择 ----------
export function moveCursor(delta) {
  const n = state.search.results.length;
  if (!n) return;
  state.search.cursor = (state.search.cursor + delta + n) % n;
  renderSearchResults();
}

export function pickCurrent() {
  const it = state.search.results[state.search.cursor];
  if (it) {
    closeSearch();
    jumpToCandidate(it);
  }
}

export function pickByIndex(i) {
  const it = state.search.results[i];
  if (it) {
    closeSearch();
    jumpToCandidate(it);
  }
}
