/* Interactive KV cache & quantization memory calculator. Strict CSP compliant. */
"use strict";

(() => {
  const root = document.getElementById("kv-demo");
  if (!root) return;

  // Baseline GQA layers with 8 KV heads * 128 head_dim (2 [K+V] tensors).
  const MODEL_SPECS = {
    8:  { params: 8.0,  layers: 32 },
    14: { params: 14.0, layers: 40 },
    32: { params: 32.0, layers: 64 },
    70: { params: 70.0, layers: 80 },
  };
  const W_BYTES = { fp16: 2.0, q8: 1.05, q4: 0.55 };
  const W_LABEL = { fp16: "FP16 (16-bit)", q8: "Q8 (8-bit)", q4: "Q4 (4-bit)" };
  const K_BYTES = { fp16: 2.0, q8: 1.0 };
  const K_LABEL = { fp16: "FP16", q8: "Q8 (quantized)" };
  const CTX_STEPS = [4096, 8192, 16384, 32768, 65536, 131072];
  const CTX_LABEL = ["4K", "8K", "16K", "32K", "64K", "128K"];

  const state = { size: 32, wprec: "q4", ctxIdx: 3, kprec: "fp16" };

  const el = (id) => document.getElementById(id);

  function hardwareTier(totalGb) {
    if (totalGb <= 14) return { label: "Laptop ≤16 GB", warn: false };
    if (totalGb <= 54) return { label: "Workstation 32–64 GB", warn: false };
    if (totalGb <= 112) return { label: "High-Memory 96–128 GB+", warn: false };
    return { label: "Server / Multi-GPU", warn: true };
  }

  function update() {
    const spec = MODEL_SPECS[state.size];
    const tokens = CTX_STEPS[state.ctxIdx];
    const weightsGb = spec.params * W_BYTES[state.wprec];
    // 2 (K and V) * layers * 8 kv_heads * 128 dim * bytes_per_elem * tokens / 1e9
    const kvGb = (2 * spec.layers * 8 * 128 * K_BYTES[state.kprec] * tokens) / 1e9;
    const rawGb = weightsGb + kvGb;
    const totalGb = rawGb * 1.15;
    const kvPct = rawGb > 0 ? Math.round((kvGb / rawGb) * 100) : 0;
    const tier = hardwareTier(totalGb);

    el("kv-size-val").textContent = `${state.size}B`;
    el("kv-wprec-val").textContent = W_LABEL[state.wprec];
    el("kv-ctx-val").textContent = `${CTX_LABEL[state.ctxIdx]} tokens`;
    el("kv-ctx").setAttribute("aria-valuetext", `${CTX_LABEL[state.ctxIdx]} tokens`);
    el("kv-kprec-val").textContent = K_LABEL[state.kprec];

    el("kv-out-w").textContent = `${weightsGb.toFixed(1)} GB`;
    el("kv-out-kv").textContent = `${kvGb.toFixed(1)} GB`;
    el("kv-out-total").textContent = `${totalGb.toFixed(1)} GB`;
    el("kv-out-share").textContent = `${kvPct}%`;

    const tierEl = el("kv-tier");
    tierEl.textContent = tier.label;
    tierEl.classList.toggle("warn", tier.warn);

    // Scale stacked bar against 128 GB ceiling (capped cleanly inside viewBox=600)
    const maxScale = Math.max(128, totalGb);
    const barW = Math.round((weightsGb / maxScale) * 600);
    const barKv = Math.max(kvGb > 0.1 ? 3 : 0, Math.round((kvGb / maxScale) * 600));
    el("kv-bar-w").setAttribute("width", String(Math.min(600, barW)));
    el("kv-bar-kv").setAttribute("x", String(Math.min(600, barW)));
    el("kv-bar-kv").setAttribute("width", String(Math.max(0, Math.min(600 - barW, barKv))));
    el("kv-bar-svg").setAttribute(
      "aria-label",
      `Memory bar: ${weightsGb.toFixed(1)} GB weights and ${kvGb.toFixed(1)} GB KV cache out of ${Math.round(maxScale)} GB scale`,
    );
    el("kv-scale-lbl").textContent = `Scale: 0–${Math.round(maxScale)} GB`;

    const advice = kvPct >= 35
      ? `At ${CTX_LABEL[state.ctxIdx]} context, the KV cache consumes ${kvPct}% of active tensor memory — quantizing KV to Q8 or capping context dramatically reduces memory pressure.`
      : `Weights dominate memory here (${100 - kvPct}%). Dropping weight precision yields the biggest memory and token-throughput win.`;
    el("kv-note").textContent = advice;
  }

  function bindPills(containerId, attr, key) {
    const group = el(containerId);
    if (!group) return;
    group.addEventListener("click", (e) => {
      const btn = e.target.closest(`button[${attr}]`);
      if (!btn) return;
      const val = btn.getAttribute(attr);
      state[key] = key === "size" ? Number(val) : val;
      for (const b of group.querySelectorAll(`button[${attr}]`)) {
        const on = b === btn;
        b.classList.toggle("on", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      }
      update();
    });
  }

  bindPills("kv-size-pills", "data-size", "size");
  bindPills("kv-wprec-pills", "data-wprec", "wprec");
  bindPills("kv-kprec-pills", "data-kprec", "kprec");

  el("kv-ctx").value = String(state.ctxIdx);
  el("kv-ctx").addEventListener("input", (e) => {
    state.ctxIdx = Number(e.target.value);
    update();
  });

  update();
})();
