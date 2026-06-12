(function (global) {
  function readConfig() {
    var node = document.getElementById("jobs-page-config");
    if (!node) throw new Error("Missing jobs page config");
    try {
      return JSON.parse(node.textContent || "{}");
    } catch (err) {
      throw new Error("Invalid jobs page config JSON: " + err.message);
    }
  }

  function requiredObject(source, name) {
    var value = source ? source[name] : undefined;
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      throw new Error("Missing jobs page config object: " + name);
    }
    return value;
  }

  function createContext() {
    var config = readConfig();
    var actionSourceMap = requiredObject(config, "action_source_map");
    var endpoints = requiredObject(config, "endpoints");
    var messages = requiredObject(config, "messages");
    var sourceActionMap = requiredObject(config, "source_action_map");
    var sourceLabelMap = requiredObject(config, "source_label_map");
    var storage = requiredObject(config, "storage");
    var domHelpers = global.JobhuntDom;
    if (!domHelpers || !domHelpers.setTrustedHtml || !domHelpers.clearNode) {
      throw new Error("Missing JobhuntDom helpers");
    }

    function setTrustedHtml(node, html) {
      if (!node) return;
      domHelpers.setTrustedHtml(node, html);
    }

    function clearNode(node) {
      if (!node) return;
      domHelpers.clearNode(node);
    }

    function escHtml(value) {
      return String(value || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function sourceDisplayName(source) {
      var key = String(source || "").trim();
      return sourceLabelMap[key] || key;
    }

    function submitPreservingScroll(form) {
      if (!form) return;
      if (typeof form.requestSubmit === "function") {
        form.requestSubmit();
        return;
      }
      form.submit();
    }

    function parseJsonResponse(resp) {
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      return resp.text().then(function (rawText) {
        var text = String(rawText || "").trim();
        if (!text) return {};
        try {
          return JSON.parse(text);
        } catch (_err) {
          throw new Error("INVALID_JSON");
        }
      });
    }

    function fetchJsonWithTimeout(url, options, timeoutMs) {
      var timeout = Math.max(1000, parseInt(timeoutMs || 0, 10) || 10000);
      var controller = (typeof AbortController !== "undefined") ? new AbortController() : null;
      var timerId = null;
      if (controller) {
        timerId = window.setTimeout(function () {
          try {
            controller.abort();
          } catch (_err) {}
        }, timeout);
      }
      var requestOptions = options || {};
      if (controller) requestOptions.signal = controller.signal;
      return fetch(url, requestOptions)
        .then(parseJsonResponse)
        .finally(function () {
          if (timerId) window.clearTimeout(timerId);
        });
    }

    return {
      actionSourceMap: actionSourceMap,
      clearNode: clearNode,
      config: config,
      endpoints: endpoints,
      escHtml: escHtml,
      fetchJsonWithTimeout: fetchJsonWithTimeout,
      messages: messages,
      parseJsonResponse: parseJsonResponse,
      setTrustedHtml: setTrustedHtml,
      sourceActionMap: sourceActionMap,
      sourceDisplayName: sourceDisplayName,
      sourceGroupSpecs: Array.isArray(config.source_group_specs) ? config.source_group_specs : [],
      sourceLabelMap: sourceLabelMap,
      storage: storage,
      submitPreservingScroll: submitPreservingScroll,
    };
  }

  global.JobhuntJobsPage = {
    createContext: createContext,
  };
})(window);
