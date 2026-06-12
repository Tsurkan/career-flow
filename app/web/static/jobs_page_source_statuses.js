(function (global) {
  function initSourceStatuses(context, hooks) {
    var endpoints = context.endpoints || {};
    var storage = context.storage || {};
    var messages = context.messages || {};
    var sourceActionMap = context.sourceActionMap || {};
    var actionSourceMap = context.actionSourceMap || {};
    var sourceGroupSpecs = context.sourceGroupSpecs || [];
    var setTrustedHtml = context.setTrustedHtml;
    var clearNode = context.clearNode;
    var escHtml = context.escHtml;
    var sourceDisplayName = context.sourceDisplayName;
    var parseJsonResponse = context.parseJsonResponse;
    var fetchJsonWithTimeout = context.fetchJsonWithTimeout;
    var persistJobsViewState = hooks.persistJobsViewState || function () {};
    var setInsightTab = hooks.setInsightTab || function () {};
    var getActiveInsightTab = hooks.getActiveInsightTab || function () { return ""; };
    var afterStatusRender = hooks.afterStatusRender || function () {};

    function requireValue(source, name, scope) {
      var value = source ? source[name] : undefined;
      if (value === undefined) throw new Error("Missing jobs " + scope + ": " + name);
      return value;
    }

    var fetchAllAction = String(requireValue(endpoints, "fetch_all", "endpoint"));
    var stopAllAction = String(requireValue(endpoints, "stop_all", "endpoint"));
    var clearStatusesAction = String(requireValue(endpoints, "clear_statuses", "endpoint"));
    var ingestReloadStorageKey = String(requireValue(storage, "ingest_reload", "storage key"));
    var statusLabel = requireValue(messages, "status_label", "message");
    var placeholderText = String(requireValue(messages, "placeholder", "message"));
    var commonErrorText = String(requireValue(messages, "common_error", "message"));
    var fetchText = String(requireValue(messages, "fetch", "message"));
    var stopRefreshText = String(requireValue(messages, "stop_refresh", "message"));
    var refreshSingleHintText = String(requireValue(messages, "refresh_single_hint", "message"));
    var overlayErrorText = String(requireValue(messages, "overlay_error", "message"));

    var ingestForms = document.querySelectorAll('form[data-ingest="1"]');
    var refreshToggleForm = document.querySelector('form[data-ingest-toggle="1"]');
    var refreshToggleButton = refreshToggleForm ? refreshToggleForm.querySelector('button[type="submit"], button') : null;
    var sourceStatusBody = document.getElementById("sourceStatusBody");

    var statusPollMs = 2000;
    var statusPollId = null;
    var pendingSources = {};
    var pendingBaselineBySource = {};
    var pendingRunIdBySource = {};
    var latestLastRunBySource = {};
    var latestStatusesPayload = null;
    var clearAfterStop = false;
    var clearRequestInFlight = false;
    var ingestRequestInFlight = false;
    var reloadAfterIngest = false;
    var reloadScheduled = false;
    var sourceRowMap = {};
    var autoOpenedRunningStatus = false;
    var observedIngestBusy = false;
    var statusPollRequestInFlight = false;
    var statusPollQueued = false;
    var statusPollTimeoutMs = 12000;

    try {
      reloadAfterIngest = sessionStorage.getItem(ingestReloadStorageKey) === "1";
    } catch (_err) {}

    function formatElapsed(secTotal) {
      var seconds = Math.max(0, parseInt(secTotal || 0, 10));
      var hours = Math.floor(seconds / 3600);
      var minutes = Math.floor((seconds % 3600) / 60);
      var secs = seconds % 60;
      function pad(value) {
        return value < 10 ? ("0" + value) : String(value);
      }
      if (hours > 0) return pad(hours) + ":" + pad(minutes) + ":" + pad(secs);
      return pad(minutes) + ":" + pad(secs);
    }

    function runningStatusText(startUnix) {
      var nowSec = Math.floor(Date.now() / 1000);
      return formatElapsed(Math.max(0, nowSec - parseInt(startUnix || 0, 10)));
    }

    function normalizeActionUrl(actionUrl) {
      var raw = String(actionUrl || "").trim();
      if (!raw) return "";
      try {
        var parsed = new URL(raw, window.location.origin);
        return String(parsed.pathname || raw);
      } catch (_err) {
        return raw.split("?")[0].split("#")[0];
      }
    }

    function sourceActionUrl(source) {
      var key = String(source || "").trim();
      return String(sourceActionMap[key] || "");
    }

    function updateRefreshToggle(isBusy) {
      if (!refreshToggleForm || !refreshToggleButton) return;
      if (isBusy) {
        refreshToggleForm.setAttribute("action", stopAllAction);
        refreshToggleForm.setAttribute("data-mode", "stop");
        refreshToggleButton.textContent = stopRefreshText;
        refreshToggleButton.title = stopRefreshText;
        refreshToggleButton.classList.remove("primary");
        refreshToggleButton.classList.add("danger");
      } else {
        refreshToggleForm.setAttribute("action", fetchAllAction);
        refreshToggleForm.setAttribute("data-mode", "fetch");
        refreshToggleButton.textContent = fetchText;
        refreshToggleButton.title = fetchText;
        refreshToggleButton.classList.remove("danger");
        refreshToggleButton.classList.add("primary");
      }
      refreshToggleButton.disabled = false;
    }

    function setIngestButtonsDisabled(disabled) {
      ingestForms.forEach(function (form) {
        if (refreshToggleForm && form === refreshToggleForm) return;
        var btn = form.querySelector('button[type="submit"], button');
        if (btn) btn.disabled = !!disabled;
      });
      document.querySelectorAll(".source-refresh-btn").forEach(function (btn) {
        btn.disabled = !!disabled;
      });
      updateRefreshToggle(!!disabled);
    }

    function firstNonEmpty(items, field) {
      for (var i = 0; i < items.length; i += 1) {
        var value = String((items[i] && items[i][field]) || "").trim();
        if (value) return value;
      }
      return "";
    }

    function combineUniqueErrors(items) {
      var seen = {};
      var out = [];
      items.forEach(function (item) {
        var value = String((item && item.last_error) || "").trim();
        if (!value || seen[value]) return;
        seen[value] = true;
        out.push(value);
      });
      return out.join(" | ");
    }

    function aggregateSourceGroup(spec, rawBySource) {
      var members = (spec.sources || []).map(function (source) { return rawBySource[source]; }).filter(Boolean);
      if (!members.length) return null;
      var runningMembers = members.filter(function (item) { return item.status_key === "running"; });
      var queuedMembers = members.filter(function (item) { return item.status_key === "queued"; });
      var statusKey = "never";
      if (runningMembers.length) statusKey = "running";
      else if (queuedMembers.length) statusKey = "queued";
      else if (members.some(function (item) { return item.status_key === "error"; })) statusKey = "error";
      else if (members.some(function (item) { return item.status_key === "interrupted"; })) statusKey = "interrupted";
      else if (members.some(function (item) { return item.status_key === "ok"; })) statusKey = "ok";
      var progressValues = runningMembers
        .map(function (item) { return typeof item.progress_pct === "number" ? item.progress_pct : null; })
        .filter(function (value) { return value !== null; });
      var runningSinceValues = runningMembers
        .map(function (item) { return typeof item.running_since_unix === "number" ? item.running_since_unix : null; })
        .filter(function (value) { return value !== null; });
      var lastRunBySource = {};
      members.forEach(function (item) {
        lastRunBySource[item.source] = String(item.last_run || "");
      });
      return {
        source: spec.key,
        display_name: spec.label,
        action_url: spec.action_url || "",
        raw_sources: members.map(function (item) { return item.source; }),
        last_run_by_source: lastRunBySource,
        status_key: statusKey,
        progress_pct: progressValues.length ? Math.round(progressValues.reduce(function (acc, value) { return acc + value; }, 0) / progressValues.length) : null,
        running_since_unix: runningSinceValues.length ? Math.min.apply(null, runningSinceValues) : null,
        last_success: firstNonEmpty(members, "last_success"),
        last_run: firstNonEmpty(members, "last_run"),
        fetched: members.reduce(function (acc, item) { return acc + parseInt(item.fetched || 0, 10); }, 0),
        created: members.reduce(function (acc, item) { return acc + parseInt(item.created || 0, 10); }, 0),
        last_error: combineUniqueErrors(members),
      };
    }

    function groupSourceStatuses(rawItems) {
      var rawBySource = {};
      var grouped = [];
      var consumed = {};
      (rawItems || []).forEach(function (item) {
        if (!item || !item.source) return;
        rawBySource[item.source] = item;
      });
      sourceGroupSpecs.forEach(function (spec) {
        var aggregated = aggregateSourceGroup(spec, rawBySource);
        if (!aggregated) return;
        grouped.push(aggregated);
        (aggregated.raw_sources || []).forEach(function (source) {
          consumed[source] = true;
        });
      });
      Object.keys(rawBySource)
        .filter(function (source) { return !consumed[source]; })
        .sort()
        .forEach(function (source) {
          var item = rawBySource[source];
          var lastRunBySource = {};
          lastRunBySource[source] = String(item.last_run || "");
          grouped.push({
            source: source,
            display_name: sourceDisplayName(source),
            action_url: sourceActionUrl(source),
            raw_sources: [source],
            last_run_by_source: lastRunBySource,
            status_key: item.status_key,
            progress_pct: item.progress_pct,
            running_since_unix: item.running_since_unix,
            last_success: item.last_success,
            last_run: item.last_run,
            fetched: item.fetched,
            created: item.created,
            last_error: item.last_error,
          });
        });
      return grouped;
    }

    function ensureSourceStatusRow(source) {
      var key = String(source || "").trim();
      if (!key || !sourceStatusBody) return null;
      var row = sourceRowMap[key];
      if (row) return row;
      row = document.createElement("tr");
      row.setAttribute("data-source-row", key);
      ["source", "status", "updated", "fetched", "created", "last_error"].forEach(function (column) {
        var cell = document.createElement("td");
        cell.setAttribute("data-col", column);
        cell.textContent = placeholderText;
        if (column === "status") {
          var label = document.createElement("span");
          label.textContent = placeholderText;
          cell.textContent = "";
          cell.appendChild(label);
        }
        row.appendChild(cell);
      });
      sourceStatusBody.appendChild(row);
      sourceRowMap[key] = row;
      return row;
    }

    function refreshRunningTimers() {
      document.querySelectorAll('[data-running-timer="1"][data-running-since]').forEach(function (el) {
        var startUnix = parseInt(el.getAttribute("data-running-since") || "0", 10);
        if (!startUnix) return;
        el.textContent = runningStatusText(startUnix);
      });
    }

    function renderStatusHtml(item) {
      if (item && item.status_key === "running") {
        var pct = typeof item.progress_pct === "number" ? item.progress_pct : 0;
        pct = Math.max(0, Math.min(100, parseInt(pct || 0, 10)));
        return "<span>" + pct + "%</span>";
      }
      var key = item.status_key || "never";
      return "<span>" + escHtml(statusLabel[key] || key) + "</span>";
    }

    function renderUpdatedHtml(item) {
      if (!item) return placeholderText;
      if (item.status_key !== "running") {
        if (item.status_key === "queued") return placeholderText;
        var value = item.status_key === "ok" ? (item.last_success || item.last_run || "") : (item.last_run || item.last_success || "");
        return value ? escHtml(value) : placeholderText;
      }
      var since = typeof item.running_since_unix === "number" ? item.running_since_unix : null;
      if (!since) return "00:00";
      return '<span data-running-timer="1" data-running-since="' + since + '">' + runningStatusText(since) + "</span>";
    }

    function buildErrorCell(item) {
      if (!item || item.status_key === "running" || item.status_key === "queued") return { text: placeholderText, title: "" };
      var full = String(item.last_error || "").trim();
      if (!full) return { text: placeholderText, title: "" };
      var short = full.length > 72 ? (full.slice(0, 69) + "...") : full;
      return { text: short, title: full };
    }

    function renderSourceCell(item, controlsBusy) {
      var label = escHtml(String(item.display_name || sourceDisplayName(item.source) || ""));
      var actionUrl = String(item.action_url || "").trim();
      if (!actionUrl) return label;
      return '<button type="button" class="source-refresh-btn" data-source-action="' + escHtml(actionUrl) + '" title="' + escHtml(refreshSingleHintText) + '"' + (controlsBusy ? " disabled" : "") + ">" + label + "</button>";
    }

    function clearPendingForSources(sources) {
      (sources || []).forEach(function (source) {
        pendingSources[source] = false;
        delete pendingBaselineBySource[source];
        delete pendingRunIdBySource[source];
      });
    }

    function clearAllPendingSources() {
      clearPendingForSources(Object.keys(pendingSources));
    }

    function hasPendingSources() {
      return Object.keys(pendingSources).some(function (key) { return !!pendingSources[key]; });
    }

    function syncPendingSourcesWithRaw(rawItems) {
      var toClear = [];
      (rawItems || []).forEach(function (item) {
        if (!item || !item.source) return;
        var source = String(item.source || "").trim();
        if (!source || !pendingSources[source]) return;
        var statusKey = String(item.status_key || "").trim();
        if (statusKey === "running" || statusKey === "queued") {
          // Server has acknowledged this source lifecycle state.
          toClear.push(source);
          return;
        }
        var baseline = String(pendingBaselineBySource[source] || "");
        var lastRun = String(item.last_run || "");
        if (lastRun && lastRun !== baseline) {
          // The source completed (or at least touched last_run) between polls.
          toClear.push(source);
        }
      });
      if (toClear.length) clearPendingForSources(toClear);
    }

    function renderSourceStatuses(payload) {
      if (!payload || !Array.isArray(payload.sources)) return;
      latestStatusesPayload = payload;
      syncPendingSourcesWithRaw(payload.sources || []);
      latestLastRunBySource = {};
      payload.sources.forEach(function (item) {
        if (!item || !item.source) return;
        latestLastRunBySource[item.source] = String(item.last_run || "");
      });
      var items = groupSourceStatuses(payload.sources || []);
      var hasRunning = items.some(function (item) { return item && item.status_key === "running"; });
      var hasQueued = items.some(function (item) { return item && item.status_key === "queued"; });
      var controlsBusy = hasRunning || hasQueued || hasPendingSources() || ingestRequestInFlight;
      clearNode(sourceStatusBody);
      sourceRowMap = {};
      items.forEach(function (item) {
        if (!item || !item.source) return;
        var row = ensureSourceStatusRow(item.source);
        if (!row) return;
        var itemSources = Array.isArray(item.raw_sources) && item.raw_sources.length ? item.raw_sources : [item.source];
        var hasPending = itemSources.some(function (source) { return !!pendingSources[source]; });
        var serverIsBusyRow = item.status_key === "running" || item.status_key === "queued";
        var displayItem = item;
        if (hasPending && item.status_key !== "running" && item.status_key !== "queued") {
          // Optimistic UI: reflect accepted ingest request as queued until API catches up.
          displayItem = Object.assign({}, item, {
            status_key: "queued",
            progress_pct: 0,
            running_since_unix: null,
            last_error: "",
          });
        }
        var isRunning = displayItem.status_key === "running";
        var isQueued = displayItem.status_key === "queued";
        var isBusyRow = isRunning || isQueued;
        if (hasPending && serverIsBusyRow) {
          clearPendingForSources(itemSources);
        }
        var sourceCell = row.querySelector('[data-col="source"]');
        var statusCell = row.querySelector('[data-col="status"]');
        var updatedCell = row.querySelector('[data-col="updated"]');
        var fetchedCell = row.querySelector('[data-col="fetched"]');
        var createdCell = row.querySelector('[data-col="created"]');
        var lastErrorCell = row.querySelector('[data-col="last_error"]');
        var errorCell = buildErrorCell(displayItem);
        if (sourceCell) setTrustedHtml(sourceCell, renderSourceCell(item, controlsBusy));
        if (statusCell) setTrustedHtml(statusCell, renderStatusHtml(displayItem));
        if (updatedCell) setTrustedHtml(updatedCell, renderUpdatedHtml(displayItem));
        if (fetchedCell) fetchedCell.textContent = isBusyRow ? placeholderText : String(item.fetched || 0);
        if (createdCell) createdCell.textContent = isBusyRow ? placeholderText : String(item.created || 0);
        if (lastErrorCell) {
          lastErrorCell.textContent = errorCell.text;
          if (errorCell.title) lastErrorCell.setAttribute("title", errorCell.title);
          else lastErrorCell.removeAttribute("title");
        }
        row.setAttribute("data-last-run", String(item.last_run || ""));
      });
      setIngestButtonsDisabled(controlsBusy);
      updateRefreshToggle(controlsBusy);
      afterStatusRender();
    }

    function sourceKeysByAction(actionUrl) {
      var key = normalizeActionUrl(actionUrl);
      return Array.isArray(actionSourceMap[key]) ? actionSourceMap[key] : [];
    }

    function clearPendingSources(actionUrl) {
      clearPendingForSources(sourceKeysByAction(actionUrl));
    }

    function setSourceStatusesPendingRun(actionUrl, runId) {
      var normalizedRunId = String(runId || "").trim();
      sourceKeysByAction(actionUrl).forEach(function (key) {
        pendingSources[key] = true;
        pendingBaselineBySource[key] = latestLastRunBySource[key] || "";
        if (normalizedRunId) pendingRunIdBySource[key] = normalizedRunId;
        else delete pendingRunIdBySource[key];
      });
      if (latestStatusesPayload && Array.isArray(latestStatusesPayload.sources)) {
        renderSourceStatuses(latestStatusesPayload);
      }
    }

    function startStatusPolling(immediate) {
      if (statusPollId) return;
      if (immediate !== false) pollSourceStatusesOnce();
      statusPollId = window.setInterval(pollSourceStatusesOnce, statusPollMs);
    }

    function stopStatusPolling() {
      if (!statusPollId) return;
      window.clearInterval(statusPollId);
      statusPollId = null;
    }

    function scheduleJobsReload() {
      if (reloadScheduled) return;
      reloadScheduled = true;
      try {
        sessionStorage.removeItem(ingestReloadStorageKey);
      } catch (_err) {}
      window.setTimeout(function () {
        persistJobsViewState();
        window.location.replace(window.location.pathname + window.location.search);
      }, 150);
    }

    function pollSourceStatusesOnce() {
      if (statusPollRequestInFlight) {
        statusPollQueued = true;
        return;
      }
      if (document.hidden && !ingestRequestInFlight && !clearAfterStop) return;
      statusPollRequestInFlight = true;
      fetchJsonWithTimeout(
        "/api/source-statuses?_ts=" + Date.now(),
        { cache: "no-store" },
        statusPollTimeoutMs
      )
        .then(function (data) {
          renderSourceStatuses(data || {});
          refreshRunningTimers();
          var sources = Array.isArray(data && data.sources) ? data.sources : [];
          var hasRunning = sources.some(function (item) { return item && item.status_key === "running"; });
          var hasQueued = sources.some(function (item) { return item && item.status_key === "queued"; });
          var hasBusy = hasRunning || hasQueued;
          if (hasBusy) {
            observedIngestBusy = true;
            ingestRequestInFlight = false;
          }
          if (hasBusy && !statusPollId) {
            statusPollId = window.setInterval(pollSourceStatusesOnce, statusPollMs);
          }
          if (hasBusy && !getActiveInsightTab() && !autoOpenedRunningStatus) {
            autoOpenedRunningStatus = true;
            setInsightTab("sources");
          }
          if (clearAfterStop && !hasBusy && !hasPendingSources() && !clearRequestInFlight) {
            clearAfterStop = false;
            submitClearSourceStatuses();
            return;
          }
          if (!hasBusy && !hasPendingSources() && !ingestRequestInFlight) {
            stopStatusPolling();
            if (reloadAfterIngest && observedIngestBusy) scheduleJobsReload();
            else if (reloadAfterIngest) {
              reloadAfterIngest = false;
              try {
                sessionStorage.removeItem(ingestReloadStorageKey);
              } catch (_err) {}
            }
          }
        })
        .catch(function () {})
        .finally(function () {
          statusPollRequestInFlight = false;
          if (statusPollQueued) {
            statusPollQueued = false;
            pollSourceStatusesOnce();
          }
        });
    }

    function submitClearSourceStatuses() {
      if (clearRequestInFlight) return;
      clearRequestInFlight = true;
      fetch(clearStatusesAction, {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest" },
      })
        .then(function (resp) {
          if (!resp.ok) throw new Error("HTTP " + resp.status);
          return resp.json().catch(function () { return {}; });
        })
        .then(function (payload) {
          clearRequestInFlight = false;
          if (payload && payload.busy) {
            clearAfterStop = true;
            startStatusPolling(true);
            return;
          }
          clearAllPendingSources();
          pollSourceStatusesOnce();
        })
        .catch(function () {
          clearRequestInFlight = false;
          window.alert(overlayErrorText || commonErrorText);
        });
    }

    function submitIngestRequest(actionUrl, formData) {
      if (!actionUrl) return;
      var requestData = formData || new FormData();
      ingestRequestInFlight = true;
      setIngestButtonsDisabled(true);
      reloadAfterIngest = false;
      reloadScheduled = false;
      observedIngestBusy = false;
      startStatusPolling(true);
      fetch(actionUrl, {
        method: "POST",
        body: requestData,
        headers: { "X-Requested-With": "XMLHttpRequest" },
      })
        .then(parseJsonResponse)
        .then(function (payload) {
          if (payload && payload.busy) {
            ingestRequestInFlight = false;
            clearPendingSources(actionUrl);
            pollSourceStatusesOnce();
            window.alert(String(payload.error || overlayErrorText || commonErrorText));
            return;
          }
          if (payload && payload.ok === false && payload.error) {
            var details = Array.isArray(payload.validation_errors) ? payload.validation_errors : [];
            var detailText = details.length ? (" (" + details.join(", ") + ")") : "";
            throw new Error(String(payload.error || "INGEST_ERROR") + detailText);
          }
          if (payload && payload.started) {
            setSourceStatusesPendingRun(actionUrl, String(payload.job_id || ""));
          } else {
            clearPendingSources(actionUrl);
          }
          ingestRequestInFlight = false;
          reloadAfterIngest = true;
          try {
            sessionStorage.setItem(ingestReloadStorageKey, "1");
          } catch (_err) {}
          setIngestButtonsDisabled(payload && payload.started ? true : false);
          pollSourceStatusesOnce();
        })
        .catch(function (err) {
          ingestRequestInFlight = false;
          clearPendingSources(actionUrl);
          reloadAfterIngest = false;
          try {
            sessionStorage.removeItem(ingestReloadStorageKey);
          } catch (_err) {}
          setIngestButtonsDisabled(false);
          startStatusPolling(false);
          pollSourceStatusesOnce();
          var msg = (err && err.message) ? String(err.message) : "";
          if (!msg || msg.indexOf("HTTP ") === 0 || msg === "INVALID_JSON") {
            msg = overlayErrorText || commonErrorText;
          }
          window.alert(msg);
        });
    }

    document.addEventListener("visibilitychange", function () {
      if (document.hidden) return;
      if (statusPollId || hasPendingSources() || ingestRequestInFlight || clearAfterStop || reloadAfterIngest) {
        startStatusPolling(true);
      }
    });

    if (ingestForms.length) {
      ingestForms.forEach(function (ingestForm) {
        ingestForm.addEventListener("submit", function (event) {
          if (refreshToggleForm && ingestForm === refreshToggleForm && refreshToggleForm.getAttribute("data-mode") === "stop") {
            event.preventDefault();
            clearAfterStop = true;
            ingestRequestInFlight = true;
            setIngestButtonsDisabled(true);
            fetch(stopAllAction, {
              method: "POST",
              headers: { "X-Requested-With": "XMLHttpRequest" },
            })
              .then(function (resp) {
                if (!resp.ok) throw new Error("HTTP " + resp.status);
                return resp.json().catch(function () { return {}; });
              })
              .then(function (payload) {
                ingestRequestInFlight = false;
                if (!payload || !payload.running) {
                  clearAllPendingSources();
                  submitClearSourceStatuses();
                  return;
                }
                startStatusPolling(true);
              })
              .catch(function () {
                ingestRequestInFlight = false;
                clearAfterStop = false;
                setIngestButtonsDisabled(false);
                window.alert(overlayErrorText || commonErrorText);
              });
            return;
          }

          var confirmText = ingestForm.getAttribute("data-confirm") || "";
          if (confirmText && !window.confirm(confirmText)) {
            event.preventDefault();
            return;
          }

          event.preventDefault();
          persistJobsViewState();
          setInsightTab("sources");
          var formData = new FormData(ingestForm);
          formData.delete("next");
          submitIngestRequest(ingestForm.action, formData);
        });
      });
    }

    if (sourceStatusBody) {
      sourceStatusBody.addEventListener("click", function (event) {
        var trigger = event.target.closest("[data-source-action]");
        if (!trigger || trigger.disabled) return;
        event.preventDefault();
        persistJobsViewState();
        setInsightTab("sources");
        submitIngestRequest(trigger.getAttribute("data-source-action") || "", new FormData());
      });
    }

    refreshRunningTimers();
    window.setInterval(refreshRunningTimers, 1000);
    updateRefreshToggle(false);
    pollSourceStatusesOnce();

    return {
      pollOnce: pollSourceStatusesOnce,
      startPolling: startStatusPolling,
    };
  }

  global.JobhuntJobsSourceStatuses = {
    init: initSourceStatuses,
  };
})(window);
