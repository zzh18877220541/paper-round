// 跨视图跳转 + 「← 返回」导航栈。
// 所有跳转入口（搜索结果、taxonomy 卡片 example、未来的 dashboard 钻取等）都该走这里，
// 这样回退逻辑只在一个地方维护。

import {
  VISIBLE_STATUS,
  canGoBack,
  clearFacets,
  popNav,
  pushNav,
  state,
  takeSnapshot,
  todayStr,
} from "./state.js";
import {
  renderConfChips,
  renderFacets,
  renderLibrary,
  renderSortMenu,
  renderStageChips,
  renderTriage,
  switchView,
  toast,
  updateDatePill,
  updateFilterChips,
  updateTriageSubtitle,
} from "./render.js";

function renderLibraryMain() {
  renderStageChips();
  renderFacets();
  renderSortMenu();
  renderLibrary();
}

function papersIndexFromCandidates() {
  // 候选里 status=extended 的项带 note_path，可作为「该 id 是否已落库」的指示
  const idx = {};
  for (const it of state.candidates.items || []) {
    if (it.note_path) idx[it.id] = it.note_path;
  }
  return idx;
}

function openInObsidian(notePath) {
  const vault = encodeURIComponent(state.candidates.vault || state.calendarVault || "");
  const file = encodeURIComponent(notePath);
  window.location.href = `obsidian://open?vault=${vault}&file=${file}`;
}

/**
 * 跳转到指定候选论文的 Triage 卡片。
 * 自动跨日期 / 跨过滤器 / 跨视图，并 push 当前快照到 navStack 以便「← 返回」。
 *
 * @param {object} item    candidates.items 中的一条
 * @param {object} [opts]
 *   - skipPush: true 时不入栈（如 nav-back 内部调用）
 */
export function jumpToCandidate(item, opts = {}) {
  if (!item) return;
  if (!opts.skipPush) pushNav(takeSnapshot());

  // 跳进 Library 总视图，清掉可能挡住目标的筛选，保证一定能定位到卡片
  state.view = "library";
  state.stageFilter = "all";
  clearFacets();
  state.confFilter = null;

  switchView("library");
  state.flashId = item.id;
  renderLibraryMain();
  syncBackButton();

  if (!VISIBLE_STATUS.includes(item.status)) {
    toast(`该论文 status=${item.status}，库视图不显示这类条目`);
  }
}

/**
 * 跳转到一个仅存在于 Papers/ 下、不在 candidates 里的 arxiv id。
 * 当前实现：直接打开 Obsidian 笔记。未来若做"全文献库视图"可在这里改路由。
 */
export function jumpToPaperId(arxivId, fallbackTitle = "") {
  if (!arxivId) return;
  // 1) 命中当日 candidates → 走 jumpToCandidate
  const cand = (state.candidates.items || []).find((it) => it.id === arxivId);
  if (cand) {
    jumpToCandidate(cand);
    return;
  }
  // 2) 命中已 extended 落库（note_path） → 开 Obsidian
  const idx = papersIndexFromCandidates();
  if (idx[arxivId]) {
    openInObsidian(idx[arxivId]);
    return;
  }
  // 3) 都不在 → 提示
  toast(`论文 ${arxivId}${fallbackTitle ? `「${fallbackTitle}」` : ""} 不在当前候选库中`);
}

/**
 * 回到上一个视图快照。由顶栏「← 返回」按钮触发。
 */
export function navBack() {
  const snap = popNav();
  if (!snap) return;
  state.dateFilter = snap.dateFilter;
  state.filter = snap.filter;
  state.confFilter = snap.confFilter;
  state.taxFilter = snap.taxFilter;
  if (snap.stageFilter !== undefined) state.stageFilter = snap.stageFilter;
  if (snap.sort !== undefined) state.sort = snap.sort;
  if (snap.facets) state.facets = snap.facets;
  state.view = snap.view === "triage" ? "daily" : snap.view;
  state.flashId = null;

  switchView(state.view);
  updateDatePill();
  if (state.view === "library") {
    renderLibraryMain();
  } else if (state.view === "daily") {
    updateTriageSubtitle();
    updateFilterChips();
    renderConfChips();
    renderTriage();
  } else if (state.view === "taxonomy") {
    import("./taxonomy.js").then((m) => m.renderTaxonomy());
  }
  setTimeout(() => window.scrollTo({ top: snap.scrollY || 0, behavior: "smooth" }), 0);
  syncBackButton();
}

export function syncBackButton() {
  const btn = document.getElementById("navBackBtn");
  if (!btn) return;
  btn.style.display = canGoBack() ? "grid" : "none";
}
