import { api } from "./api.js";
import {
  canSelect,
  candidateById,
  clearFacets,
  setCalendar,
  setCandidates,
  setConfig,
  setTaxonomy,
  state,
  todayStr,
  visibleItems,
  visibleTaxonomy,
  persistTaxDecisions,
  persistUiFilters,
} from "./state.js";
import {
  closeCalendar,
  dashboardVisible,
  openCalendar,
  renderCalendar,
  renderConfChips,
  renderDash,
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
import { renderTaxonomy, updateTaxBadge } from "./taxonomy.js";
import {
  closeSearch,
  moveCursor,
  openSearch,
  pickByIndex,
  pickCurrent,
  renderSearchResults,
  runSearch,
} from "./search.js";
import { jumpToPaperId, navBack, syncBackButton } from "./nav.js";

// 固定时长的缓动滚动：无论距离多远都用同一段时间滚到位（约 480ms），
// 既避免原生 smooth 在长列表上越滚越久，也避免瞬时跳转的突兀。
let scrollAnimId = 0;
function smoothScrollTo(targetY) {
  const startY = window.scrollY || document.documentElement.scrollTop || 0;
  const max = Math.max(0, (document.documentElement.scrollHeight || document.body.scrollHeight) - window.innerHeight);
  const endY = Math.min(Math.max(0, targetY), max);
  const dist = endY - startY;
  if (Math.abs(dist) < 2) return;
  // 尊重"减少动态效果"的系统偏好
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    window.scrollTo(0, endY);
    return;
  }
  const duration = 480;
  const startT = performance.now();
  const myId = ++scrollAnimId; // 新的滚动请求作废上一段动画
  const easeInOutCubic = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
  function step(now) {
    if (myId !== scrollAnimId) return;
    const p = Math.min(1, (now - startT) / duration);
    window.scrollTo(0, startY + dist * easeInOutCubic(p));
    if (p < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

function renderMain() {
  updateDatePill();
  if (state.view === "library") {
    renderStageChips();
    renderFacets();
    renderSortMenu();
    renderLibrary();
  } else if (state.view === "daily") {
    updateTriageSubtitle();
    updateFilterChips();
    renderConfChips();
    renderTriage();
  }
}

async function refresh() {
  try {
    const [candidates, calendar] = await Promise.all([
      api.candidates(),
      api.calendar().catch(() => null),
    ]);
    setCandidates(candidates);
    if (calendar) setCalendar(calendar);
    renderMain();
    if (dashboardVisible()) await refreshDashboard();
  } catch (error) {
    toast(`刷新失败：${error.message}`);
  }
}

async function refreshDashboard() {
  try {
    renderDash(await api.stats());
  } catch (error) {
    toast(`Dashboard 加载失败：${error.message}`);
  }
}

function pickDate(date) {
  state.dateFilter = date || null;
  state.view = "daily";
  persistUiFilters();
  closeCalendar();
  switchView("daily");
  renderMain();
}

// ---------- Library：三档动作 ----------
async function deepenOne(id) {
  try {
    await api.deepen([id]);
    toast("已交给 agent 生成直觉笔记，后台处理中…");
    await refresh();
  } catch (error) {
    toast(`出错：${error.message}`);
  }
}

async function extendOne(id) {
  try {
    await api.extend([id]);
    toast("已交给 agent 全文精读并落库，后台处理中…");
    await refresh();
  } catch (error) {
    toast(`出错：${error.message}`);
  }
}

async function extendAppendOne(id) {
  try {
    await api.extendAppend(id);
    toast("已触发深挖公式，后台把直觉笔记续写成完整精读…");
    await refresh();
  } catch (error) {
    toast(`出错：${error.message}`);
  }
}

function setStageFilter(stage) {
  state.stageFilter = stage || "all";
  persistUiFilters();
  renderStageChips();
  renderFacets();
  renderLibrary();
}

function toggleFacetMenu(dim) {
  state.facetMenuOpen = state.facetMenuOpen === dim ? null : dim;
  state.sortMenuOpen = false;
  renderFacets();
  renderSortMenu();
}

function toggleFacet(dim, tag) {
  const sel = state.facets[dim] || (state.facets[dim] = []);
  const i = sel.indexOf(tag);
  if (i >= 0) sel.splice(i, 1);
  else sel.push(tag);
  persistUiFilters();
  renderStageChips();
  renderFacets();
  renderLibrary();
}

function doClearFacets() {
  clearFacets();
  persistUiFilters();
  renderFacets();
  renderLibrary();
}

function toggleSortMenu() {
  state.sortMenuOpen = !state.sortMenuOpen;
  state.facetMenuOpen = null;
  renderSortMenu();
  renderFacets();
}

function setSort(sort) {
  state.sort = sort || "date";
  state.sortMenuOpen = false;
  persistUiFilters();
  renderSortMenu();
  renderLibrary();
}

function selectAllStrong() {
  for (const item of visibleItems()) {
    if (item.tier === "strong" && canSelect(item)) state.selected.add(item.id);
  }
  renderTriage();
}

function selectAllVisible() {
  for (const item of visibleItems()) {
    if (canSelect(item)) state.selected.add(item.id);
  }
  renderTriage();
}

function toggleCard(id) {
  const item = candidateById(id);
  if (!canSelect(item)) return;
  if (state.selected.has(id)) state.selected.delete(id);
  else state.selected.add(id);
  renderTriage();
}

async function deepenSelected() {
  if (!state.selected.size) return;
  const ids = [...state.selected];
  const button = document.getElementById("deepenBtn");
  if (button) button.disabled = true;
  try {
    await api.deepen(ids);
    toast(`已交给 agent 为 ${ids.length} 篇生成直觉笔记，后台处理中…`);
    state.selected.clear();
    await refresh();
  } catch (error) {
    toast(`出错：${error.message}`);
  } finally {
    if (button) button.disabled = false;
  }
}

async function extendSelected() {
  if (!state.selected.size) return;
  const ids = [...state.selected];
  const button = document.getElementById("extendBtn");
  if (button) button.disabled = true;
  try {
    await api.extend(ids);
    toast(`已交给 agent 全文精读 ${ids.length} 篇，正在后台落库…`);
    state.selected.clear();
    await refresh();
  } catch (error) {
    toast(`出错：${error.message}`);
  } finally {
    if (button) button.disabled = false;
  }
}

async function retryExtend(id) {
  if (!id) return;
  try {
    await api.extend([id]);
    toast(`已重新触发扩写：${id}`);
    await refresh();
  } catch (error) {
    toast(`重试失败：${error.message}`);
  }
}

async function viewExtendLog(id) {
  if (!id) return;
  try {
    const res = await api.extendLog(id);
    showLogModal(res);
  } catch (error) {
    toast(`无法加载日志：${error.message}`);
  }
}

function showLogModal(res) {
  let overlay = document.getElementById("logOverlay");
  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "logOverlay";
    overlay.className = "overlay log-overlay";
    overlay.innerHTML = `
      <div class="modal log-modal">
        <div class="modal-head">
          <span id="logTitle"></span>
          <button class="modal-close" data-action="close-log">✕</button>
        </div>
        <div id="logMeta" class="log-meta"></div>
        <pre id="logBody" class="log-body"></pre>
      </div>`;
    document.body.appendChild(overlay);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) closeLog();
    });
  }
  document.getElementById("logTitle").textContent = `扩写日志 · ${res.id}`;
  const meta = [];
  if (res.status) meta.push(`状态：${res.status}`);
  if (res.started) meta.push(`开始：${res.started}`);
  if (res.finished) meta.push(`结束：${res.finished}`);
  if (res.error) meta.push(`错误：${res.error}`);
  meta.push(`日志：${res.log}`);
  document.getElementById("logMeta").textContent = meta.join("  ·  ");
  const body = document.getElementById("logBody");
  body.textContent = res.content || "(日志为空)";
  overlay.classList.add("show");
  // 滚到底部，先看最新输出
  body.scrollTop = body.scrollHeight;
}

