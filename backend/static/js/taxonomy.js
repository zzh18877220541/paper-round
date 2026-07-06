import { state, visibleTaxonomy } from "./state.js";
import { esc } from "./render.js";

const $ = (selector) => document.querySelector(selector);

const HINT_LABEL = {
  "already-active": "已生效",
  "alias-or-compose": "建议归并",
  "create-or-reject": "新建或拒绝",
  wait: "观望",
};

export function updateTaxBadge() {
  const badge = $("#taxBadge");
  if (!badge) return;
  // 提醒数：有建议归并 / 待定夺的候选
  const n = (state.taxonomy.items || []).filter(
    (it) => it.decision_hint === "alias-or-compose" || it.decision_hint === "create-or-reject"
  ).length;
  badge.textContent = n;
  badge.style.display = n > 0 ? "inline-grid" : "none";
}

export function updateTaxFilterChips() {
  document.querySelectorAll(".chip[data-tax-filter]").forEach((chip) => {
    chip.classList.toggle("active", chip.dataset.taxFilter === state.taxFilter);
  });
}

function defaultDecision(item) {
  const local = state.taxDecisions[item.key];
  if (local) return local;
  const targets = (item.suggested_targets || []).map((s) => s.tag);
  if (item.decision_hint === "alias-or-compose" && targets.length) {
    return { decision: "alias", target_tags: [targets[0]] };
  }
  return { decision: "", target_tags: [] };
}

function controlsHTML(item) {
  const d = defaultDecision(item);
  const seg = (value, label, danger = false) =>
    `<button class="${d.decision === value ? "on" : ""} ${danger ? "danger" : ""}" data-action="tax-set-decision" data-key="${esc(item.key)}" data-decision="${value}">${label}</button>`;

  const suggestions = item.suggested_targets || [];
  // 目标输入：alias/compose/create 时显示；预填建议或本地值
  const showTarget = ["alias", "compose", "create"].includes(d.decision);
  const targetVal = (d.target_tags || []).join(", ");
  const placeholder = d.decision === "create" ? `${item.dimension || "domain"}/新标签` : "domain/xxx, task/xxx";
  const targetInput = showTarget
    ? `<input class="tax-target" data-action="tax-set-target" data-key="${esc(item.key)}" value="${esc(targetVal)}" placeholder="${esc(placeholder)}" />`
    : "";

  const canApply = d.decision === "reject" || ((d.target_tags || []).filter(Boolean).length > 0);
  const apply = `<button class="tax-apply" data-action="tax-apply" data-key="${esc(item.key)}" ${canApply ? "" : "disabled"}>应用</button>`;

  let suggest = "";
  if (suggestions.length && d.decision !== "reject") {
    suggest = `<span class="tax-suggest">建议：` +
      suggestions.map((s) => `<b data-action="tax-pick-target" data-key="${esc(item.key)}" data-tag="${esc(s.tag)}">${esc(s.tag)}</b> (${s.score})`).join(" · ") +
      `</span>`;
  }

  const aiReason = d.ai && d.reason
    ? `<div class="tax-ai-reason"><span class="ai-tag">AI</span> ${esc(d.reason)}</div>`
    : "";

  return `
    <div class="tax-controls">
      <div class="seg">
        ${seg("alias", "归并")}
        ${seg("compose", "组合")}
        ${seg("create", "新建")}
        ${seg("reject", "拒绝", true)}
      </div>
      ${targetInput}
      ${apply}
      ${suggest}
    </div>
    ${aiReason}`;
}

function cardHTML(item) {
  const hint = item.decision_hint || "wait";
  const sources = (item.source_tags || []).map((t) => `<code>${esc(t)}</code>`).join(" ") || "-";
  const examples = item.examples || [];
  const reasons = (item.reasons || []).slice(0, 2).join("；");

  const exampleHTML = examples.slice(0, 6).map((ex) => {
    const id = ex.id || "";
    const title = ex.title || "";
    if (!id) return `<div class="tax-ex-row">${esc(title)}</div>`;
    return `<div class="tax-ex-row"><a class="tax-ex" data-action="tax-jump-paper" data-id="${esc(id)}" data-title="${esc(title)}" title="跳转到该论文">${esc(id)}${title ? " · " + esc(title) : ""}</a></div>`;
  }).join("");

  return `
  <div class="tax-card" id="tax-${esc(item.key)}">
    <div class="tax-head">
      <span class="tax-tag">${esc(item.candidate_tag || item.key)}</span>
      <span class="tax-count">×${item.count || 0}</span>
      <span class="tax-hint ${esc(hint)}">${esc(HINT_LABEL[hint] || hint)}</span>
    </div>
    <div class="tax-meta">
      <span class="k">维度</span> ${esc(item.dimension || "?")} ·
      <span class="k">来源</span> ${sources}
      ${reasons ? `<br><span class="k">原因</span> ${esc(reasons)}` : ""}
    </div>
    ${exampleHTML ? `<div class="tax-examples">${exampleHTML}</div>` : ""}
    ${controlsHTML(item)}
  </div>`;
}

export function renderTaxonomy() {
  updateTaxBadge();
  updateTaxFilterChips();
  const box = $("#taxCards");
  if (!box) return;
  const items = visibleTaxonomy();
  if (!items.length) {
    box.innerHTML = `<div class="empty">没有待审标签候选。运行 run_daily.sh 后会自动积累。</div>`;
    return;
  }
  box.innerHTML = items.map(cardHTML).join("");
}
