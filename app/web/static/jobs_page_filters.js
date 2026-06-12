(function (global) {
  function initJobsFilters(context) {
    var form = document.querySelector('form[data-jobs-filters="1"], form[action="/jobs"]');
    if (!form) return;

    var storage = context.storage || {};
    var submitPreservingScroll = context.submitPreservingScroll;
    function resolveActiveUserId() {
      var configUserId = context.config ? context.config.active_user_id : "";
      if (configUserId !== null && configUserId !== undefined && String(configUserId).trim()) {
        return String(configUserId).trim();
      }
      var selector = document.getElementById("user-switch-select");
      if (!selector) return "";
      return String(selector.value || "").trim();
    }

    var userSuffix = resolveActiveUserId();
    var filterStorageKey = String(storage.filters || "jobs_filters_v2");
    if (userSuffix) {
      filterStorageKey = filterStorageKey + "::user:" + userSuffix;
    }
    var sourceInputs = Array.prototype.slice.call(form.querySelectorAll('input[name="source"]'));

    function persistedFilterState() {
      try {
        var raw = window.localStorage.getItem(filterStorageKey);
        var parsed = raw ? JSON.parse(raw) : {};
        return parsed && typeof parsed === "object" ? parsed : {};
      } catch (_err) {
        return {};
      }
    }

    function saveFilterState(state) {
      try {
        window.localStorage.setItem(filterStorageKey, JSON.stringify(state || {}));
      } catch (_err) {}
    }

    function currentFilterState() {
      return {
        show_excluded: !!(form.elements.show_excluded && form.elements.show_excluded.checked),
        show_hidden: !!(form.elements.show_hidden && form.elements.show_hidden.checked),
        show_online: !!(form.elements.show_online && form.elements.show_online.checked),
        q: form.elements.q ? String(form.elements.q.value || "").trim() : "",
        sort: form.elements.sort ? String(form.elements.sort.value || "score") : "score",
        sources: sourceInputs.filter(function (el) { return el.checked; }).map(function (el) { return String(el.value || ""); }),
      };
    }

    function hasMeaningfulFilterState(state) {
      if (!state || typeof state !== "object") return false;
      var selectedSources = Array.isArray(state.sources) ? state.sources.filter(Boolean) : [];
      var allSourcesSelected = sourceInputs.length > 0 && selectedSources.length === sourceInputs.length;
      var showExcluded = typeof state.show_excluded === "boolean" ? state.show_excluded : !(state.hide_excluded === true);
      return !!(
        showExcluded === true ||
        state.show_hidden === true ||
        state.show_online === true ||
        !!String(state.q || "").trim() ||
        (state.sort && state.sort !== "score") ||
        (sourceInputs.length > 0 && !allSourcesSelected)
      );
    }

    function redirectToStoredFilters(state) {
      var params = new URLSearchParams();
      var selectedSources = Array.isArray(state.sources) ? state.sources.filter(Boolean) : [];
      var showExcluded = typeof state.show_excluded === "boolean" ? state.show_excluded : !(state.hide_excluded === true);
      var searchText = String(state.q || "").trim();
      if (searchText) params.set("q", searchText);
      if (showExcluded) params.set("show_excluded", "1");
      if (state.show_hidden) params.set("show_hidden", "1");
      if (state.show_online) params.set("show_online", "1");
      if (state.sort && state.sort !== "score") params.set("sort", state.sort);
      if (sourceInputs.length > 0 && selectedSources.length !== sourceInputs.length) {
        params.set("source_mode", "custom");
        selectedSources.forEach(function (src) { params.append("source", src); });
      }
      var query = params.toString();
      if (query) {
        window.location.replace(window.location.pathname + "?" + query);
      }
    }

    (function syncStoredJobsFilters() {
      var params = new URLSearchParams(window.location.search || "");
      if (!params.toString()) {
        var stored = persistedFilterState();
        if (hasMeaningfulFilterState(stored)) {
          redirectToStoredFilters(stored);
          return;
        }
        saveFilterState(currentFilterState());
        return;
      }
      saveFilterState(currentFilterState());
    })();

    form.addEventListener("submit", function () {
      saveFilterState(currentFilterState());
    });

    form.querySelectorAll('input[type="checkbox"]').forEach(function (el) {
      el.addEventListener("change", function () {
        saveFilterState(currentFilterState());
        submitPreservingScroll(form);
      });
    });

    var sort = document.getElementById("sort");
    if (sort) {
      sort.addEventListener("change", function () {
        saveFilterState(currentFilterState());
        submitPreservingScroll(form);
      });
    }
  }

  global.JobhuntJobsFilters = {
    init: initJobsFilters,
  };
})(window);