function closeLog() {
  const overlay = document.getElementById("logOverlay");
  if (overlay) overlay.classList.remove("show");
}

// ---------- 添加论文 ----------
function openAdd() {
  const msg = document.getElementById("addMsg");
  msg.textContent = "";
  msg.className = "modal-msg";
  document.getElementById("addInput").value = "";
  document.getElementById("addOverlay").classList.add("show");
  setTimeout(() => document.getElementById("addInput").focus(), 50);
}

function closeAdd() {
  document.getElementById("addOverlay").classList.remove("show");
}

async function submitAdd() {
  const input = document.getElementById("addInput");
  const msg = document.getElementById("addMsg");
  const btn = document.getElementById("addSubmit");
  const query = input.value.trim();
  if (!query) return;
  btn.disabled = true;
  msg.className = "modal-msg";
  msg.textContent = "抓取并提交…";
  try {
    const res = await api.addCandidate(query);
    if (res.already) {
      msg.className = "modal-msg ok";
      msg.textContent = `${res.id} 已在精读中（${res.status}）`;
    } else {
      msg.className = "modal-msg ok";
      msg.textContent = `已交给 agent 精读：${res.title || res.id}`;
      input.value = "";
    }
    state.dateFilter = todayStr();
    state.flashId = res.id; // 渲染后定位 + 高亮新卡片
    await refresh();
    // refresh 完成后自动关弹窗，让用户直接看到卡片
    setTimeout(() => closeAdd(), 400);
  } catch (error) {
    msg.className = "modal-msg err";
    msg.textContent = error.message;
  } finally {
    btn.disabled = false;
  }
}

