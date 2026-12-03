/* AlpLab Learn index search & topic filter. Strict CSP compliant. */
"use strict";

(() => {
  const qInput = document.getElementById("l-q");
  const topicBar = document.getElementById("l-topics");
  const list = document.getElementById("l-list");
  const countEl = document.getElementById("l-count");
  if (!list || !qInput || !topicBar) return;

  const cards = Array.from(list.querySelectorAll("li.post-card"));
  let activeTopic = "";
  let query = qInput.value || "";

  let emptyEl = document.createElement("li");
  emptyEl.className = "empty-note";
  emptyEl.hidden = true;
  emptyEl.textContent = "No explainers match this filter.";
  if (cards.length) list.appendChild(emptyEl);

  function applyFilter() {
    const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const card of cards) {
      const topic = card.dataset.topic || "";
      const hay = card.dataset.search || "";
      const topicOk = !activeTopic || topic === activeTopic;
      const textOk = terms.every((t) => hay.includes(t));
      const match = topicOk && textOk;
      card.hidden = !match;
      if (match) shown += 1;
    }
    if (cards.length) {
      emptyEl.hidden = shown > 0;
    }
    if (countEl) {
      countEl.textContent = `${shown} explainer${shown === 1 ? "" : "s"}`;
    }
  }

  qInput.addEventListener("input", (e) => {
    query = e.target.value;
    applyFilter();
  });

  topicBar.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-topic]");
    if (!btn) return;
    activeTopic = btn.dataset.topic || "";
    for (const b of topicBar.querySelectorAll("button[data-topic]")) {
      const on = b === btn;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    }
    applyFilter();
  });

  window.addEventListener("keydown", (e) => {
    const t = e.target;
    const tag = (t && t.tagName) || "";
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "/" && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT" && !(t && t.isContentEditable)) {
      e.preventDefault();
      qInput.focus();
    } else if (e.key === "Escape" && document.activeElement === qInput) {
      qInput.blur();
    }
  });

  if (cards.length && query) applyFilter();
})();
