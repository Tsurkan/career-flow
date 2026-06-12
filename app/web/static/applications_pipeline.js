(function () {
  var cfgNode = document.getElementById("pipeline-page-config");
  if (!cfgNode) return;

  function requireConfig(name) {
    var value = cfgNode.dataset[name];
    if (value === undefined) throw new Error("Missing pipeline config: " + name);
    return value;
  }

  var countLabel = requireConfig("countLabel");
  var skipPromptText = requireConfig("skipPrompt");
  var enrichWaitingText = requireConfig("enrichWaiting");
  var enrichHttpErrorText = requireConfig("enrichHttpError");
  var enrichAllRunningText = requireConfig("enrichAllRunning");
  var enrichAllSummaryPrefix = requireConfig("enrichAllSummaryPrefix");
  var enrichAllSummaryTotalLabel = requireConfig("enrichAllSummaryTotal");
  var enrichAllSummaryOkLabel = requireConfig("enrichAllSummaryOk");
  var enrichAllSummaryFailedLabel = requireConfig("enrichAllSummaryFailed");
  var enrichAllSummaryBlockedLabel = requireConfig("enrichAllSummaryBlocked");
  var enrichAllSummarySkippedLabel = requireConfig("enrichAllSummarySkipped");
  var enrichSignalOkText = requireConfig("enrichSignalOk");
  var enrichSignalErrorText = requireConfig("enrichSignalError");
  var enrichSignalUnavailableText = requireConfig("enrichSignalUnavailable");
  var filterStorageKey = requireConfig("filterStorageKey");

  var countEl = document.getElementById("pipeline-count");
  var filtersForm = document.getElementById("pipelineFiltersForm");
  var filtersPanel = document.getElementById("pipelineFiltersPanel");
  var filtersToggleBtn = document.getElementById("togglePipelineFilters");
  var resetFiltersLink = document.getElementById("pipelineFiltersReset");
  var toggleBtn = document.getElementById("toggleManualRow");
  var enrichAllBtn = document.getElementById("enrichAllBtn");
  var enrichAllSummary = document.getElementById("enrichAllSummary");
  var cancelBtn = document.getElementById("cancelManualRow");
  var manualRow = document.getElementById("manual-inline-form");
  var manualForm = document.getElementById("manual-row-form");
  if (toggleBtn && manualRow) {
    function syncManualToggleIcon() {
      var open = window.getComputedStyle(manualRow).display !== "none";
      toggleBtn.setAttribute("title", open ? (toggleBtn.dataset.closeTitle || "") : (toggleBtn.dataset.openTitle || ""));
      toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
    }
    syncManualToggleIcon();
    toggleBtn.addEventListener("click", function () {
      var open = window.getComputedStyle(manualRow).display !== "none";
      manualRow.style.display = open ? "none" : "block";
      syncManualToggleIcon();
      if (!open) {
        var firstInput = manualRow.querySelector('input[type="text"], textarea, select');
        if (firstInput) firstInput.focus();
      }
    });
  }

  if (cancelBtn && manualRow) {
    cancelBtn.addEventListener("click", function () {
      manualRow.style.display = "none";
      if (toggleBtn) {
        toggleBtn.setAttribute("title", toggleBtn.dataset.openTitle || "");
        toggleBtn.setAttribute("aria-expanded", "false");
      }
      if (manualForm) manualForm.reset();
    });
  }

  function persistedFilterState() {
    try {
      var raw = window.localStorage.getItem(filterStorageKey);
      var parsed = raw ? JSON.parse(raw) : {};
      if (!parsed || typeof parsed !== "object") return {};
      return parsed;
    } catch (_err) {
      return {};
    }
  }

  function saveFilterState(state) {
    try {
      window.localStorage.setItem(filterStorageKey, JSON.stringify(state || {}));
    } catch (_err) {
      // Ignore storage failures and keep the current page usable.
    }
  }

  function clearFilterState() {
    try {
      window.localStorage.removeItem(filterStorageKey);
    } catch (_err) {
      // Ignore storage failures and keep the current page usable.
    }
  }

  function currentFilterState() {
    var params = new URLSearchParams(window.location.search || "");
    return {
      status: params.get("status") || "",
      source: params.get("source") || "",
      date_from: params.get("date_from") || "",
      date_to: params.get("date_to") || "",
      sort_by: params.get("sort_by") || "updated_at",
      sort_dir: params.get("sort_dir") || "desc",
    };
  }

  function hasMeaningfulFilterState(state) {
    if (!state || typeof state !== "object") return false;
    return !!(
      state.status ||
      state.source ||
      state.date_from ||
      state.date_to ||
      state.sort_by !== "updated_at" ||
      state.sort_dir !== "desc"
    );
  }

  (function syncPipelineFiltersState() {
    var params = new URLSearchParams(window.location.search || "");
    if (!params.toString()) {
      var stored = persistedFilterState();
      if (hasMeaningfulFilterState(stored)) {
        var redirectParams = new URLSearchParams();
        if (stored.status) redirectParams.set("status", stored.status);
        if (stored.source) redirectParams.set("source", stored.source);
        if (stored.date_from) redirectParams.set("date_from", stored.date_from);
        if (stored.date_to) redirectParams.set("date_to", stored.date_to);
        if (stored.sort_by && stored.sort_by !== "updated_at") redirectParams.set("sort_by", stored.sort_by);
        if (stored.sort_dir && stored.sort_dir !== "desc") redirectParams.set("sort_dir", stored.sort_dir);
        var query = redirectParams.toString();
        if (query) {
          window.location.replace(window.location.pathname + "?" + query);
          return;
        }
      }
      clearFilterState();
      return;
    }
    saveFilterState(currentFilterState());
  })();

  if (filtersForm) {
    filtersForm.addEventListener("submit", function () {
      var formData = new FormData(filtersForm);
      saveFilterState({
        status: String(formData.get("status") || ""),
        source: String(formData.get("source") || ""),
        date_from: String(formData.get("date_from") || ""),
        date_to: String(formData.get("date_to") || ""),
        sort_by: String(formData.get("sort_by") || "updated_at"),
        sort_dir: String(formData.get("sort_dir") || "desc"),
      });
    });
  }

  if (resetFiltersLink) {
    resetFiltersLink.addEventListener("click", function () {
      clearFilterState();
    });
  }

  if (filtersToggleBtn && filtersPanel) {
    filtersToggleBtn.addEventListener("click", function () {
      var willOpen = filtersPanel.hasAttribute("hidden");
      if (willOpen) {
        filtersPanel.removeAttribute("hidden");
      } else {
        filtersPanel.setAttribute("hidden", "");
      }
      filtersToggleBtn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    });
  }

  function adjustCount(delta) {
    if (!countEl) return;
    var current = parseInt(countEl.getAttribute("data-count") || "0", 10);
    if (isNaN(current)) current = 0;
    current = Math.max(0, current + delta);
    countEl.setAttribute("data-count", String(current));
    countEl.textContent = countLabel + ": " + String(current);
  }

  function renderBulkSummary(summary) {
    if (!enrichAllSummary) return;
    if (!summary) {
      enrichAllSummary.textContent = "";
      return;
    }
    enrichAllSummary.textContent =
      enrichAllSummaryPrefix +
      ": " +
      enrichAllSummaryTotalLabel + "=" + String(summary.total || 0) +
      ", " +
      enrichAllSummaryOkLabel + "=" + String(summary.ok) +
      ", " +
      enrichAllSummaryFailedLabel + "=" + String(summary.failed) +
      ", " +
      enrichAllSummaryBlockedLabel + "=" + String(summary.blocked) +
      ", " +
      enrichAllSummarySkippedLabel + "=" + String(summary.skipped);
  }

  function updateEnrichSignal(itemId, kind, text) {
    if (!itemId) return;
    var node = document.querySelector('[data-enrich-signal="' + itemId + '"]');
    if (!node) return;
    node.classList.remove("ok", "warn", "danger", "neutral");
    if (kind) {
      node.classList.add(kind);
    }
    node.textContent = text || "";
  }

  var skipForms = document.querySelectorAll('form[data-skip-prompt="1"]');
  skipForms.forEach(function (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var reason = window.prompt(skipPromptText, "");
      if (reason === null) return;

      var field = form.querySelector('input[name="reason"]');
      if (field) {
        field.value = String(reason || "").trim();
      }

      var body = new URLSearchParams(new FormData(form));
      body.delete("next");
      fetch(form.getAttribute("action") || window.location.pathname, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString(),
      })
        .then(function (resp) {
          if (!resp.ok) throw new Error("HTTP " + resp.status);
          return resp.json();
        })
        .then(function () {
          var row = form.closest("tr");
          if (row && row.parentNode) {
            row.parentNode.removeChild(row);
            adjustCount(-1);
          }
        })
        .catch(function () {
          // Keep current row unchanged; user can retry.
        });
    });
  });

  var enrichForms = document.querySelectorAll('form[data-enrich-form="1"]');

  function submitEnrichForm(form) {
    var btn = form.querySelector('button[data-enrich-btn="1"]');
    var itemId = form.getAttribute("data-item-id") || "";
    if (!btn || btn.disabled) {
      return Promise.resolve({ submitted: false, status: "skipped", error: "" });
    }
    var originalLabel = btn.textContent;
    var originalTitle = btn.getAttribute("title") || "";
    var finalTitle = originalTitle;
    btn.disabled = true;
    btn.textContent = enrichWaitingText;
    btn.setAttribute("title", enrichWaitingText);
    updateEnrichSignal(itemId, "warn", enrichWaitingText);

    var body = new URLSearchParams(new FormData(form));
    body.delete("next");

    return fetch(form.getAttribute("action") || window.location.pathname, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: body.toString(),
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        return resp.json();
      })
      .then(function (payload) {
        var status = String((payload && payload.status) || "").toLowerCase();
        var err = String((payload && payload.error) || "").trim();
        if (status === "ok") {
          updateEnrichSignal(itemId, "ok", enrichSignalOkText);
          finalTitle = originalTitle;
        } else if (status === "failed" || status === "blocked" || status === "too_short") {
          updateEnrichSignal(itemId, "danger", enrichSignalErrorText);
          finalTitle = err || originalTitle;
        } else {
          updateEnrichSignal(itemId, "neutral", enrichSignalUnavailableText);
        }
        return { submitted: true, status: status || "failed", error: err };
      })
      .catch(function () {
        finalTitle = enrichHttpErrorText;
        updateEnrichSignal(itemId, "danger", enrichSignalErrorText);
        return { submitted: true, status: "failed", error: enrichHttpErrorText };
      })
      .finally(function () {
        btn.textContent = originalLabel;
        btn.setAttribute("title", finalTitle);
        btn.disabled = false;
      });
  }

  enrichForms.forEach(function (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      submitEnrichForm(form);
    });
  });

  if (enrichAllBtn) {
    enrichAllBtn.addEventListener("click", function () {
      var summary = {
        total: 0,
        ok: 0,
        failed: 0,
        blocked: 0,
        skipped: 0,
      };
      renderBulkSummary(null);

      var originalLabel = enrichAllBtn.textContent;
      enrichAllBtn.disabled = true;
      enrichAllBtn.textContent = enrichAllRunningText;
      var body = new URLSearchParams();
      if (filtersForm) {
        var formData = new FormData(filtersForm);
        ["status", "source", "date_from", "date_to"].forEach(function (key) {
          body.set(key, String(formData.get(key) || ""));
        });
      }

      fetch("/applications/pipeline/enrich-all", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString(),
      })
        .then(function (resp) {
          if (!resp.ok) throw new Error("HTTP " + resp.status);
          return resp.json();
        })
        .then(function (payload) {
          summary.total = parseInt(payload.total || 0, 10) || 0;
          summary.ok = parseInt(payload.ok || 0, 10) || 0;
          summary.failed = parseInt(payload.failed || 0, 10) || 0;
          summary.blocked = parseInt(payload.blocked || 0, 10) || 0;
          summary.skipped = parseInt(payload.skipped || 0, 10) || 0;
          renderBulkSummary(summary);
          window.setTimeout(function () {
            window.location.reload();
          }, 350);
        })
        .finally(function () {
          enrichAllBtn.textContent = originalLabel;
          enrichAllBtn.disabled = false;
          renderBulkSummary(summary);
        });
    });
  }
})();