// ---------- taxonomy 审核 ----------
async function refreshTaxonomy() {
  try {
    setTaxonomy(await api.taxonomyReview());
    renderTaxonomy();
  } catch (error) {
    toast(`Taxonomy 加载失败：${error.message}`);
  }
}

function taxItem(key) {
  return (state.taxonomy.items || []).find((it) => it.key === key);
}

function taxLocal(key) {
  if (!state.taxDecisions[key]) {
    const item = taxItem(key);
    const targets = (item && item.suggested_targets || []).map((s) => s.tag);
    state.taxDecisions[key] = {
      decision: item && item.decision_hint === "alias-or-compose" && targets.length ? "alias" : "",
      target_tags: item && item.decision_hint === "alias-or-compose" && targets.length ? [targets[0]] : [],
    };
  }
  return state.taxDecisions[key];
}

function setTaxDecision(key, decision) {
  const local = taxLocal(key);
  local.decision = decision;
  if (decision === "reject") local.target_tags = [];
  if (decision === "create" && !local.target_tags.length) {
    const item = taxItem(key);
    if (item) local.target_tags = [`${item.dimension || "domain"}/${item.name || ""}`];
  }
  renderTaxonomy();
}

function setTaxTarget(key, value) {
  const local = taxLocal(key);
  local.target_tags = value.split(",").map((t) => t.trim()).filter(Boolean);
}

function pickTaxTarget(key, tag) {
  const local = taxLocal(key);
  if (!local.decision || local.decision === "reject") local.decision = "alias";
  local.target_tags = [tag];
  renderTaxonomy();
}

async function applyTaxDecision(key) {
  const item = taxItem(key);
  const local = taxLocal(key);
  if (!item || !local.decision) return;
  const decision = buildTaxDecision(key, item, local);
  try {
    const res = await api.taxonomyDecide([decision]);
    const r = (res.results || [])[0] || {};
    if (r.applied) {
      toast(`已${local.decision}：${item.candidate_tag}`);
      delete state.taxDecisions[key];
      setTaxonomy(await api.taxonomyReview());
      renderTaxonomy();
    } else {
      toast(`失败：${r.error || "未知错误"}`);
    }
  } catch (error) {
    toast(`出错：${error.message}`);
  }
}

function buildTaxDecision(key, item, local) {
  return {
    key,
    decision: local.decision,
    target_tags: local.target_tags || [],
    source_tags: item.source_tags || [],
    dimension: item.dimension || "",
    name: item.name || "",
    candidate_tag: item.candidate_tag || "",
    reason: local.reason || "",
  };
}

// 决策是否“就绪”：reject 直接可用；alias/compose/create 需有 target_tags
function taxDecisionReady(local) {
  if (!local || !local.decision) return false;
  if (local.decision === "reject") return true;
  return (local.target_tags || []).filter(Boolean).length > 0;
}

