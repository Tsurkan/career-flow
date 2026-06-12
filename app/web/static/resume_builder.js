(function () {
  var cfg = document.getElementById("resume-builder-config");
  if (!cfg) return;
  var domHelpers = window.JobhuntDom;
  if (!domHelpers || !domHelpers.setTrustedHtml || !domHelpers.clearNode) {
    throw new Error("Missing JobhuntDom helpers");
  }

  var dataNode = document.getElementById("builder-data");
  var messagesNode = document.getElementById("resume-builder-messages");
  var stateNode = document.getElementById("builderState");
  var blocksRoot = document.getElementById("blocksRoot");
  var previewColumnNode = document.getElementById("previewColumn");
  var previewNode = document.getElementById("builderPreview");
  var saveBtn = document.getElementById("saveBuilderBtn");
  var restoreBackupBtn = document.getElementById("restoreBackupBtn");
  var autoSaveToggleNode = document.getElementById("autoSaveToggle");
  var addBlockBtn = document.getElementById("addBlockBtn");
  var addPresetNode = document.getElementById("newBlockPreset");
  var pdfDownloadLink = document.getElementById("downloadBuilderPdfLink");
  var snapshotNode = document.getElementById("resumeSnapshot");
  var savedAtLabelNode = document.getElementById("builderSavedAtLabel");
  var savedAtValueNode = document.getElementById("builderSavedAtValue");
  var backupAtLabelNode = document.getElementById("builderBackupAtLabel");
  var backupAtValueNode = document.getElementById("builderBackupAtValue");
  var reviewCards = Array.prototype.slice.call(document.querySelectorAll("[data-review-card]"));

  function requireConfig(name) {
    var value = cfg.dataset[name];
    if (value === undefined) throw new Error("Missing resume builder config: " + name);
    return value;
  }

  var saveUrl = requireConfig("saveUrl");
  var previewFragmentUrl = requireConfig("previewFragmentUrl");
  var pdfPreviewUrl = requireConfig("pdfPreviewUrl");

  var messages = {};
  if (!messagesNode) throw new Error("Missing resume builder messages");
  try {
    messages = JSON.parse(messagesNode.textContent || "{}");
  } catch (err) {
    throw new Error("Invalid resume builder messages JSON: " + err.message);
  }

  function msg(key) {
    if (!Object.prototype.hasOwnProperty.call(messages, key)) {
      throw new Error("Missing resume builder message: " + key);
    }
    return String(messages[key] || "");
  }

  function formatMsg(key, replacements) {
    var text = msg(key);
    Object.keys(replacements || {}).forEach(function (name) {
      text = text.replace("{" + name + "}", String(replacements[name]));
    });
    return text;
  }

  var blockKinds = [
    { value: "list", label: msg("kind_list") },
    { value: "paragraph", label: msg("kind_paragraph") },
    { value: "timeline", label: msg("kind_timeline") },
    { value: "languages", label: msg("kind_languages") },
    { value: "personal", label: msg("kind_personal") },
  ];

  var blockPresets = {
    profile: { section: "profile", title: msg("section_title_profile"), kind: "paragraph", items: [""] },
    experience: { section: "experience", title: msg("section_title_experience"), kind: "timeline", items: [] },
    education: { section: "education", title: msg("section_title_education"), kind: "timeline", items: [] },
    skills: { section: "skills", title: msg("section_title_skills"), kind: "list", items: [] },
    languages: { section: "languages", title: msg("section_title_languages"), kind: "languages", items: [] },
    courses: { section: "courses", title: msg("section_title_courses"), kind: "list", items: [] },
    custom_list: { section: "custom", title: msg("section_title_custom"), kind: "list", items: [] },
    custom_paragraph: { section: "custom", title: msg("section_title_custom"), kind: "paragraph", items: [""] },
  };

  var personalFields = [
    { key: "name", label: msg("personal_name") },
    { key: "address", label: msg("personal_address") },
    { key: "phone", label: msg("personal_phone") },
    { key: "email", label: msg("personal_email") },
    { key: "birth_date", label: msg("personal_birth_date") },
    { key: "birth_place", label: msg("personal_birth_place") },
    { key: "gender", label: msg("personal_gender") },
    { key: "driving_license", label: msg("personal_driving_license") },
    { key: "marital_status", label: msg("personal_marital_status") },
  ];

  var lockedSections = { personal: true };

  var draggingId = "";
  var collapsedBlocks = {};
  var isDirty = false;
  var saveInFlight = false;
  var autosaveTimer = null;
  var saveQueued = false;
  var changeSeq = 0;

  var builder = { version: 1, blocks: [] };
  try {
    var parsed = JSON.parse((dataNode && dataNode.textContent) || "{}");
    if (parsed && typeof parsed === "object") builder = parsed;
  } catch (_err) {
    builder = { version: 1, blocks: [] };
  }

  function uid() {
    return Math.random().toString(16).slice(2) + Date.now().toString(16);
  }

  function slug(text) {
    return String(text || "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
  }

  function normalizePersonalToken(text) {
    var raw = String(text || "").toLowerCase();
    if (!raw) return "";
    try {
      raw = raw.normalize("NFKD");
    } catch (_err) {
      // Keep best-effort behavior for older engines.
    }
    raw = raw.replace(/[\u0300-\u036f]/g, "");
    return raw.replace(/[^a-z0-9]+/g, "");
  }

  function canonicalPersonalKey(labelOrKey) {
    var token = normalizePersonalToken(labelOrKey);
    if (!token) return "";
    var mapping = {
      name: "name",
      email: "email",
      emailadresse: "email",
      eemailadresse: "email",
      mail: "email",
      phone: "phone",
      telefon: "phone",
      telefonnummer: "phone",
      targetrole: "target_role",
      zielposition: "target_role",
      position: "target_role",
      adresse: "address",
      anschrift: "address",
      address: "address",
      geburtsdatum: "birth_date",
      birthdate: "birth_date",
      geburtsort: "birth_place",
      birthplace: "birth_place",
      geschlecht: "gender",
      gender: "gender",
      fuhrerschein: "driving_license",
      fuehrerschein: "driving_license",
      drivinglicense: "driving_license",
      familienstand: "marital_status",
      maritalstatus: "marital_status",
      city: "city",
      country: "country",
      website: "website",
      linkedin: "linkedin",
    };
    return mapping[token] || slug(labelOrKey);
  }

  function normalizePersonalItems(items) {
    var rows = Array.isArray(items) ? items : [];
    var byKey = {};

    rows.forEach(function (row) {
      if (row && typeof row === "object") {
        var keyObj = canonicalPersonalKey(row.key || row.label || "");
        if (!keyObj) return;
        byKey[keyObj] = {
          key: keyObj,
          label: String(row.label || "").trim(),
          value: String(row.value || "").trim(),
        };
        return;
      }
      var raw = String(row || "").trim();
      if (!raw) return;
      var label = "";
      var value = raw;
      var parts = raw.split(":");
      if (parts.length > 1) {
        label = String(parts.shift() || "").trim();
        value = String(parts.join(":") || "").trim();
      }
      var keyRaw = canonicalPersonalKey(label || raw);
      if (!keyRaw) return;
      byKey[keyRaw] = {
        key: keyRaw,
        label: label,
        value: value,
      };
    });

    return personalFields.map(function (field) {
      var item = byKey[field.key] || {};
      return {
        key: field.key,
        label: field.label,
        value: String(item.value || "").trim(),
      };
    });
  }

  function normalizeCourseItems(items) {
    var rows = Array.isArray(items) ? items : [];
    var out = rows.map(function (row) {
      if (row && typeof row === "object") {
        return {
          id: String(row.id || uid()),
          line1: String(row.line1 || "").trim(),
          line2: String(row.line2 || "").trim(),
        };
      }
      var text = String(row || "").trim();
      if (!text) return null;
      var line1 = text;
      var line2 = "";
      var parts = text.split(" - ");
      if (parts.length > 1) {
        line1 = String(parts.shift() || "").trim();
        line2 = String(parts.join(" - ") || "").trim();
      }
      return {
        id: uid(),
        line1: line1,
        line2: line2,
      };
    }).filter(Boolean);
    return out;
  }

  function bindSnapshotWheelTrap() {
    if (!previewColumnNode) return;
    var onWheel = function (event) {
      if (window.innerWidth <= 1240) return;
      var maxScroll = previewColumnNode.scrollHeight - previewColumnNode.clientHeight;
      if (maxScroll <= 0) return;
      previewColumnNode.scrollTop += event.deltaY;
      event.preventDefault();
    };
    previewColumnNode.addEventListener("wheel", onWheel, { passive: false });
  }

  function bindImportReview() {
    reviewCards.forEach(function (card) {
      var hidden = card.querySelector("[data-review-input]");
      var buttons = Array.prototype.slice.call(card.querySelectorAll("[data-review-set]"));
      if (!hidden || !buttons.length) return;

      var applyState = function (value) {
        hidden.value = value || "keep";
        card.classList.remove("choice-import", "choice-keep");
        if (hidden.value === "import") card.classList.add("choice-import");
        else if (hidden.value === "keep") card.classList.add("choice-keep");
        buttons.forEach(function (btn) {
          btn.classList.toggle("active", btn.dataset.reviewSet === hidden.value);
        });
      };

      buttons.forEach(function (btn) {
        btn.addEventListener("click", function () {
          applyState(btn.dataset.reviewSet || "keep");
        });
      });

      applyState(hidden.value || "keep");
    });
  }

  function setState(text, isError) {
    if (!stateNode) return;
    stateNode.textContent = text || "";
    stateNode.className = "state" + (isError ? " err" : text ? " ok" : "");
  }

  function formatBuilderTimestamp(raw) {
    var text = String(raw || "").trim();
    if (!text) return "";
    var value = new Date(text);
    if (Number.isNaN(value.getTime())) return text;
    try {
      return value.toLocaleString("ru-RU", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch (_err) {
      return value.toISOString().slice(0, 16).replace("T", " ");
    }
  }

  function setTimestamp(node, labelNode, raw) {
    if (!node || !labelNode) return;
    var text = formatBuilderTimestamp(raw);
    node.dataset.raw = String(raw || "");
    node.textContent = text;
    labelNode.style.display = text ? "" : "none";
  }

  function syncStatusTimestamps(currentRaw, backupRaw) {
    setTimestamp(savedAtValueNode, savedAtLabelNode, currentRaw);
    if (backupRaw !== undefined) setTimestamp(backupAtValueNode, backupAtLabelNode, backupRaw);
  }

  function applyServerBuilderMetadata(payload) {
    if (!payload || typeof payload !== "object") return;
    if (payload.version !== undefined) {
      builder.version = Number(payload.version || 1);
    }
    if (payload.revision !== undefined) {
      builder.revision = Number(payload.revision || 0);
    }
    if (payload.updated_at !== undefined) {
      builder.updated_at = payload.updated_at;
    }
  }

  function ensureBuilder() {
    if (!builder || typeof builder !== "object") builder = {};
    if (!Array.isArray(builder.blocks)) builder.blocks = [];
    builder.version = 1;
    builder.revision = Number(builder.revision || 0);
  }

  function normalizeBlock(block) {
    var out = block && typeof block === "object" ? block : {};
    out.id = out.id || uid();
    out.section = String(out.section || "custom");
    out.title = String(out.title || msg("section_default"));
    out.kind = String(out.kind || "list");
    out.items = Array.isArray(out.items) ? out.items : [];
    if (out.kind === "timeline") {
      out.items = out.items.filter(function (row) { return row && typeof row === "object"; }).map(function (row) {
        return {
          id: String(row.id || uid()),
          date: String(row.date || ""),
          title: String(row.title || ""),
          subtitle: String(row.subtitle || ""),
          bullets: Array.isArray(row.bullets) ? row.bullets.map(function (b) { return String(b || ""); }) : [],
        };
      });
    }
    if (out.kind === "languages") {
      out.items = out.items.filter(function (row) { return row && typeof row === "object"; }).map(function (row) {
        return {
          id: String(row.id || uid()),
          name: String(row.name || ""),
          level: Number(row.level || 0),
        };
      });
    }
    if (out.kind === "personal") {
      out.items = normalizePersonalItems(out.items);
    }
    if (out.kind === "list" && out.section === "courses") {
      out.items = normalizeCourseItems(out.items);
    }
    if (out.kind === "list" || out.kind === "paragraph") {
      if (out.section === "courses" && out.kind === "list") {
        // Keep course rows as structured objects.
      } else {
        out.items = out.items.map(function (x) { return String(x || ""); });
      }
    }
    return out;
  }

  function normalizeAllBlocks() {
    ensureBuilder();
    builder.blocks = builder.blocks.map(normalizeBlock);
    var hasPersonal = builder.blocks.some(function (b) { return String(b.section || "") === "personal"; });
    if (!hasPersonal) {
      builder.blocks.unshift(normalizeBlock({
        id: uid(),
        section: "personal",
        title: msg("section_title_personal"),
        kind: "personal",
        items: [],
      }));
    }
  }

  function cloneData(value) {
    try {
      return JSON.parse(JSON.stringify(value));
    } catch (_err) {
      return value;
    }
  }

  function builderToText(model) {
    var lines = [];
    var blocks = Array.isArray(model.blocks) ? model.blocks : [];

    blocks.forEach(function (raw) {
      var block = normalizeBlock(cloneData(raw));
      if (block.title.trim()) lines.push(block.title.trim() + ":");

      if (block.kind === "personal") {
        block.items.forEach(function (row) {
          if (!row || typeof row !== "object") return;
          var label = String(row.label || "").trim();
          var value = String(row.value || "").trim();
          if (!value) return;
          lines.push("- " + (label ? (label + ": " + value) : value));
        });
      } else if (block.kind === "list" && block.section === "courses") {
        block.items.forEach(function (row) {
          if (!row || typeof row !== "object") return;
          var line1 = String(row.line1 || "").trim();
          var line2 = String(row.line2 || "").trim();
          if (!line1 && !line2) return;
          lines.push("- " + line1 + (line2 ? (" - " + line2) : ""));
        });
      } else if (block.kind === "list") {
        block.items.forEach(function (row) {
          var item = String(row || "").trim();
          if (item) lines.push("- " + item);
        });
      } else if (block.kind === "paragraph") {
        block.items.forEach(function (row) {
          var item = String(row || "").trim();
          if (item) lines.push(item);
        });
      } else if (block.kind === "timeline") {
        block.items.forEach(function (row) {
          if (!row || typeof row !== "object") return;
          var date = String(row.date || "").trim();
          var title = String(row.title || "").trim();
          var subtitle = String(row.subtitle || "").trim();
          var bullets = Array.isArray(row.bullets) ? row.bullets : [];
          if (date) lines.push(date);
          if (title) lines.push(title);
          if (subtitle) lines.push(subtitle);
          bullets.forEach(function (b) {
            var bullet = String(b || "").trim();
            if (bullet) lines.push("- " + bullet);
          });
        });
      } else if (block.kind === "languages") {
        block.items.forEach(function (row) {
          if (!row || typeof row !== "object") return;
          var name = String(row.name || "").trim();
          var level = Number(row.level || 0);
          if (!name) return;
          lines.push(level > 0 ? "- " + name + " (Level " + level + "/5)" : "- " + name);
        });
      }

      lines.push("");
    });

    return lines.join("\n").trim();
  }

  function refreshSnapshot() {
    if (!snapshotNode || !previewFragmentUrl) return Promise.resolve();
    var sep = previewFragmentUrl.indexOf("?") >= 0 ? "&" : "?";
    var url = previewFragmentUrl + sep + "v=" + Date.now().toString();
    return fetch(url, {
      headers: { "X-Requested-With": "XMLHttpRequest" },
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        return resp.text();
      })
      .then(function (html) {
        domHelpers.setTrustedHtml(snapshotNode, html || "");
      })
      .catch(function () {
        // Keep previous preview if fragment refresh fails.
      });
  }

  function refreshPreview() {
    if (previewNode) previewNode.value = builderToText(builder);
  }

  function scheduleAutosave() {
    if (autosaveTimer) {
      window.clearTimeout(autosaveTimer);
      autosaveTimer = null;
    }
    if (!autoSaveToggleNode || !autoSaveToggleNode.checked) return;
    autosaveTimer = window.setTimeout(function () {
      autosaveTimer = null;
      saveBuilder(false);
    }, 1200);
  }

  function markDirty() {
    changeSeq += 1;
    isDirty = true;
    setState(msg("state_dirty"), false);
    scheduleAutosave();
  }

  function saveBuilder(isManual) {
    if (!isDirty && !isManual) return Promise.resolve(true);
    if (saveInFlight) {
      saveQueued = true;
      return Promise.resolve(null);
    }

    var saveSeq = changeSeq;
    var saveSucceeded = false;
    saveInFlight = true;
    setState(msg("state_saving"), false);
    return postJson(saveUrl, builder)
      .then(function (res) {
        saveSucceeded = true;
        var previousUpdatedAt = builder.updated_at;
        if (res && res.builder) applyServerBuilderMetadata(res.builder);
        syncStatusTimestamps(builder.updated_at, previousUpdatedAt);
        if (res && typeof res.preview_text === "string" && previewNode) {
          previewNode.value = res.preview_text;
        } else {
          refreshPreview();
        }
        isDirty = changeSeq !== saveSeq;
        var afterSave = isManual ? refreshSnapshot() : Promise.resolve();
        return afterSave.then(function () {
          setState(isDirty ? msg("state_dirty") : msg("state_saved"), false);
          return true;
        });
      })
      .catch(function (err) {
        if (err && err.status === 409) {
          setState(msg("state_conflict"), true);
          return false;
        }
        setState(msg("state_save_error"), true);
        return false;
      })
      .finally(function () {
        saveInFlight = false;
        if (saveSucceeded && (saveQueued || isDirty)) {
          saveQueued = false;
          window.setTimeout(function () {
            saveBuilder(false);
          }, 0);
        }
      });
  }

  function waitUntilSaved(timeoutMs) {
    var timeout = Number(timeoutMs || 8000);
    return new Promise(function (resolve) {
      var started = Date.now();
      var probe = function () {
        if (!saveInFlight && !isDirty) {
          resolve(true);
          return;
        }
        if ((Date.now() - started) > timeout) {
          resolve(false);
          return;
        }
        window.setTimeout(probe, 80);
      };
      probe();
    });
  }

  function openPdfPreviewWindow(url) {
    var link = document.createElement("a");
    link.href = String(url || "");
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.click();
  }

  function removeBlock(index) {
    builder.blocks.splice(index, 1);
    markDirty();
    render();
  }

  function cloneBlock(index) {
    var raw = normalizeBlock(builder.blocks[index]);
    var copy = JSON.parse(JSON.stringify(raw));
    copy.id = uid();
    copy.title = (copy.title || msg("section_default")) + msg("section_copy_suffix");
    if (copy.kind === "timeline") {
      copy.items = (copy.items || []).map(function (row) {
        row.id = uid();
        return row;
      });
    }
    if (copy.kind === "languages") {
      copy.items = (copy.items || []).map(function (row) {
        row.id = uid();
        return row;
      });
    }
    builder.blocks.splice(index + 1, 0, copy);
    markDirty();
    render();
  }

  function createTextItemRow(items, idx, onChange) {
    var row = document.createElement("div");
    row.className = "item-row";

    var input = document.createElement("input");
    input.type = "text";
    input.value = String(items[idx] || "");
    input.placeholder = msg("placeholder_line");
    input.addEventListener("input", function () {
      items[idx] = input.value;
      if (typeof onChange === "function") onChange();
      markDirty();
    });
    row.appendChild(input);

    var del = document.createElement("button");
    del.type = "button";
    del.className = "tiny-btn danger";
    del.textContent = msg("delete");
    del.addEventListener("click", function () {
      items.splice(idx, 1);
      markDirty();
      render();
    });
    row.appendChild(del);
    return row;
  }

  function renderSimpleListEditor(block, parent) {
    if (!Array.isArray(block.items)) block.items = [];
    var listWrap = document.createElement("div");
    listWrap.className = "item-list";

    block.items.forEach(function (_row, idx) {
      listWrap.appendChild(createTextItemRow(block.items, idx, refreshPreview));
    });

    parent.appendChild(listWrap);

    var addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "tiny-btn";
    addBtn.textContent = msg("add_line");
    addBtn.addEventListener("click", function () {
      block.items.push("");
      markDirty();
      render();
    });
    parent.appendChild(addBtn);
  }

  function renderPersonalEditor(block, parent) {
    block.items = normalizePersonalItems(block.items);
    var listWrap = document.createElement("div");
    listWrap.className = "item-list";

    block.items.forEach(function (item) {
      var row = document.createElement("div");
      row.className = "item-row";
      row.style.gridTemplateColumns = "150px 1fr";

      var label = document.createElement("div");
      label.className = "muted";
      label.style.fontSize = "12px";
      label.style.fontWeight = "700";
      label.textContent = String(item.label || "");
      row.appendChild(label);

      var input = document.createElement("input");
      input.type = "text";
      input.value = String(item.value || "");
      input.placeholder = msg("placeholder_value");
      input.addEventListener("input", function () {
        item.value = input.value;
        refreshPreview();
        markDirty();
      });
      row.appendChild(input);

      listWrap.appendChild(row);
    });

    parent.appendChild(listWrap);
  }

  function renderCoursesEditor(block, parent) {
    block.items = normalizeCourseItems(block.items);
    var listWrap = document.createElement("div");
    listWrap.className = "timeline-list";

    block.items.forEach(function (item, idx) {
      var card = document.createElement("div");
      card.className = "timeline-item";

      var line1 = document.createElement("input");
      line1.type = "text";
      line1.placeholder = msg("placeholder_course_line1");
      line1.value = String(item.line1 || "");
      line1.addEventListener("input", function () {
        item.line1 = line1.value;
        refreshPreview();
        markDirty();
      });
      card.appendChild(line1);

      var line2 = document.createElement("input");
      line2.type = "text";
      line2.placeholder = msg("placeholder_course_line2");
      line2.value = String(item.line2 || "");
      line2.style.marginTop = "6px";
      line2.addEventListener("input", function () {
        item.line2 = line2.value;
        refreshPreview();
        markDirty();
      });
      card.appendChild(line2);

      var actions = document.createElement("div");
      actions.className = "row";
      actions.style.marginTop = "6px";
      var del = document.createElement("button");
      del.type = "button";
      del.className = "tiny-btn danger";
      del.textContent = msg("delete_entry");
      del.addEventListener("click", function () {
        block.items.splice(idx, 1);
        markDirty();
        render();
      });
      actions.appendChild(del);
      card.appendChild(actions);

      listWrap.appendChild(card);
    });

    parent.appendChild(listWrap);

    var addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "tiny-btn";
    addBtn.textContent = msg("add_course");
    addBtn.addEventListener("click", function () {
      block.items.push({ id: uid(), line1: "", line2: "" });
      markDirty();
      render();
    });
    parent.appendChild(addBtn);
  }

  function renderParagraphEditor(block, parent) {
    var area = document.createElement("textarea");
    area.value = (Array.isArray(block.items) ? block.items : []).join("\n");
    area.placeholder = msg("placeholder_section_text");
    area.addEventListener("input", function () {
      block.items = area.value.split("\n").map(function (x) { return x.trim(); }).filter(Boolean);
      refreshPreview();
      markDirty();
    });
    parent.appendChild(area);
  }

  function renderTimelineEditor(block, parent) {
    if (!Array.isArray(block.items)) block.items = [];
    var list = document.createElement("div");
    list.className = "timeline-list";

    block.items.forEach(function (item, idx) {
      if (!item || typeof item !== "object") item = { id: uid(), date: "", title: "", subtitle: "", bullets: [] };
      if (!Array.isArray(item.bullets)) item.bullets = [];
      block.items[idx] = item;

      var card = document.createElement("div");
      card.className = "timeline-item";

      var grid = document.createElement("div");
      grid.className = "timeline-grid";

      var dateInput = document.createElement("input");
      dateInput.type = "text";
      dateInput.placeholder = msg("placeholder_date_range");
      dateInput.value = String(item.date || "");
      dateInput.addEventListener("input", function () {
        item.date = dateInput.value;
        refreshPreview();
        markDirty();
      });
      grid.appendChild(dateInput);

      var titleInput = document.createElement("input");
      titleInput.type = "text";
      titleInput.placeholder = msg("placeholder_title");
      titleInput.value = String(item.title || "");
      titleInput.addEventListener("input", function () {
        item.title = titleInput.value;
        refreshPreview();
        markDirty();
      });
      grid.appendChild(titleInput);

      card.appendChild(grid);

      var subInput = document.createElement("input");
      subInput.type = "text";
      subInput.placeholder = msg("placeholder_subtitle");
      subInput.value = String(item.subtitle || "");
      subInput.addEventListener("input", function () {
        item.subtitle = subInput.value;
        refreshPreview();
        markDirty();
      });
      card.appendChild(subInput);

      var bulletsWrap = document.createElement("div");
      bulletsWrap.className = "timeline-bullets";
      item.bullets.forEach(function (_bullet, bIdx) {
        var row = createTextItemRow(item.bullets, bIdx, refreshPreview);
        bulletsWrap.appendChild(row);
      });
      card.appendChild(bulletsWrap);

      var rowActions = document.createElement("div");
      rowActions.className = "row";
      rowActions.style.marginTop = "6px";

      var addBullet = document.createElement("button");
      addBullet.type = "button";
      addBullet.className = "tiny-btn";
      addBullet.textContent = msg("add_bullet");
      addBullet.addEventListener("click", function () {
        item.bullets.push("");
        markDirty();
        render();
      });
      rowActions.appendChild(addBullet);

      var delEntry = document.createElement("button");
      delEntry.type = "button";
      delEntry.className = "tiny-btn danger";
      delEntry.textContent = msg("delete_entry");
      delEntry.addEventListener("click", function () {
        block.items.splice(idx, 1);
        markDirty();
        render();
      });
      rowActions.appendChild(delEntry);

      card.appendChild(rowActions);
      list.appendChild(card);
    });

    parent.appendChild(list);

    var addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "tiny-btn";
    addBtn.textContent = msg("add_entry");
    addBtn.addEventListener("click", function () {
      block.items.push({ id: uid(), date: "", title: "", subtitle: "", bullets: [] });
      markDirty();
      render();
    });
    parent.appendChild(addBtn);
  }

  function renderLanguagesEditor(block, parent) {
    if (!Array.isArray(block.items)) block.items = [];
    var list = document.createElement("div");
    list.className = "languages-list";

    block.items.forEach(function (item, idx) {
      if (!item || typeof item !== "object") item = { id: uid(), name: "", level: 0 };
      block.items[idx] = item;

      var row = document.createElement("div");
      row.className = "language-row";

      var left = document.createElement("div");
      left.className = "row";
      left.style.width = "100%";

      var nameInput = document.createElement("input");
      nameInput.type = "text";
      nameInput.placeholder = msg("placeholder_language");
      nameInput.value = String(item.name || "");
      nameInput.style.flex = "1";
      nameInput.addEventListener("input", function () {
        item.name = nameInput.value;
        refreshPreview();
        markDirty();
      });
      left.appendChild(nameInput);

      var levelSelect = document.createElement("select");
      levelSelect.style.maxWidth = "130px";
      [0, 1, 2, 3, 4, 5].forEach(function (v) {
        var opt = document.createElement("option");
        opt.value = String(v);
        opt.textContent = v === 0 ? msg("level_none") : formatMsg("level_value", { value: v });
        if (Number(item.level || 0) === v) opt.selected = true;
        levelSelect.appendChild(opt);
      });
      levelSelect.addEventListener("change", function () {
        item.level = Number(levelSelect.value || 0);
        refreshPreview();
        markDirty();
      });
      left.appendChild(levelSelect);

      row.appendChild(left);

      var delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "tiny-btn danger";
      delBtn.textContent = msg("delete");
      delBtn.addEventListener("click", function () {
        block.items.splice(idx, 1);
        markDirty();
        render();
      });
      row.appendChild(delBtn);

      list.appendChild(row);
    });

    parent.appendChild(list);

    var addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "tiny-btn";
    addBtn.textContent = msg("add_language");
    addBtn.addEventListener("click", function () {
      block.items.push({ id: uid(), name: "", level: 0 });
      markDirty();
      render();
    });
    parent.appendChild(addBtn);
  }

  function clearDropClasses() {
    if (!blocksRoot) return;
    var cards = blocksRoot.querySelectorAll(".block");
    cards.forEach(function (card) {
      card.classList.remove("drop-before");
      card.classList.remove("drop-after");
    });
  }

  function reorderBlocksByDrop(sourceId, targetIndex, placeAfter) {
    var fromIndex = -1;
    for (var i = 0; i < builder.blocks.length; i++) {
      if (String(builder.blocks[i].id) === String(sourceId)) {
        fromIndex = i;
        break;
      }
    }
    if (fromIndex < 0 || targetIndex < 0) return;

    var insertIndex = targetIndex + (placeAfter ? 1 : 0);
    var moved = builder.blocks.splice(fromIndex, 1)[0];
    if (fromIndex < insertIndex) insertIndex -= 1;
    if (insertIndex < 0) insertIndex = 0;
    if (insertIndex > builder.blocks.length) insertIndex = builder.blocks.length;
    builder.blocks.splice(insertIndex, 0, moved);
    markDirty();
  }

  function summarizeBlock(block) {
    if (!block || typeof block !== "object") return "";
    var items = Array.isArray(block.items) ? block.items : [];
    if (block.kind === "paragraph") {
      var joined = items.map(function (row) { return String(row || "").trim(); }).filter(Boolean).join(" ");
      return joined ? joined.slice(0, 120) + (joined.length > 120 ? "..." : "") : msg("empty_paragraph");
    }
    if (block.kind === "timeline") {
      return items.length ? (msg("entries_count_prefix") + items.length) : msg("no_entries");
    }
    if (block.kind === "languages") {
      var langs = items.map(function (row) {
        return row && typeof row === "object" ? String(row.name || "").trim() : "";
      }).filter(Boolean);
      return langs.length ? langs.slice(0, 3).join(", ") + (langs.length > 3 ? "..." : "") : msg("no_languages");
    }
    if (block.kind === "personal") {
      var values = items.map(function (row) {
        return row && typeof row === "object" ? String(row.value || "").trim() : "";
      }).filter(Boolean);
      return values.length ? (msg("fields_count_prefix") + values.length) : msg("no_data");
    }
    if (block.kind === "list") {
      return items.length ? (msg("items_count_prefix") + items.length) : msg("empty_list");
    }
    return "";
  }

  function render() {
    normalizeAllBlocks();
    if (!blocksRoot) return;
    domHelpers.clearNode(blocksRoot);

    if (!builder.blocks.length) {
      var empty = document.createElement("div");
      empty.className = "empty-note";
      empty.textContent = msg("empty_blocks");
      blocksRoot.appendChild(empty);
      refreshPreview();
      return;
    }

    builder.blocks.forEach(function (block, idx) {
      if (!Object.prototype.hasOwnProperty.call(collapsedBlocks, String(block.id || ""))) {
        collapsedBlocks[String(block.id || "")] = true;
      }
      var isCollapsed = Boolean(collapsedBlocks[String(block.id || "")]);

      var card = document.createElement("div");
      card.className = "block";
      card.dataset.blockId = String(block.id || "");
      card.dataset.blockIndex = String(idx);
      card.addEventListener("dragover", function (event) {
        if (!draggingId) return;
        event.preventDefault();
        clearDropClasses();
        var rect = card.getBoundingClientRect();
        var placeAfter = (event.clientY - rect.top) > (rect.height / 2);
        card.classList.add(placeAfter ? "drop-after" : "drop-before");
      });
      card.addEventListener("dragleave", function () {
        card.classList.remove("drop-before");
        card.classList.remove("drop-after");
      });
      card.addEventListener("drop", function (event) {
        event.preventDefault();
        if (!draggingId) return;
        var rect = card.getBoundingClientRect();
        var placeAfter = (event.clientY - rect.top) > (rect.height / 2);
        reorderBlocksByDrop(draggingId, idx, placeAfter);
        draggingId = "";
        render();
      });

      var head = document.createElement("div");
      head.className = "block-head";
      head.addEventListener("click", function (event) {
        var target = event.target;
        if (!(target instanceof HTMLElement)) return;
        if (target.closest("input, select, textarea, button")) return;
        var key = String(block.id || "");
        collapsedBlocks[key] = !Boolean(collapsedBlocks[key]);
        render();
      });

      var collapseBtn = document.createElement("button");
      collapseBtn.type = "button";
      collapseBtn.className = "tiny-btn no-dirty";
      collapseBtn.title = isCollapsed ? msg("expand_block") : msg("collapse_block");
      collapseBtn.textContent = isCollapsed ? "▸" : "▾";
      collapseBtn.addEventListener("click", function () {
        var key = String(block.id || "");
        collapsedBlocks[key] = !Boolean(collapsedBlocks[key]);
        render();
      });
      head.appendChild(collapseBtn);

      var handle = document.createElement("button");
      handle.type = "button";
      handle.className = "drag-handle";
      handle.title = msg("drag_block");
      handle.textContent = "≡";
      handle.draggable = true;
      handle.addEventListener("dragstart", function (event) {
        draggingId = String(block.id || "");
        card.classList.add("dragging");
        if (event.dataTransfer) {
          event.dataTransfer.effectAllowed = "move";
          try {
            event.dataTransfer.setData("text/plain", draggingId);
          } catch (_err) {
            // Some browsers restrict custom drag data here.
          }
        }
      });
      handle.addEventListener("dragend", function () {
        draggingId = "";
        card.classList.remove("dragging");
        clearDropClasses();
      });
      head.appendChild(handle);

      var main = document.createElement("div");
      main.className = "block-main";

      var titleInput = document.createElement("input");
      titleInput.type = "text";
      titleInput.value = block.title || "";
      titleInput.placeholder = msg("placeholder_section_title");
      titleInput.addEventListener("input", function () {
        block.title = titleInput.value;
        refreshPreview();
        markDirty();
      });
      main.appendChild(titleInput);

      var sectionInput = document.createElement("input");
      sectionInput.type = "text";
      sectionInput.value = block.section || "";
      sectionInput.placeholder = msg("placeholder_section_key");
      sectionInput.style.maxWidth = "170px";
      sectionInput.addEventListener("input", function () {
        block.section = sectionInput.value;
        markDirty();
      });
      if (lockedSections[String(block.section || "")]) sectionInput.disabled = true;
      main.appendChild(sectionInput);

      var kindSelect = document.createElement("select");
      kindSelect.style.maxWidth = "160px";
      blockKinds.forEach(function (kind) {
        var opt = document.createElement("option");
        opt.value = kind.value;
        opt.textContent = kind.label;
        if (kind.value === block.kind) opt.selected = true;
        kindSelect.appendChild(opt);
      });
      kindSelect.addEventListener("change", function () {
        block.kind = kindSelect.value;
        block.items = [];
        markDirty();
        render();
      });
      if (lockedSections[String(block.section || "")]) kindSelect.disabled = true;
      main.appendChild(kindSelect);

      head.appendChild(main);

      if (isCollapsed) {
        var summary = document.createElement("div");
        summary.className = "block-summary";
        summary.textContent = summarizeBlock(block);
        head.appendChild(summary);
      }

      var actions = document.createElement("div");
      actions.className = "block-actions";

      var cloneBtn = document.createElement("button");
      cloneBtn.type = "button";
      cloneBtn.className = "tiny-btn";
      cloneBtn.textContent = msg("duplicate");
      cloneBtn.addEventListener("click", function () { cloneBlock(idx); });
      actions.appendChild(cloneBtn);

      var delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "tiny-btn danger";
      delBtn.textContent = msg("delete");
      delBtn.addEventListener("click", function () { removeBlock(idx); });
      if (lockedSections[String(block.section || "")]) delBtn.disabled = true;
      actions.appendChild(delBtn);

      head.appendChild(actions);
      card.appendChild(head);

      var body = document.createElement("div");
      body.className = "block-body";
      if (isCollapsed) {
        body.style.display = "none";
      } else {
        if (block.kind === "timeline") renderTimelineEditor(block, body);
        else if (block.kind === "languages") renderLanguagesEditor(block, body);
        else if (block.kind === "personal") renderPersonalEditor(block, body);
        else if (block.kind === "list" && block.section === "courses") renderCoursesEditor(block, body);
        else if (block.kind === "paragraph") renderParagraphEditor(block, body);
        else renderSimpleListEditor(block, body);
      }

      card.appendChild(body);
      blocksRoot.appendChild(card);
    });

    refreshPreview();
  }

  function postJson(url, payload) {
    return fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
      },
      body: JSON.stringify(payload || {}),
    }).then(function (resp) {
      return resp.json().catch(function () {
        return {};
      }).then(function (data) {
        if (!resp.ok) {
          var error = new Error("HTTP " + resp.status);
          error.status = resp.status;
          error.data = data || {};
          throw error;
        }
        return data;
      });
    });
  }

  function createBlockFromPreset(key) {
    var preset = blockPresets[key] || blockPresets.custom_list;
    var block = JSON.parse(JSON.stringify(preset));
    block.id = uid();
    if (!Array.isArray(block.items)) block.items = [];
    return normalizeBlock(block);
  }

  if (saveBtn) {
    saveBtn.addEventListener("click", function () {
      saveBuilder(true);
    });
  }

  if (restoreBackupBtn) {
    restoreBackupBtn.addEventListener("click", function (event) {
      if (!isDirty && !saveInFlight) return;
      var ok = window.confirm(msg("confirm_restore_backup"));
      if (!ok) event.preventDefault();
    });
  }

  if (addBlockBtn) {
    addBlockBtn.addEventListener("click", function () {
      ensureBuilder();
      var presetKey = addPresetNode ? String(addPresetNode.value || "custom_list") : "custom_list";
      if (presetKey === "personal" && builder.blocks.some(function (b) { return String((b && b.section) || "") === "personal"; })) {
        setState(msg("personal_exists"), false);
        return;
      }
      builder.blocks.push(createBlockFromPreset(presetKey));
      markDirty();
      render();
    });
  }

  if (pdfDownloadLink && pdfPreviewUrl) {
    pdfDownloadLink.href = pdfPreviewUrl;
    pdfDownloadLink.addEventListener("click", function (event) {
      event.preventDefault();
      if (autosaveTimer) {
        window.clearTimeout(autosaveTimer);
        autosaveTimer = null;
      }

      var openPdf = function () {
        var sep = pdfPreviewUrl.indexOf("?") >= 0 ? "&" : "?";
        openPdfPreviewWindow(pdfPreviewUrl + sep + "v=" + Date.now().toString());
      };

      if (!isDirty && !saveInFlight) {
        openPdf();
        return;
      }

      saveBuilder(true).then(function (savedOk) {
        return waitUntilSaved(8000).then(function (clean) {
          return savedOk !== false && clean;
        });
      }).then(function (canOpen) {
        if (!canOpen) {
          setState(msg("save_before_pdf"), true);
          return;
        }
        openPdf();
      });
    });
  }

  if (blocksRoot) {
    blocksRoot.addEventListener("input", function () {
      markDirty();
    });
    blocksRoot.addEventListener("change", function () {
      markDirty();
    });
    blocksRoot.addEventListener("click", function (event) {
      var target = event.target;
      if (!(target instanceof HTMLElement)) return;
      if (target.closest("button")) {
        if (target.closest(".drag-handle")) return;
        if (target.closest(".no-dirty")) return;
        markDirty();
      }
    });
  }

  window.addEventListener("beforeunload", function (event) {
    if (!isDirty && !saveInFlight) return;
    event.preventDefault();
    event.returnValue = "";
  });

  render();
  syncStatusTimestamps(
    savedAtValueNode ? savedAtValueNode.dataset.raw : "",
    backupAtValueNode ? backupAtValueNode.dataset.raw : ""
  );
  refreshSnapshot();
  bindSnapshotWheelTrap();
  bindImportReview();
})();
