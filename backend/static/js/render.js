import {
  FACET_DIMS,
  anyFacetActive,
  canSelect,
  itemDomainLabel,
  itemFacetTags,
  itemStage,
  libraryBase,
  state,
  todayStr,
  visibleItems,
  ymd,
} from "./state.js";

const $ = (selector) => document.querySelector(selector);

// 按 domain 分组并按篇数降序返回 [label, items][]（分类信号统一走 domain）。
function groupByDomain(items) {
  const groups = new Map();
  for (const it of items) {
    const g = itemDomainLabel(it);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(it);
  }
  return [...groups.entries()].sort((a, b) => b[1].length - a[1].length);
}
const DISPLAY_TAG_PREFIXES = ["domain/", "task/", "approach/", "property/", "artifact/", "area/", "method/", "type/"];

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[c]);
}

function mdBold(value) {
  return esc(value).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
}

function tagClass(tag) {
  const t = String(tag || "");
  if (t.startsWith("domain/") || t.startsWith("area/")) return "t area";
  if (t.startsWith("approach/") || t.startsWith("method/")) return "t method";
  if (t.startsWith("artifact/") || t.startsWith("type/")) return "t type";
  return "t";
}

function displayTags(tags) {
  return (tags || [])
    .filter((tag) => DISPLAY_TAG_PREFIXES.some((prefix) => String(tag || "").startsWith(prefix)))
    .sort((a, b) => tagRank(a) - tagRank(b));
}

function tagRank(tag) {
  const value = String(tag || "");
  const rank = DISPLAY_TAG_PREFIXES.findIndex((prefix) => value.startsWith(prefix));
  return rank === -1 ? DISPLAY_TAG_PREFIXES.length : rank;
}

function obsidianURI(item) {
  if (!item.note_path) return "";
  const vault = encodeURIComponent(state.candidates.vault || "");
  const file = encodeURIComponent(item.note_path);
  return `obsidian://open?vault=${vault}&file=${file}`;
}

function heatClass(n) {
  if (n <= 0) return "";
  if (n <= 2) return "heat1";
  if (n <= 5) return "heat2";
  if (n <= 9) return "heat3";
  return "heat4";
}

export function updateDatePill() {
  $("#datePill").textContent = state.dateFilter || state.candidates.date || "—";
}

export function openCalendar() {
  const dates = Object.keys(state.calendarDays).sort();
  state.calendarShown = dates.length ? new Date(`${dates[dates.length - 1]}T00:00:00`) : new Date();
  renderCalendar();
  $("#calOverlay").classList.add("show");
}

export function closeCalendar() {
  $("#calOverlay").classList.remove("show");
}

