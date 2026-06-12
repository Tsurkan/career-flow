(function (global) {
  function initJobsWorkspace(context) {
    var storage = context.storage || {};

    var insightTabButtons = document.querySelectorAll("[data-insight-tab]");
    var jobsInsightPanels = document.getElementById("jobsInsightPanels");
    var sourceStatusPanel = document.getElementById("sourceStatusPanel");
    var smartAlertsPanel = document.getElementById("smartAlertsPanel");
    var actionForms = document.querySelectorAll('form[action^="/jobs/"], form[action^="/applications/pipeline/"]');
    var jobLinks = document.querySelectorAll('a[data-job-link="1"]');
    var cards = document.querySelectorAll(".job-card[data-href]");

    var scrollStorageKey = String(storage.scroll || "jobsScrollY");
    var insightTabStorageKey = String(storage.insight_tab || "jobsInsightTab");
    var activeInsightTab = "";
    var pendingRestoreScroll = null;
    var suppressNextScrollPersist = false;

    function afterLayout(callback) {
      if (typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(callback);
        return;
      }
      window.setTimeout(callback, 0);
    }

    function setInsightTab(tabName) {
      var target = String(tabName || "").trim();
      activeInsightTab = target;
      insightTabButtons.forEach(function (btn) {
        var key = String(btn.getAttribute("data-insight-tab") || "");
        var isActive = !!target && key === target;
        btn.setAttribute("aria-selected", isActive ? "true" : "false");
      });
      if (jobsInsightPanels) jobsInsightPanels.hidden = !target;
      if (sourceStatusPanel) sourceStatusPanel.hidden = target !== "sources";
      if (smartAlertsPanel) smartAlertsPanel.hidden = target !== "alerts";
      if (target === "alerts" && context.smartAlerts && typeof context.smartAlerts.loadOnce === "function") {
        context.smartAlerts.loadOnce();
      }
      try {
        sessionStorage.setItem(insightTabStorageKey, activeInsightTab);
      } catch (_err) {}
    }

    function persistJobsViewState() {
      if (suppressNextScrollPersist) return;
      try {
        sessionStorage.setItem(scrollStorageKey, String(window.scrollY || 0));
        sessionStorage.setItem(insightTabStorageKey, activeInsightTab);
      } catch (_err) {}
    }

    function restoreJobsViewState() {
      var storedScroll = null;
      var storedInsightTab = "";
      var skipScrollRestore = window.location.hash === "#jobs-list-top";
      try {
        storedScroll = sessionStorage.getItem(scrollStorageKey);
        storedInsightTab = sessionStorage.getItem(insightTabStorageKey) || "";
        sessionStorage.removeItem(scrollStorageKey);
      } catch (_err) {}
      setInsightTab(storedInsightTab);
      if (skipScrollRestore) return;
      if (storedScroll === null) return;
      pendingRestoreScroll = parseInt(storedScroll || "0", 10);
      afterLayout(function () {
        window.scrollTo(0, pendingRestoreScroll || 0);
      });
    }

    function applyPendingRestoreScroll() {
      if (pendingRestoreScroll === null) return;
      var target = pendingRestoreScroll || 0;
      pendingRestoreScroll = null;
      afterLayout(function () {
        window.scrollTo(0, target);
      });
    }

    restoreJobsViewState();

    document.addEventListener(
      "click",
      function (event) {
        var node = event.target;
        if (!node || !node.closest) return;
        var link = node.closest("a[href][data-no-preserve-scroll]");
        if (!link) return;
        suppressNextScrollPersist = true;
        try {
          sessionStorage.removeItem(scrollStorageKey);
        } catch (_err) {}
      },
      true
    );

    window.addEventListener("beforeunload", function () {
      persistJobsViewState();
    });

    actionForms.forEach(function (form) {
      form.addEventListener("submit", function () {
        persistJobsViewState();
      });
    });

    jobLinks.forEach(function (link) {
      link.addEventListener("click", function () {
        persistJobsViewState();
      });
    });

    cards.forEach(function (card) {
      card.addEventListener("click", function (event) {
        if (event.target.closest("a, button, form, input, select, textarea, label")) return;
        var href = card.getAttribute("data-href");
        if (!href) return;
        persistJobsViewState();
        window.location.href = href;
      });
    });

    if (global.JobhuntJobsSourceStatuses && typeof global.JobhuntJobsSourceStatuses.init === "function") {
      context.sourceStatuses = global.JobhuntJobsSourceStatuses.init(context, {
        afterStatusRender: applyPendingRestoreScroll,
        getActiveInsightTab: function () { return activeInsightTab; },
        persistJobsViewState: persistJobsViewState,
        setInsightTab: setInsightTab,
      });
    } else {
      applyPendingRestoreScroll();
    }

    insightTabButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var tabName = String(btn.getAttribute("data-insight-tab") || "");
        var activeNow = btn.getAttribute("aria-selected") === "true" ? tabName : "";
        setInsightTab(activeNow === tabName ? "" : tabName);
      });
    });
  }

  global.JobhuntJobsWorkspace = {
    init: initJobsWorkspace,
  };
})(window);
