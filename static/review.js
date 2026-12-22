// Speeds up the review. Everything works without it.
(() => {
  const current = document.querySelector(".queue a[aria-current]");
  if (current) {
    const box = current.closest(".queue");
    box.scrollTop = current.offsetTop - box.clientHeight / 3;
  }

  // One submit per click. The server also refuses a second one.
  document.addEventListener("submit", (e) => {
    const b = e.target.querySelector("button");
    b.disabled = true;
    if (b.dataset.busy) b.textContent = b.dataset.busy;
  });
  addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });

  // J and K move. A and R only put the cursor on the control, so no single key can write to the CRM.
  const go = { j: "[data-next]", k: "[data-prev]" }, focus = { a: "#approve", r: "#reason" };
  document.addEventListener("keydown", (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey || e.target.closest("input, textarea, select")) return;
    const k = e.key.toLowerCase();
    if (go[k]) document.querySelector(go[k])?.click();
    const el = focus[k] && document.querySelector(focus[k]);
    if (el) { e.preventDefault(); el.focus(); }
  });
})();
