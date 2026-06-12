(function () {
  var messagesNode = document.getElementById("search-settings-messages");
  var messages = {};

  if (!messagesNode) throw new Error("Missing search settings messages");
  try {
    messages = JSON.parse(messagesNode.textContent || "{}");
  } catch (err) {
    throw new Error("Invalid search settings messages JSON: " + err.message);
  }

  function msg(key) {
    if (!Object.prototype.hasOwnProperty.call(messages, key)) {
      throw new Error("Missing search settings message: " + key);
    }
    return String(messages[key] || "");
  }

  function format(template, values) {
    return String(template || "").replace(/\{([a-zA-Z0-9_]+)\}/g, function (_match, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : "";
    });
  }

  function textOf(field) {
    return String((field && field.value) || "");
  }

  function fieldLabel(field) {
    var box = field ? field.closest(".field-stack") : null;
    var label = box ? box.querySelector("label") : null;
    if (!label) throw new Error("Missing search settings field label");
    return String(label.textContent || "").trim();
  }

  function ensureErrorBox(form) {
    var box = form.querySelector("[data-client-form-error]");
    if (box) return box;
    box = document.createElement("div");
    box.className = "notice-box notice-error";
    box.setAttribute("data-client-form-error", "1");
    box.hidden = true;
    var toolbar = form.querySelector(".toolbar-note");
    form.insertBefore(box, toolbar || null);
    return box;
  }

  function showError(form, field, message) {
    var box = ensureErrorBox(form);
    box.textContent = message;
    box.hidden = false;
    if (field) {
      field.setAttribute("aria-invalid", "true");
      field.focus();
    }
  }

  function clearErrors(form) {
    var box = ensureErrorBox(form);
    box.textContent = "";
    box.hidden = true;
    form.querySelectorAll("[aria-invalid]").forEach(function (field) {
      field.removeAttribute("aria-invalid");
    });
  }

  function simpleTermsError(field) {
    var text = textOf(field);
    var label = fieldLabel(field);
    if (text.indexOf("|") !== -1) {
      return format(msg("simple_separator"), { field: label });
    }
    if (text.indexOf(":") !== -1) {
      return format(msg("simple_weight"), { field: label });
    }
    return "";
  }

  function scoringTermsError(field) {
    var text = textOf(field);
    var label = fieldLabel(field);
    var lines = text.split(/\r?\n/);
    for (var i = 0; i < lines.length; i += 1) {
      var line = String(lines[i] || "").trim();
      var lineNo = i + 1;
      if (!line) continue;
      if (line.indexOf("|") !== -1) {
        return format(msg("scoring_separator"), { field: label, line: lineNo });
      }
      var colonCount = (line.match(/:/g) || []).length;
      if (colonCount > 1) {
        return format(msg("scoring_duplicate_weight"), { field: label, line: lineNo });
      }
      var termsPart = line;
      if (colonCount === 1) {
        var chunks = line.split(":");
        termsPart = String(chunks[0] || "").trim();
        var weightText = String(chunks[1] || "").trim();
        if (!termsPart || !weightText || Number.isNaN(Number(weightText))) {
          return format(msg("scoring_format"), { field: label, line: lineNo });
        }
      }
      var terms = termsPart.split(/[;,]/);
      for (var j = 0; j < terms.length; j += 1) {
        if (!String(terms[j] || "").trim()) {
          return format(msg("scoring_empty_term"), { field: label, line: lineNo });
        }
      }
    }
    return "";
  }

  function bindForm(form, validator) {
    if (!form) return;
    form.addEventListener("submit", function (event) {
      clearErrors(form);
      var fields = Array.prototype.slice.call(form.querySelectorAll("textarea"));
      for (var i = 0; i < fields.length; i += 1) {
        var message = validator(fields[i]);
        if (message) {
          event.preventDefault();
          showError(form, fields[i], message);
          return;
        }
      }
    });
  }

  function bindAutoDismissNotices() {
    document.querySelectorAll("[data-auto-dismiss-ms]").forEach(function (box) {
      var raw = box.getAttribute("data-auto-dismiss-ms") || "";
      var timeoutMs = Number(raw);
      if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) return;
      window.setTimeout(function () {
        box.hidden = true;
      }, timeoutMs);
    });
  }

  bindAutoDismissNotices();
  bindForm(document.querySelector('form[action="/settings/filters"]'), simpleTermsError);
  bindForm(document.querySelector('form[action="/settings/scoring"]'), scoringTermsError);
})();
