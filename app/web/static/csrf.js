(function () {
  var configNode = document.getElementById("csrf-config");
  if (!configNode) return;

  var config = {};
  try {
    config = JSON.parse(configNode.textContent || "{}");
  } catch (_err) {
    config = {};
  }

  if (!config.enabled || !config.token) return;

  var fieldName = String(config.field_name || "_csrf_token");
  var headerName = String(config.header_name || "X-CSRF-Token");
  var token = String(config.token || "");
  var unsafeMethods = { POST: true, PUT: true, PATCH: true, DELETE: true };

  function isUnsafeMethod(method) {
    return !!unsafeMethods[String(method || "GET").toUpperCase()];
  }

  function isSameOrigin(url) {
    try {
      return new URL(url, window.location.href).origin === window.location.origin;
    } catch (_err) {
      return false;
    }
  }

  function ensureFormToken(form) {
    if (!form || !isUnsafeMethod(form.getAttribute("method") || "GET")) return;
    var existing = form.querySelector('input[name="' + fieldName.replace(/"/g, '\\"') + '"]');
    if (existing) {
      existing.value = token;
      return;
    }
    var input = document.createElement("input");
    input.type = "hidden";
    input.name = fieldName;
    input.value = token;
    form.appendChild(input);
  }

  function ensureAllFormTokens() {
    Array.prototype.forEach.call(document.forms || [], ensureFormToken);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", ensureAllFormTokens);
  } else {
    ensureAllFormTokens();
  }
  document.addEventListener("submit", function (event) {
    ensureFormToken(event.target);
  }, true);

  if (typeof window.fetch !== "function") return;
  var originalFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    var requestInit = init || {};
    var method = requestInit.method || (input && input.method) || "GET";
    var url = (typeof input === "string") ? input : (input && input.url);
    if (isUnsafeMethod(method) && isSameOrigin(url || window.location.href)) {
      var headers = new Headers(requestInit.headers || (input && input.headers) || {});
      if (!headers.has(headerName)) headers.set(headerName, token);
      requestInit = Object.assign({}, requestInit, { headers: headers });
    }
    return originalFetch(input, requestInit);
  };
})();