export function renderCalendar() {
  const y = state.calendarShown.getFullYear();
  const m = state.calendarShown.getMonth();
  $("#calTitle").textContent = `${y} 年 ${m + 1} 月`;

  const first = new Date(y, m, 1);
  const days = new Date(y, m + 1, 0).getDate();
  const today = ymd(new Date());
  let html = ["日", "一", "二", "三", "四", "五", "六"]
    .map((d) => `<div class="cal-dow">${d}</div>`)
    .join("");

  for (let i = 0; i < first.getDay(); i++) html += `<div class="cal-cell cal-off"></div>`;
  for (let d = 1; d <= days; d++) {
    const key = `${y}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const info = state.calendarDays[key];
    const n = info ? info.count : 0;
    const clickable = info && (info.has_candidates || info.report);
    const cls = ["cal-cell"];
    if (clickable) cls.push("has"); else cls.push("cal-off");
    if (n > 0) cls.push(heatClass(n));
    if (key === state.dateFilter) cls.push("sel");
    if (key === today) cls.push("today");
    const title = info ? `${n} 篇${info.report && !info.has_candidates ? "（仅日报）" : ""}` : "";
    const action = clickable ? ` data-action="pick-date" data-date="${esc(key)}"` : "";
    html += `<div class="${cls.join(" ")}" title="${esc(title)}"${action}>${d}</div>`;
  }

  $("#calGrid").innerHTML = html;
}

export function updateTriageSubtitle() {
  const sub = $("#view-daily .sub");
  if (!sub) return;
  if (!state.dateFilter) sub.textContent = "显示全部历史候选。";
  else if (state.dateFilter === todayStr()) sub.textContent = "勾选感兴趣的论文，默认先读直觉；感兴趣再精读入库。";
  else sub.textContent = `正在查看 ${state.dateFilter} 的论文（右上角日历可切换 / 回到今天）。`;
}

export function renderConfChips() {
  // 统计当日（dateFilter 范围内）每个 conf/source 的可见候选数
  const items = (state.candidates.items || []).filter((it) =>
    ["digested", "screened", "extending", "extended"].includes(it.status)
    && (!state.dateFilter || it.date_added === state.dateFilter)
  );
  const counts = {};
  for (const it of items) {
    const k = it.conf || it.source || "";
    if (!k) continue;
    counts[k] = (counts[k] || 0) + 1;
  }
  const all = Object.keys(counts).sort();

  // trigger 按钮：显示选中状态 + 总数
  const trigger = $("#confTrigger");
  const label = $("#confLabel");
  if (trigger && label) {
    if (state.confFilter) {
      label.textContent = state.confFilter;
      trigger.classList.add("has-filter");
    } else {
      label.textContent = "来源";
      trigger.classList.remove("has-filter");
    }
  }

  // 下拉内容
  const pop = $("#confPop");
  if (!pop) return;
  if (!all.length) {
    pop.innerHTML = `<div class="conf-opt" style="opacity:.5;cursor:default">暂无来源</div>`;
    return;
  }
  const allOn = !state.confFilter;
  const rows = [
    `<div class="conf-opt ${allOn ? "on" : ""}" data-action="set-conf-filter" data-conf="">
       <span class="dot">${allOn ? "✓" : ""}</span>
       <span class="label">全部来源</span>
       <span class="num">${items.length}</span>
     </div>`,
    `<hr>`,
    ...all.map((c) => {
      const on = state.confFilter === c;
      return `<div class="conf-opt ${on ? "on" : ""}" data-action="set-conf-filter" data-conf="${esc(c)}">
        <span class="dot">${on ? "✓" : ""}</span>
        <span class="label">${esc(c)}</span>
        <span class="num">${counts[c]}</span>
      </div>`;
    }),
  ];
  pop.innerHTML = rows.join("");
  pop.style.display = state.confMenuOpen ? "block" : "none";
}

function visibleByDate() {
  return (state.candidates.items || []).filter((it) =>
    ["digested", "screened", "extending", "extended"].includes(it.status)
    && (!state.dateFilter || it.date_added === state.dateFilter)
    && (!state.confFilter || (it.conf || it.source) === state.confFilter)
  );
}

export function updateFilterChipsCounts() {
  // 在当前日期/来源过滤下，给每个 tier chip 写计数
  const base = visibleByDate();
  const counts = { all: base.length, strong: 0, edge: 0, extended: 0, failed: 0 };
  for (const it of base) {
    if (it.tier === "strong") counts.strong++;
    if (it.tier === "edge") counts.edge++;
    if (it.status === "extended") counts.extended++;
    if (it.status === "failed") counts.failed++;
  }
  document.querySelectorAll("[data-tier-count]").forEach((el) => {
    const k = el.dataset.tierCount;
    el.textContent = counts[k] ?? 0;
  });
}

export function renderTriage() {
  const box = $("#cards");
  const items = visibleItems();
  if (!items.length) {
    let msg = "今日暂无候选。运行 run_daily.sh 抓取并筛选。";
    if (state.dateFilter && state.dateFilter !== todayStr()) {
      const info = state.calendarDays[state.dateFilter];
      if (info && info.report) {
        const uri = `obsidian://open?vault=${encodeURIComponent(state.calendarVault)}&file=${encodeURIComponent(info.report)}`;
        msg = `${esc(state.dateFilter)} 的候选数据已不在库中，但当天有日报：<br><a class="open-note" href="${esc(uri)}">📄 在 Obsidian 打开 ${esc(state.dateFilter)} 日报</a>`;
      } else {
        msg = `${esc(state.dateFilter)} 没有论文记录。`;
      }
    }
    box.innerHTML = `<div class="empty">${msg}</div>`;
    updateBar();
    return;
  }

  let html = "";
  for (const [group, list] of groupByDomain(items)) {
    html += `<div class="group-label">${esc(group)} · ${list.length}</div>`;
    for (const item of list) html += cardHTML(item);
  }
  box.innerHTML = html;
  updateBar();
  updateFilterChipsCounts();
  flashCardIfNeeded();
}

