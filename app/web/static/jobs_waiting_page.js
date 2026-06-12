(function () {
  function submitPreservingScroll(form) {
    if (!form) return;
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit();
      return;
    }
    form.submit();
  }

  var filterForm = document.querySelector('form[action="/jobs/waiting"]');
  if (filterForm) {
    var filterInputs = filterForm.querySelectorAll('input[type="checkbox"]');
    filterInputs.forEach(function (el) {
      el.addEventListener("change", function () {
        submitPreservingScroll(filterForm);
      });
    });
  }

  var forms = document.querySelectorAll('form[data-autosave="1"]');
  forms.forEach(function (f) {
    var select = f.querySelector("select");
    if (!select) return;
    select.addEventListener("change", function () {
      submitPreservingScroll(f);
    });
  });
})();
