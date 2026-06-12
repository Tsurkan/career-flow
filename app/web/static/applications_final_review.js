(function () {
  "use strict";

  var domHelpers = window.JobhuntDom;
  if (!domHelpers || !domHelpers.copyText) {
    throw new Error("Missing JobhuntDom helpers");
  }

  function valueOf(target) {
    if (!target) {
      return "";
    }
    if (typeof target.value === "string") {
      return target.value;
    }
    return target.textContent || "";
  }

  document.addEventListener("click", function (event) {
    var button = event.target && event.target.closest("[data-copy-target]");
    if (!button) {
      return;
    }
    var target = document.getElementById(button.getAttribute("data-copy-target"));
    var text = valueOf(target).trim();
    if (!text) {
      return;
    }
    domHelpers.copyText(text, target).then(function () {
      button.classList.add("success");
      window.setTimeout(function () {
        button.classList.remove("success");
      }, 900);
    }).catch(function () {
      button.classList.add("danger");
      window.setTimeout(function () {
        button.classList.remove("danger");
      }, 1200);
    });
  });
})();