// ---------- Library 视图渲染 ----------
const FACET_LABEL = { domain: "领域", task: "任务", approach: "方法", property: "属性", artifact: "产物" };
const SORT_OPTIONS = [["date", "最新"], ["citations", "被引最多"], ["area", "按领域"], ["unread", "未读优先"]];

export function renderLibrary() {
  const box = $("#libCards");
  if (!box) return;
  const items = visibleItems();
  if (!items.length) {
    box.innerHTML = `<div class="empty">没有符合当前筛选的论文。</div>`;
    return;
  }
  let html = "";
  if (state.sort === "area") {
    for (const [g, list] of groupByDomain(items)) {
      html += `<div class="group-label">${esc(g)} · ${list.length}</div>`;
      for (const it of list) html += cardHTML(it, "library");
    }
  } else {
    html += `<div class="group-label">${items.length} 篇</div>`;
    for (const it of items) html += cardHTML(it, "library");
  }
  box.innerHTML = html;
  flashCardIfNeeded();
}

export function renderStageChips() {
  const base = libraryBase();
  const counts = { all: base.length, raw: 0, tldr: 0, intuition: 0, extend: 0 };
  for (const it of base) {
    const s = itemStage(it) || "raw";
    if (counts[s] != null) counts[s]++;
  }
  document.querySelectorAll("[data-stage-count]").forEach((el) => {
    el.textContent = counts[el.dataset.stageCount] ?? 0;
  });
  document.querySelectorAll(".chip[data-stage]").forEach((c) => {
    c.classList.toggle("active", c.dataset.stage === state.stageFilter);
  });
}

function itemsExceptDim(exceptDim) {
  // 用于 facet 计数：套用 stage + 来源 + 其它维度 facet，唯独不套本维度
  return libraryBase().filter((it) => {
    if (state.stageFilter !== "all" && (itemStage(it) || "raw") !== state.stageFilter) return false;
    if (state.confFilter && (it.conf || it.source) !== state.confFilter) return false;
    for (const d of FACET_DIMS) {
      if (d === exceptDim) continue;
      const sel = state.facets[d] || [];
      if (!sel.length) continue;
      const tags = itemFacetTags(it, d);
      if (!sel.some((s) => tags.includes(s))) return false;
    }
    return true;
  });
}

export function renderFacets() {
  for (const dim of FACET_DIMS) {
    const host = $(`#facet-${dim}`);
    if (!host) continue;
    const pool = itemsExceptDim(dim);
    const counts = {};
    for (const it of pool) for (const t of itemFacetTags(it, dim)) counts[t] = (counts[t] || 0) + 1;
    const values = Object.keys(counts).sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));
    const sel = state.facets[dim] || [];
    const open = state.facetMenuOpen === dim;
    const hasSel = sel.length > 0;
    const label = hasSel ? `${FACET_LABEL[dim]} · ${sel.length}` : FACET_LABEL[dim];
    let rows;
    if (!values.length) {
      rows = `<div class="conf-opt" style="opacity:.5;cursor:default">暂无</div>`;
    } else {
      rows = values.map((t) => {
        const on = sel.includes(t);
        const short = t.slice(dim.length + 1);
        return `<div class="conf-opt ${on ? "on" : ""}" data-action="toggle-facet" data-dim="${dim}" data-tag="${esc(t)}">
          <span class="dot">${on ? "✓" : ""}</span>
          <span class="tagname">${esc(short)}</span>
          <span class="num">${counts[t]}</span>
        </div>`;
      }).join("");
    }
    host.innerHTML = `
      <button class="chip conf-trigger ${hasSel ? "has-filter" : ""}" data-action="toggle-facet-menu" data-dim="${dim}">
        <span>${esc(label)}</span><span class="chev">▾</span>
      </button>
      <div class="conf-pop facet-pop" style="display:${open ? "block" : "none"}">${rows}</div>`;
  }
  const clear = $("#facetClear");
  if (clear) clear.style.display = anyFacetActive() ? "inline-flex" : "none";
}

export function renderSortMenu() {
  const trigger = $("#sortTrigger");
  const label = $("#sortLabel");
  const pop = $("#sortPop");
  if (!trigger || !pop) return;
  const cur = SORT_OPTIONS.find(([k]) => k === state.sort) || SORT_OPTIONS[0];
  if (label) label.textContent = `排序：${cur[1]}`;
  pop.innerHTML = SORT_OPTIONS.map(([k, l]) => {
    const on = state.sort === k;
    return `<div class="conf-opt ${on ? "on" : ""}" data-action="set-sort" data-sort="${k}">
      <span class="dot">${on ? "✓" : ""}</span><span class="label">${l}</span>
    </div>`;
  }).join("");
  pop.style.display = state.sortMenuOpen ? "block" : "none";
}