async function applyAllTaxDecisions() {
  // 收集当前可见候选里所有“就绪”的决策
  const ready = [];
  for (const item of visibleTaxonomy()) {
    const local = state.taxDecisions[item.key];
    if (taxDecisionReady(local)) ready.push({ item, local });
  }
  if (!ready.length) {
    toast("没有可应用的决策（先 AI 评审或手动选择动作）");
    return;
  }
  if (!confirm(`将一键应用 ${ready.length} 条决策（写回 taxonomy）。建议先核对，确定继续？`)) return;

  const btn = document.getElementById("taxApplyAllBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "应用中…";
  }
  try {
    const decisions = ready.map(({ item, local }) => buildTaxDecision(item.key, item, local));
    const res = await api.taxonomyDecide(decisions);
    const results = res.results || [];
    let ok = 0;
    for (const r of results) {
      if (r.applied) {
        ok += 1;
        if (r.key) delete state.taxDecisions[r.key];
      }
    }
    const failed = results.length - ok;
    toast(`已应用 ${ok} 条${failed ? `，失败 ${failed} 条` : ""}`);
    setTaxonomy(await api.taxonomyReview());
    renderTaxonomy();
  } catch (error) {
    toast(`批量应用出错：${error.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "一键应用";
    }
  }
}

async function aiReviewTaxonomy() {
  const btn = document.getElementById("taxAiBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "AI 评审中…";
  }
  try {
    // 只评审当前页面可见的候选，尊重当前筛选
    const keys = visibleTaxonomy().map((it) => it.key);
    const res = await api.taxonomyAiReview(keys, keys.length || 40);
    let filled = 0;
    for (const d of res.decisions || []) {
      if (!d || !d.key || !d.decision) continue;
      state.taxDecisions[d.key] = {
        decision: d.decision,
        target_tags: Array.isArray(d.target_tags) ? d.target_tags : [],
        reason: d.reason || "",
        ai: true, // 标记来自 AI，前端可高亮
      };
      filled += 1;
    }
    renderTaxonomy();
    toast(`AI 已给出 ${filled}/${res.reviewed} 条建议，请核对后逐条「应用」`);
  } catch (error) {
    toast(`AI 评审失败：${error.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "AI 评审";
    }
  }
}

async function handleAction(target) {
  const action = target.dataset.action;
  if (action === "switch-view") {
    const view = target.dataset.viewTarget;
    switchView(view);
    persistUiFilters();
    if (view === "dashboard") await refreshDashboard();
    else if (view === "taxonomy") await refreshTaxonomy();
    else renderMain();
  } else if (action === "open-calendar") {
    switchView("daily");
    persistUiFilters();
    renderMain();
    openCalendar();
  } else if (action === "set-stage") {
    setStageFilter(target.dataset.stage);
  } else if (action === "toggle-facet-menu") {
    toggleFacetMenu(target.dataset.dim);
  } else if (action === "toggle-facet") {
    toggleFacet(target.dataset.dim, target.dataset.tag);
  } else if (action === "clear-facets") {
    doClearFacets();
  } else if (action === "toggle-sort-menu") {
    toggleSortMenu();
  } else if (action === "set-sort") {
    setSort(target.dataset.sort);
  } else if (action === "deepen-one") {
    await deepenOne(target.dataset.id);
  } else if (action === "extend-one") {
    await extendOne(target.dataset.id);
  } else if (action === "extend-append") {
    await extendAppendOne(target.dataset.id);
  } else if (action === "scroll-top") {
    smoothScrollTo(0);
  } else if (action === "scroll-bottom") {
    smoothScrollTo(document.documentElement.scrollHeight || document.body.scrollHeight);
  } else if (action === "cal-month") {
    state.calendarShown.setMonth(state.calendarShown.getMonth() + Number(target.dataset.delta || 0));
    renderCalendar();
  } else if (action === "pick-today") {
    pickDate(todayStr());
  } else if (action === "pick-date") {
    pickDate(target.dataset.date || null);
  } else if (action === "set-filter") {
    state.filter = target.dataset.filter || "all";
    persistUiFilters();
    updateFilterChips();
    renderTriage();
  } else if (action === "set-conf-filter") {
    const conf = target.dataset.conf || null;
    state.confFilter = conf === "" ? null : (state.confFilter === conf ? null : conf);
    state.confMenuOpen = false;
    persistUiFilters();
    renderConfChips();
    renderTriage();
  } else if (action === "toggle-conf-menu") {
    state.confMenuOpen = !state.confMenuOpen;
    renderConfChips();
  } else if (action === "select-all-strong") {
    selectAllStrong();
  } else if (action === "select-all-visible") {
    selectAllVisible();
  } else if (action === "clear-selection") {
    state.selected.clear();
    renderTriage();
  } else if (action === "deepen") {
    await deepenSelected();
  } else if (action === "extend") {
    await extendSelected();
  } else if (action === "view-log") {
    await viewExtendLog(target.dataset.id);
  } else if (action === "retry-extend") {
    await retryExtend(target.dataset.id);
  } else if (action === "close-log") {
    closeLog();
  } else if (action === "toggle-card") {
    toggleCard(target.dataset.id);
  } else if (action === "open-add") {
    openAdd();
  } else if (action === "close-add") {
    closeAdd();
  } else if (action === "submit-add") {
    await submitAdd();
  } else if (action === "refresh-taxonomy") {
    await refreshTaxonomy();
  } else if (action === "tax-ai-review") {
    await aiReviewTaxonomy();
  } else if (action === "tax-apply-all") {
    await applyAllTaxDecisions();
  } else if (action === "set-tax-filter") {
    state.taxFilter = target.dataset.taxFilter || "all";
    persistUiFilters();
    renderTaxonomy();
  } else if (action === "tax-set-decision") {
    setTaxDecision(target.dataset.key, target.dataset.decision);
  } else if (action === "tax-pick-target") {
    pickTaxTarget(target.dataset.key, target.dataset.tag);
  } else if (action === "tax-apply") {
    await applyTaxDecision(target.dataset.key);
  } else if (action === "open-search") {
    openSearch();
  } else if (action === "search-pick") {
    pickByIndex(Number(target.dataset.idx || 0));
  } else if (action === "nav-back") {
    navBack();
  } else if (action === "tax-jump-paper") {
    jumpToPaperId(target.dataset.id, target.dataset.title || "");
  }
}

function bindEvents() {
  document.addEventListener("click", async (event) => {
    if (event.target.id === "calOverlay") {
      closeCalendar();
      return;
    }
    if (event.target.id === "addOverlay") {
      closeAdd();
      return;
    }
    if (event.target.id === "searchOverlay") {
      closeSearch();
      return;
    }
    // 点击 conf 菜单外部时关闭
    if (state.confMenuOpen && !event.target.closest(".conf-menu")) {
      state.confMenuOpen = false;
      renderConfChips();
      // 不 return，继续走 data-action 分发（除非点的就是 toggle 本身）
    }
    // facet 下拉：点击 .facet-menu 之外时关闭
    if (state.facetMenuOpen && !event.target.closest(".facet-menu")) {
      state.facetMenuOpen = null;
      renderFacets();
    }
    // 排序下拉：sortPop 在 .conf-menu 里，点击其外时关闭
    if (state.sortMenuOpen && !event.target.closest(".conf-menu")) {
      state.sortMenuOpen = false;
      renderSortMenu();
    }
    const target = event.target.closest("[data-action]");
    if (!target) return;
    event.preventDefault();
    await handleAction(target);
  });

  // taxonomy 目标输入框：实时写回本地决策（不重渲染，避免丢焦点）
  document.addEventListener("input", (event) => {
    const el = event.target.closest('[data-action="tax-set-target"]');
    if (el) setTaxTarget(el.dataset.key, el.value);
    // 搜索输入框：实时跑搜索
    if (event.target.id === "searchInput") {
      runSearch(event.target.value);
      renderSearchResults();
    }
  });

  // 全局快捷键 + 搜索/添加 表单键盘
  document.addEventListener("keydown", async (event) => {
    // `/` 打开搜索（避免在 input/textarea 内触发）
    if (event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey) {
      const tag = (event.target.tagName || "").toLowerCase();
      const editable = tag === "input" || tag === "textarea" || event.target.isContentEditable;
      if (!editable) {
        event.preventDefault();
        openSearch();
        return;
      }
    }
    // Esc 关闭所有浮层
    if (event.key === "Escape") {
      if (state.search.open) { closeSearch(); return; }
      if (document.getElementById("addOverlay").classList.contains("show")) { closeAdd(); return; }
      if (document.getElementById("calOverlay").classList.contains("show")) { closeCalendar(); return; }
    }
    // 搜索框键盘导航
    if (event.target.id === "searchInput") {
      if (event.key === "ArrowDown") { event.preventDefault(); moveCursor(1); return; }
      if (event.key === "ArrowUp") { event.preventDefault(); moveCursor(-1); return; }
      if (event.key === "Enter") { event.preventDefault(); pickCurrent(); return; }
    }
    // 添加论文回车提交
    if (event.key === "Enter" && event.target.id === "addInput") {
      event.preventDefault();
      await submitAdd();
    }
  });
}

async function init() {
  bindEvents();
  syncBackButton();
  try {
    setConfig(await api.config());
  } catch (_) {
    setConfig({});
  }
  switchView(state.view);
  await refresh();
  if (state.view === "dashboard") await refreshDashboard();
  else if (state.view === "taxonomy") await refreshTaxonomy();
  // 拉一次 taxonomy 队列，仅为顶栏徽标提醒（不渲染卡片）
  try {
    setTaxonomy(await api.taxonomyReview());
    updateTaxBadge();
  } catch (_) {}
  setInterval(() => {
    if (!dashboardVisible()) refresh();
  }, 20000);
}

init();
