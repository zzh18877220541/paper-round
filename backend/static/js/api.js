const API = "";

async function requestJson(path, options = {}) {
  const response = await fetch(API + path, options);
  let body = null;
  try {
    body = await response.json();
  } catch (_) {
    body = null;
  }
  if (!response.ok) {
    const detail = body && (body.detail || body.message);
    throw new Error(detail || `${response.status} ${response.statusText}`);
  }
  return body;
}

export const api = {
  config() {
    return requestJson("/api/config");
  },
  candidates() {
    return requestJson("/api/candidates");
  },
  calendar() {
    return requestJson("/api/calendar");
  },
  stats() {
    return requestJson("/api/stats");
  },
  extend(ids) {
    return requestJson("/api/extend", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids }),
    });
  },
  deepen(ids) {
    return requestJson("/api/deepen", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids }),
    });
  },
  extendAppend(id) {
    return requestJson(`/api/candidates/${encodeURIComponent(id)}/extend-append`, {
      method: "POST",
    });
  },
  extendLog(id) {
    return requestJson(`/api/candidates/${encodeURIComponent(id)}/extend-log`);
  },
  addCandidate(query) {
    return requestJson("/api/candidates/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query }),
    });
  },
  taxonomyReview() {
    return requestJson("/api/taxonomy/review");
  },
  taxonomyAiReview(keys = [], limit = 40) {
    return requestJson("/api/taxonomy/ai-review", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ keys, limit }),
    });
  },
  taxonomyDecide(decisions) {
    return requestJson("/api/taxonomy/decide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decisions }),
    });
  },
};