function flashCardIfNeeded() {
  const id = state.flashId;
  if (!id) return;
  const el = document.getElementById(`c-${id}`);
  if (!el) return;
  state.flashId = null;
  // 滚动到视口中央，再触发高亮动画
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.remove("flash");
  // 强制 reflow 让 .flash 重新应用（防止同一卡片连续闪两次时失效）
  void el.offsetWidth;
  el.classList.add("flash");
  setTimeout(() => el.classList.remove("flash"), 2400);
}

const STAGE_LABEL = { raw: "抓取", tldr: "TL;DR", intuition: "直觉", extend: "精读" };
const INFLIGHT_LABEL = { deepening: "直觉生成中…", extending: "精读扩写中…", appending: "公式续写中…" };

function stageBadgeHTML(item) {
  const key = itemStage(item) || "raw";
  return `<span class="stagebadge ${key}">${STAGE_LABEL[key] || key}</span>`;
}

// 只有"触发生成"的动作才配按钮；"打开笔记"是低调操作，走 meta 行的文字链接。
function cardActions(item) {
  if (INFLIGHT_LABEL[item.status]) {
    return `<button class="act-btn" disabled>${INFLIGHT_LABEL[item.status]}</button>`;
  }
  const stage = itemStage(item);
  if (stage === "extend") return "";  // 已完整，无需按钮，打开走 meta 链接
  if (stage === "intuition") {
    return `<button class="act-btn primary" data-action="extend-append" data-id="${esc(item.id)}">深挖公式 →</button>`;
  }
  // raw / tldr：还没落任何笔记
  return `<button class="act-btn primary" data-action="deepen-one" data-id="${esc(item.id)}">读直觉 →</button>
          <button class="act-btn ghost" data-action="extend-one" data-id="${esc(item.id)}">直接精读</button>`;
}

function cardHTML(item, view = "daily") {
  const library = view === "library";
  const selected = state.selected.has(item.id);
  let stateClass = "";
  if (["extending", "deepening", "appending"].includes(item.status)) stateClass = "extending";
  else if (item.status === "extended") stateClass = item.read ? "ext-read" : "ext-unread";
  else if (item.status === "failed") stateClass = "failed";
  else if (item.status === "ignored") stateClass = "muted";

  const tags = displayTags(item.tags_suggested)
    .map((tag) => `<span class="${tagClass(tag)}">${esc(tag)}</span>`)
    .join("");
  const uri = obsidianURI(item);
  const openLink = uri ? `<a class="open-note" href="${esc(uri)}">📄 在 Obsidian 打开</a>` : "";
  let spill = "";
  if (INFLIGHT_LABEL[item.status]) spill = `<span class="spill extending">${INFLIGHT_LABEL[item.status]}</span>`;
  else if (item.status === "extended") {
    spill = item.read ? `<span class="spill read">✓ 已读</span>` : `<span class="spill unread">● 未读</span>`;
  } else if (item.status === "failed") {
    spill = `<span class="spill failed">⚠ 扩写失败</span>`;
  }
  const metaExtra = item.status === "extended"
    ? ` · 已入库${openLink ? ` · ${openLink}` : ""}`
    : item.status === "ignored" ? " · 已忽略" : "";
  const forumLink = item.forum_url
    ? ` · <a class="open-note" href="${esc(item.forum_url)}" target="_blank">OpenReview</a>`
    : "";
  const arxivLink = item.arxiv_url
    ? ` · <a class="open-note" href="${esc(item.arxiv_url)}" target="_blank">arXiv</a>`
    : "";
  const cite = (item.citations != null && item.citations > 0)
    ? ` · <span class="cite">✦ 被引 ${item.citations}</span>` : "";
  const checked = selected || item.status === "extended" ? "✓" : "";

  const failBlock = item.status === "failed"
    ? `<div class="fail-box">
         <div class="fail-msg">${esc(item.extend_error || "扩写失败，原因未知")}</div>
         <div class="fail-actions">
           <button class="fail-btn" data-action="view-log" data-id="${esc(item.id)}">查看日志</button>
           <button class="fail-btn retry" data-action="retry-extend" data-id="${esc(item.id)}">重新扩写</button>
         </div>
       </div>`
    : "";

  // library：无勾选框，标题左对齐；daily：保留勾选框
  const lead = library
    ? ""
    : `<div class="checkbox" data-action="toggle-card" data-id="${esc(item.id)}">${checked}</div>`;
  const pad = library ? ' style="padding-left:0"' : "";
  const acts = library ? cardActions(item) : "";
  const actions = acts ? `<div class="card-actions">${acts}</div>` : "";

  return `
  <div class="card ${selected ? "sel" : ""} ${stateClass}" id="c-${esc(item.id)}">
    <div class="card-head">
      ${lead}
      <div class="card-title"><a href="${esc(item.url)}" target="_blank">${esc(item.title)}</a></div>
      <div class="pills">
        ${library ? stageBadgeHTML(item) : ""}
        ${item.tier ? `<span class="tier ${esc(item.tier)}">${esc(item.tier)}</span>` : ""}
        ${spill}
      </div>
    </div>
    <div class="tldr"${pad}>${mdBold(item.tldr || "")}</div>
    ${item.reason && !library ? `<div class="reason">${esc(item.reason)}</div>` : ""}
    ${failBlock}
    <div class="tags"${pad}>${tags}</div>
    <div class="meta"${pad}>${esc(item.id)} · ${esc((item.conf || item.source || "").toUpperCase())}${cite}${metaExtra}${forumLink}${arxivLink}</div>
    ${actions}
  </div>`;
}

