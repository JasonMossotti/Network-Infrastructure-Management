// Tooltips on [data-tip], and the buttons that switch between two panels.
(function () {
  const tip = document.createElement("div");
  tip.id = "tip";
  document.body.append(tip);
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest && e.target.closest("[data-tip]");
    tip.style.display = el ? "block" : "none";
    if (!el) return;
    tip.textContent = el.dataset.tip;
    tip.style.left = Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 8) + "px";
    tip.style.top = Math.min(e.clientY + 14, innerHeight - tip.offsetHeight - 8) + "px";
  });
  for (const b of document.querySelectorAll("[data-panel]"))
    b.addEventListener("click", () => {
      for (const o of document.querySelectorAll("[data-panel]")) {
        o.setAttribute("aria-pressed", String(o === b));
        document.getElementById(o.dataset.panel).hidden = o !== b;
      }
    });
})();
