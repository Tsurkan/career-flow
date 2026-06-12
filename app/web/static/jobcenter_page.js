(function () {
  function setPanelState(panel, button, open) {
    if (!panel || !button) return;
    if (open) {
      panel.removeAttribute("hidden");
      button.setAttribute("hidden", "");
    } else {
      panel.setAttribute("hidden", "");
      button.removeAttribute("hidden");
    }
    button.setAttribute("aria-expanded", open ? "true" : "false");
    button.textContent = button.getAttribute("data-open-label") || button.textContent;
  }

  var toggleBtn = document.getElementById("toggleManualPanel");
  var cancelBtn = document.getElementById("cancelManualPanel");
  var manualPanel = document.getElementById("manualAddPanel");

  if (toggleBtn && manualPanel) {
    toggleBtn.addEventListener("click", function () {
      var open = manualPanel.hasAttribute("hidden");
      setPanelState(manualPanel, toggleBtn, open);
      if (open) {
        var firstInput = manualPanel.querySelector("input, select, textarea");
        if (firstInput) firstInput.focus();
      }
    });
  }

  if (cancelBtn && manualPanel && toggleBtn) {
    cancelBtn.addEventListener("click", function () {
      var form = manualPanel.querySelector("form");
      if (form) form.reset();
      setPanelState(manualPanel, toggleBtn, false);
    });
  }
})();

(function () {
  function submitPreservingScroll(form) {
    if (!form) return;
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit();
      return;
    }
    form.submit();
  }

  var KEY = "jobcenter_scroll_y";
  try {
    var saved = sessionStorage.getItem(KEY);
    if (saved) {
      var y = parseInt(saved, 10);
      if (!isNaN(y)) {
        window.scrollTo(0, y);
      }
      setTimeout(function () {
        window.scrollTo(0, y);
      }, 50);
      sessionStorage.removeItem(KEY);
    }
  } catch (_e) {}

  var forms = document.querySelectorAll('form[data-autosave="1"]');
  forms.forEach(function (rowForm) {
    var pending = null;
    var formId = rowForm.getAttribute("id");
    var fields = document.querySelectorAll('[form="' + formId + '"]');

    function saveScroll() {
      try {
        sessionStorage.setItem(KEY, String(window.scrollY || 0));
      } catch (_e) {}
    }

    function submitSoon() {
      if (pending) clearTimeout(pending);
      pending = setTimeout(function () {
        saveScroll();
        submitPreservingScroll(rowForm);
      }, 220);
    }

    rowForm.addEventListener("submit", saveScroll);
    fields.forEach(function (field) {
      field.addEventListener("change", function () {
        saveScroll();
        submitSoon();
      });
    });
  });
})();
