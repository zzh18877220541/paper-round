const DEFAULT_AREA_LABEL = {
  "image-gen": "Image Generation & Edit",
  "image-edit": "Image Generation & Edit",
  MLLM: "MLLM",
  "agent-memory": "Agent Memory",
  LLM: "LLM",
};

// domain 维度的展示名（后端 /api/config 会覆盖为 taxonomy 里的官方 label）。
const DEFAULT_DOMAIN_LABEL = {
  language: "Language",
  image: "Image",
  video: "Video",
  "3d": "3D",
  multimodal: "Multimodal",
  agent: "Agent",
  robotics: "Robotics",
  audio: "Audio",
  science: "Science",
  misc: "Misc",
};

// ---------- localStorage 持久化 ----------
const LS_TAX_DECISIONS = "pp.taxDecisions";
const LS_UI_FILTERS = "pp.uiFilters";

function lsGet(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (_) {
    return fallback;
  }
}

function lsSet(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (_) {
    /* 隐私模式/超额时静默失败 */
  }
}

export function persistTaxDecisions() {
  lsSet(LS_TAX_DECISIONS, state.taxDecisions);
}

export function persistUiFilters() {
  lsSet(LS_UI_FILTERS, {
    view: state.view,
    filter: state.filter,
    confFilter: state.confFilter,
    dateFilter: state.dateFilter,
    taxFilter: state.taxFilter,
    stageFilter: state.stageFilter,
    sort: state.sort,
    facets: state.facets,
  });
}

const savedFilters = lsGet(LS_UI_FILTERS, {});

// facet 五维（阅读/浏览时任意维度筛）。每维是被选中的 tag 全名数组（如 "approach/OPD"）。
export const FACET_DIMS = ["domain", "task", "approach", "property", "artifact"];

function emptyFacets() {
  return { domain: [], task: [], approach: [], property: [], artifact: [] };
}

export const state = {
  candidates: { items: [] },
  selected: new Set(),
  // view：library（总视图，默认）| daily（单日+日历）| dashboard | taxonomy
  view: savedFilters.view || "library",
  filter: savedFilters.filter || "all",
  confFilter: savedFilters.confFilter ?? null,
  // dateFilter 只在 daily 视图生效；library 视图永远看全量
  dateFilter: savedFilters.dateFilter !== undefined ? savedFilters.dateFilter : todayStr(),
  // stage 一等维度：all | raw | tldr | intuition | extend
  stageFilter: savedFilters.stageFilter || "all",
  // 排序：date（默认，新→旧）| citations（引用多→少）| area（领域聚合）| unread（未读优先）
  sort: savedFilters.sort || "date",
  facets: { ...emptyFacets(), ...(savedFilters.facets || {}) },
  facetMenuOpen: null, // 当前展开的 facet 维度名，或 null
  sortMenuOpen: false,
  calendarDays: {},
  calendarVault: "",
  calendarShown: new Date(),
  areaLabel: { ...DEFAULT_AREA_LABEL },
  domainLabel: { ...DEFAULT_DOMAIN_LABEL },
  taxonomy: { items: [], updated: "" },
  taxFilter: savedFilters.taxFilter || "all",
  taxDecisions: lsGet(LS_TAX_DECISIONS, {}), // key -> { decision, target_tags, reason?, ai? }
  flashId: null, // 渲染后要滚动并高亮的卡片 id（add 论文后的引导动画）
  search: { open: false, query: "", results: [], cursor: 0 },
  navStack: [], // 跨视图跳转前的视图快照栈（用于「← 返回」）
  confMenuOpen: false,
};

// 前端镜像 common.derive_stage：显式 intuition/extend 权威，其余按资产推断。
export function itemStage(item) {
  const order = { "": 0, tldr: 1, intuition: 2, extend: 3 };
  const current = item.stage || "";
  if (current === "intuition" || current === "extend") return current;
  let inferred = "";
  if (item.status === "extended" || item.note_path) inferred = "extend";
  else if ((item.tldr || "").trim()) inferred = "tldr";
  return (order[inferred] || 0) >= (order[current] || 0) ? inferred : current;
}

// 一条候选在某个 facet 维度上拥有的 tag 全名（用于筛选与计数）。
export function itemFacetTags(item, dim) {
  const prefix = `${dim}/`;
  return (item.tags_suggested || []).filter((t) => String(t || "").startsWith(prefix));
}

// 分组用：直接取 domain tag（第一个）的展示名；无 domain tag 归「其它」。
// 这是"分类信号"的唯一来源——不再走派生 area 那层。
export function itemDomainLabel(item) {
  const tags = itemFacetTags(item, "domain");
  if (!tags.length) return "其它";
  const val = tags[0].slice("domain/".length);
  return state.domainLabel[val] || (val ? val.charAt(0).toUpperCase() + val.slice(1) : "其它");
}

export function anyFacetActive() {
  return FACET_DIMS.some((d) => (state.facets[d] || []).length > 0);
}

export function clearFacets() {
  state.facets = emptyFacets();
}

const NAV_MAX = 8;

