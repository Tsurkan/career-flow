(() => {
  const STORAGE_KEY = "profile.panelFoldState.v1";
  const readState = () => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_error) {
      return {};
    }
  };
  const writeState = (state) => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (_error) {
      // Ignore storage write errors.
    }
  };
  const syncFoldHint = (details) => {
    const summary = details.querySelector(".panel-summary");
    if (!summary) return;
    const expandTitle = summary.dataset.expandTitle;
    const collapseTitle = summary.dataset.collapseTitle;
    if (expandTitle === undefined || collapseTitle === undefined) {
      throw new Error("Missing profile fold title config");
    }
    summary.title = details.open ? collapseTitle : expandTitle;
  };
  const savedState = readState();
  document.querySelectorAll(".panel-fold").forEach((details) => {
    const foldId = details.dataset.foldId || "";
    if (foldId && Object.prototype.hasOwnProperty.call(savedState, foldId)) {
      details.open = Boolean(savedState[foldId]);
    }
    syncFoldHint(details);
    details.addEventListener("toggle", () => {
      syncFoldHint(details);
      if (!foldId) return;
      savedState[foldId] = details.open;
      writeState(savedState);
    });
  });
})();