export function updateBar() {
  $("#selCount").textContent = state.selected.size;
  $("#actionbar").classList.toggle("show", state.selected.size > 0);
}

export function updateFilterChips() {
  document.querySelectorAll(".chip[data-filter]").forEach((chip) => {
    chip.classList.toggle("active", chip.dataset.filter === state.filter);
  });
}

export function switchView(view) {
  // 兼容旧的 "triage" 别名 → daily
  if (view === "triage") view = "daily";
  state.view = view;
  document.querySelectorAll(".tab[data-view]").forEach((tab) => {
    tab.classList.toggle("active", tab.dataset.view === view);
  });
  $("#view-library").style.display = view === "library" ? "block" : "none";
  $("#view-daily").style.display = view === "daily" ? "block" : "none";
  $("#view-dashboard").style.display = view === "dashboard" ? "block" : "none";
  $("#view-taxonomy").style.display = view === "taxonomy" ? "block" : "none";
}

export function dashboardVisible() {
  return $("#view-dashboard").style.display !== "none";
}

export function renderDash(stats) {
  const bars = (obj = {}, cls = "") => {
    const values = Object.values(obj);
    const max = Math.max(1, ...values);
    return Object.entries(obj).map(([key, value]) => `
      <div class="bar-row">
        <div class="bar-name">${esc(key)}</div>
        <div class="bar-track"><div class="bar-fill ${cls}" style="width:${value / max * 100}%"></div></div>
        <div class="bar-val">${value}</div>
      </div>`).join("");
  };
  const cs = stats.candidates_status || {};
  const st = stats.by_stage || {};
  const STAGE_ZH = { raw: "抓取", tldr: "TL;DR", intuition: "直觉", extend: "精读" };
  const stageBars = {};
  for (const k of ["raw", "tldr", "intuition", "extend"]) stageBars[STAGE_ZH[k]] = st[k] || 0;
  $("#dash").innerHTML = `
    <div class="stat-grid">
      <div class="stat black"><div class="num">${stats.papers_total}</div><div class="lbl">精读库总数</div></div>
      <div class="stat"><div class="num">${stats.papers_recent7d}</div><div class="lbl">近 7 天新增</div></div>
      <div class="stat"><div class="num">${(st.tldr || 0) + (st.raw || 0)}</div><div class="lbl">待深入（TL;DR/抓取）</div></div>
      <div class="stat"><div class="num">${stats.cited_count ?? 0}</div><div class="lbl">有引用数据</div></div>
    </div>
    <div class="panel"><h3>阅读深度 stage</h3>${bars(stageBars, "clay")}</div>
    <div class="panel"><h3>领域分布（文件夹）</h3>${bars(stats.by_folder)}</div>
    <div class="panel"><h3>方法路线 approach/*</h3>${bars(stats.top_approaches || stats.top_methods, "clay")}</div>
  `;
}

export function toast(message) {
  const t = $("#toast");
  t.textContent = message;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3500);
}
