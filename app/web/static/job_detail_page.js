(function () {
  var btn = document.getElementById("toggleManualDescBtn");
  var panel = document.getElementById("manualDescPanel");
  if (btn && panel) {
    var openLabel = btn.getAttribute("data-open-label") || btn.textContent || "";
    var closeLabel = btn.getAttribute("data-close-label") || "";
    btn.addEventListener("click", function () {
      var isHidden = panel.style.display === "none" || panel.style.display === "";
      panel.style.display = isHidden ? "block" : "none";
      btn.setAttribute("aria-expanded", isHidden ? "true" : "false");
      btn.textContent = isHidden ? closeLabel : openLabel;
    });
  }

  var pdfStyleSelect = document.getElementById("jobPdfStyleSelect");
  var exportLink = document.getElementById("jobExportPdfLink");
  if (pdfStyleSelect && exportLink) {
    var exportBase = exportLink.getAttribute("data-export-base") || exportLink.getAttribute("href") || "";
    pdfStyleSelect.addEventListener("change", function () {
      var style = String(pdfStyleSelect.value || "ats").toLowerCase();
      exportLink.setAttribute("href", exportBase + encodeURIComponent(style));
    });
  }
})();
