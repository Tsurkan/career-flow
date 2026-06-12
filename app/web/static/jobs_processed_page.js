(function () {
  function submitPreservingScroll(form) {
    if (!form) return;
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit();
      return;
    }
    form.submit();
  }

  var filterForm = document.querySelector('form[action="/jobs/processed"]');
  if (filterForm) {
    var filterInputs = filterForm.querySelectorAll('input[type="checkbox"], input[type="radio"]');
    filterInputs.forEach(function (el) {
      el.addEventListener("change", function () {
        submitPreservingScroll(filterForm);
      });
    });
  }

  var toggleButtons = document.querySelectorAll("[data-reopen-toggle]");
  toggleButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      var targetId = button.getAttribute("data-reopen-toggle");
      var target = targetId ? document.getElementById(targetId) : null;
      if (!target) return;
      var isHidden = target.hasAttribute("hidden");
      if (isHidden) {
        target.removeAttribute("hidden");
        var select = target.querySelector("select");
        if (select) select.focus();
      } else {
        target.setAttribute("hidden", "");
      }
    });
  });

  var autosaveForms = document.querySelectorAll('form[data-autosave="1"]');
  autosaveForms.forEach(function (f) {
    var select = f.querySelector("select");
    if (!select) return;
    select.addEventListener("change", function () {
      submitPreservingScroll(f);
    });
  });
})();
