(function (global) {
  var page = global.JobhuntJobsPage;
  if (!page || typeof page.createContext !== "function") return;

  var context = page.createContext();

  if (global.JobhuntJobsFilters && typeof global.JobhuntJobsFilters.init === "function") {
    global.JobhuntJobsFilters.init(context);
  }
  if (global.JobhuntJobsSmartAlerts && typeof global.JobhuntJobsSmartAlerts.init === "function") {
    context.smartAlerts = global.JobhuntJobsSmartAlerts.init(context);
  }
  if (global.JobhuntJobsWorkspace && typeof global.JobhuntJobsWorkspace.init === "function") {
    global.JobhuntJobsWorkspace.init(context);
  }
})(window);
