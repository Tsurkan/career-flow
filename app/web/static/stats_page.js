(function () {
  const tabs = Array.from(document.querySelectorAll("[data-tab-target]"));
  const panels = Array.from(document.querySelectorAll("[data-tab-panel]"));
  if (!tabs.length || !panels.length) return;
  document.body.classList.add("js");

  function activate(tabId, options) {
    const shouldUpdateUrl = !!(options && options.updateUrl);
    panels.forEach((panel) => {
      const isActive = panel.id === tabId;
      panel.classList.toggle("active", isActive);
      panel.setAttribute("aria-hidden", isActive ? "false" : "true");
    });
    tabs.forEach((btn) => {
      const isActive = btn.getAttribute("data-tab-target") === tabId;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", isActive ? "true" : "false");
      btn.setAttribute("tabindex", isActive ? "0" : "-1");
    });
    if (!tabId || !shouldUpdateUrl) return;
    const hash = "#" + tabId;
    if (window.location.hash !== hash) history.replaceState(null, "", hash);
    try {
      localStorage.setItem("statsTab", tabId);
    } catch (_err) {}
  }

  function resolveInitial() {
    const fromHash = (window.location.hash || "").replace("#", "");
    if (fromHash && document.getElementById(fromHash)) return fromHash;
    try {
      const stored = localStorage.getItem("statsTab");
      if (stored && document.getElementById(stored)) return stored;
    } catch (_err) {}
    return tabs[0].getAttribute("data-tab-target");
  }

  tabs.forEach((btn) => {
    btn.addEventListener("click", () => activate(btn.getAttribute("data-tab-target"), { updateUrl: true }));
  });

  window.addEventListener("hashchange", () => {
    const current = resolveInitial();
    if (current) activate(current, { updateUrl: false });
  });

  const initial = resolveInitial();
  if (initial) activate(initial, { updateUrl: false });
})();
