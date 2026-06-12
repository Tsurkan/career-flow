(function (global) {
  function initSmartAlerts(context) {
    var messages = context.messages || {};
    var setTrustedHtml = context.setTrustedHtml;
    var escHtml = context.escHtml;
    var sourceDisplayName = context.sourceDisplayName;
    var fetchJsonWithTimeout = context.fetchJsonWithTimeout;

    var smartAlertsPanel = document.getElementById("smartAlertsPanel");
    var smartAlertsLines = document.getElementById("smartAlertsLines");
    function requireMessage(name) {
      var value = messages[name];
      if (value === undefined) throw new Error("Missing jobs smart-alerts message: " + name);
      return value;
    }

    function requireAlertLabel(alerts, name) {
      var value = alerts ? alerts[name] : undefined;
      if (value === undefined) throw new Error("Missing jobs smart-alerts label: " + name);
      return String(value);
    }

    var placeholderText = String(requireMessage("placeholder"));
    var loadingShortText = String(requireMessage("loading_short"));
    var smartAlertsLoaded = false;
    var smartAlertsLoading = false;

    function renderSmartAlerts(payload) {
      if (!smartAlertsPanel || !smartAlertsLines) return;
      var data = payload && payload.smart_alerts ? payload.smart_alerts : payload;
      if (!data) {
        setTrustedHtml(smartAlertsLines, '<div class="muted">' + escHtml(placeholderText) + "</div>");
        return;
      }
      var topCompanies = Array.isArray(data.top_companies) ? data.top_companies : [];
      var topSources = Array.isArray(data.top_sources) ? data.top_sources : [];
      var newTotal = parseInt(data.new_total || 0, 10);
      var remoteTotal = parseInt(data.remote_total || 0, 10);
      var alerts = requireMessage("alerts");
      var newJobsLabel = requireAlertLabel(alerts, "new_jobs");
      var remoteJobsLabel = requireAlertLabel(alerts, "remote_jobs");
      var topCompaniesLabel = requireAlertLabel(alerts, "top_companies");
      var topSourcesLabel = requireAlertLabel(alerts, "top_sources");
      var chunks = [];
      chunks.push("<div>" + newTotal + " " + escHtml(newJobsLabel) + " | " + remoteTotal + " " + escHtml(remoteJobsLabel) + "</div>");
      if (topCompanies.length) {
        chunks.push('<div class="muted"><em>' + escHtml(topCompaniesLabel) + ":</em> " + topCompanies.map(function (company) {
          return escHtml(String(company.name || "")) + " (" + parseInt(company.count || 0, 10) + ")";
        }).join(", ") + "</div>");
      }
      if (topSources.length) {
        chunks.push('<div class="muted"><em>' + escHtml(topSourcesLabel) + ":</em> " + topSources.map(function (source) {
          return escHtml(sourceDisplayName(source.source)) + " (" + parseInt(source.count || 0, 10) + ")";
        }).join(", ") + "</div>");
      }
      setTrustedHtml(smartAlertsLines, chunks.join(""));
    }

    function loadOnce() {
      if (!smartAlertsPanel || !smartAlertsLines || smartAlertsLoaded || smartAlertsLoading) return;
      smartAlertsLoading = true;
      setTrustedHtml(smartAlertsLines, '<div class="muted">' + escHtml(loadingShortText) + "</div>");
      var query = window.location.search || "";
      var sep = query ? "&" : "?";
      fetchJsonWithTimeout("/api/jobs-smart-alerts" + query + sep + "_ts=" + Date.now(), { cache: "no-store" }, 12000)
        .then(function (data) {
          smartAlertsLoading = false;
          smartAlertsLoaded = true;
          renderSmartAlerts(data || {});
        })
        .catch(function () {
          smartAlertsLoading = false;
          setTrustedHtml(smartAlertsLines, '<div class="muted">' + escHtml(placeholderText) + "</div>");
        });
    }

    return {
      loadOnce: loadOnce,
      render: renderSmartAlerts,
    };
  }

  global.JobhuntJobsSmartAlerts = {
    init: initSmartAlerts,
  };
})(window);