export function takeSnapshot() {
  return {
    view: state.view,
    dateFilter: state.dateFilter,
    filter: state.filter,
    confFilter: state.confFilter,
    taxFilter: state.taxFilter,
    stageFilter: state.stageFilter,
    sort: state.sort,
    facets: JSON.parse(JSON.stringify(state.facets)),
    scrollY: window.scrollY || 0,
  };
}

export function pushNav(snapshot) {
  state.navStack.push(snapshot);
  if (state.navStack.length > NAV_MAX) state.navStack.shift();
}

export function popNav() {
  return state.navStack.pop() || null;
}

export function canGoBack() {
  return state.navStack.length > 0;
}

export function todayStr() {
  const d = new Date();
  return ymd(d);
}

export function ymd(d) {
  return [
    d.getFullYear(),
    String(d.getMonth() + 1).padStart(2, "0"),
    String(d.getDate()).padStart(2, "0"),
  ].join("-");
}

export function setConfig(config) {
  state.areaLabel = { ...DEFAULT_AREA_LABEL, ...((config && config.area_label) || {}) };
  state.domainLabel = { ...DEFAULT_DOMAIN_LABEL, ...((config && config.domain_label) || {}) };
}

export function setCandidates(data) {
  state.candidates = data || { items: [] };
  const ids = new Set((state.candidates.items || []).map((item) => item.id));
  for (const id of [...state.selected]) {
    if (!ids.has(id)) state.selected.delete(id);
  }
}

export function setCalendar(data) {
  state.calendarDays = (data && data.days) || {};
  state.calendarVault = (data && data.vault) || state.candidates.vault || "";
}

export const VISIBLE_STATUS = [
  "digested", "screened", "extending", "deepening", "appending", "extended", "failed",
];

// library 作用域：全部"可见态"候选（未套任何 facet/stage 过滤），供计数用。
export function libraryBase() {
  return (state.candidates.items || []).filter((it) => VISIBLE_STATUS.includes(it.status));
}

function matchFacets(item) {
  return FACET_DIMS.every((dim) => {
    const sel = state.facets[dim] || [];
    if (!sel.length) return true;
    const tags = itemFacetTags(item, dim);
    return sel.some((s) => tags.includes(s)); // 同维 OR，跨维 AND
  });
}

function matchStage(item) {
  if (state.stageFilter === "all") return true;
  // itemStage 对"仅抓取"返回 ""，chip 用 "raw" 表示，这里归一后再比（与计数口径一致）
  return (itemStage(item) || "raw") === state.stageFilter;
}

function citeOf(x) {
  return x.citations == null ? -1 : x.citations;
}

function sortItems(items) {
  const arr = [...items];
  const dk = (x) => x.date_added || "";
  if (state.sort === "citations") {
    arr.sort((a, b) => citeOf(b) - citeOf(a) || dk(b).localeCompare(dk(a)));
  } else if (state.sort === "unread") {
    // 未读优先：已入库·未读=0 · 在途/候选=1 · 已入库·已读=2
    const rank = (x) => (x.status === "extended" ? (x.read ? 2 : 0) : 1);
    arr.sort((a, b) => rank(a) - rank(b) || dk(b).localeCompare(dk(a)));
  } else if (state.sort === "area") {
    arr.sort((a, b) => String(a.area || "").localeCompare(String(b.area || "")) || dk(b).localeCompare(dk(a)));
  } else {
    arr.sort((a, b) => dk(b).localeCompare(dk(a))); // date：新→旧
  }
  return arr;
}

export function visibleItems() {
  const items = (state.candidates.items || []).filter((item) => {
    if (!VISIBLE_STATUS.includes(item.status)) return false;
    if (state.view === "daily") {
      // date_added 是唯一权威日期字段；缺失时视为"未知日期"，只在无 dateFilter 时才显示。
      if (state.dateFilter && item.date_added !== state.dateFilter) return false;
      if (state.confFilter && (item.conf || item.source) !== state.confFilter) return false;
      if (state.filter === "all") return true;
      if (state.filter === "extended") return item.status === "extended";
      if (state.filter === "failed") return item.status === "failed";
      return item.tier === state.filter;
    }
    // library：无日期限制，按 stage + facet(+来源) 任意维度筛
    if (!matchStage(item)) return false;
    if (!matchFacets(item)) return false;
    if (state.confFilter && (item.conf || item.source) !== state.confFilter) return false;
    return true;
  });
  return state.view === "library" ? sortItems(items) : items;
}

export function canSelect(item) {
  // 在途 / 已入库不可再选；失败的允许重新勾选以便重试
  return item && !["extending", "deepening", "appending", "extended"].includes(item.status);
}

export function candidateById(id) {
  return (state.candidates.items || []).find((item) => item.id === id);
}

export function setTaxonomy(data) {
  state.taxonomy = data || { items: [], updated: "" };
  // 丢弃已不在队列里的本地未提交决策
  const keys = new Set((state.taxonomy.items || []).map((it) => it.key));
  let changed = false;
  for (const k of Object.keys(state.taxDecisions)) {
    if (!keys.has(k)) {
      delete state.taxDecisions[k];
      changed = true;
    }
  }
  if (changed) persistTaxDecisions();
}

export function visibleTaxonomy() {
  return (state.taxonomy.items || []).filter((it) => {
    if (state.taxFilter === "all") return true;
    return (it.decision_hint || "") === state.taxFilter;
  });
}
