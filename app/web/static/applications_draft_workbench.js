(function () {
  var cfg = document.getElementById("draft-workbench-config");
  if (!cfg) return;
  var domHelpers = window.JobhuntDom;
  if (!domHelpers || !domHelpers.setTrustedHtml || !domHelpers.copyText) {
    throw new Error("Missing JobhuntDom helpers");
  }

  var dataNode = document.getElementById("draft-data");
  var draft = {};
  try {
    draft = JSON.parse((dataNode && dataNode.textContent) || "{}");
  } catch (_err) {
    draft = {};
  }

  var sectionTabs = document.querySelectorAll("#sectionTabs .tab-btn[data-section]");
  var textarea = document.getElementById("draftText");
  var draftEditorPane = document.getElementById("draftEditorPane");
  var resumeModeTabs = document.getElementById("resumeModeTabs");
  var resumeModeButtons = document.querySelectorAll("#resumeModeTabs [data-resume-mode]");
  var letterModeTabs = document.getElementById("letterModeTabs");
  var letterModeButtons = document.querySelectorAll("#letterModeTabs [data-letter-mode]");
  var resumeViewPane = document.getElementById("resumeViewPane");
  var resumeViewContent = document.getElementById("resumeViewContent");
  var pdfPreviewPane = document.getElementById("pdfPreviewPane");
  var pdfPreviewFrame = document.getElementById("pdfPreviewFrame");
  var pdfPreviewStatus = document.getElementById("pdfPreviewStatus");
  var pdfPreviewStyleLabel = document.getElementById("pdfPreviewStyleLabel");
  var pdfPreviewPlaceholderLink = document.getElementById("pdfPreviewPlaceholderLink");
  var llmPane = document.getElementById("llmPane");
  var llmPromptText = document.getElementById("llmPromptText");
  var llmResponseText = document.getElementById("llmResponseText");
  var llmReviewMeta = document.getElementById("llmReviewMeta");
  var llmReviewPreviewNode = document.getElementById("llmReviewPreview");
  var actionCenterNode = document.getElementById("actionCenter");
  var actionPanel = document.getElementById("actionPanel");
  var stateNode = document.getElementById("draftState");
  var saveBtn = document.getElementById("saveBtn");
  var sectionSaveBtn = document.getElementById("sectionSaveBtn");
  var sectionCopyBtn = document.getElementById("sectionCopyBtn");
  var copyLlmPromptBtn = document.getElementById("copyLlmPromptBtn");
  var saveLlmReviewBtn = document.getElementById("saveLlmReviewBtn");
  var undoBtn = document.getElementById("undoBtn");
  var reviewBtn = document.getElementById("reviewBtn");
  var returnBtn = document.getElementById("returnBtn");
  var exportLink = document.getElementById("exportPdfLink");
  var pdfStyleSelect = document.getElementById("pdfStyleSelect");
  var pdfStyleRow = document.getElementById("pdfStyleRow");
  var currentStepTitle = document.getElementById("currentStepTitle");
  var currentStepHint = document.getElementById("currentStepHint");
  var llmReadyBadge = document.getElementById("llmReadyBadge");

  if (!textarea || !saveBtn || !exportLink) {
    return;
  }

  function requireConfig(name) {
    var value = cfg.dataset[name];
    if (value === undefined) throw new Error("Missing draft workbench config: " + name);
    return value;
  }

  var activeSection = requireConfig("activeSection").toLowerCase();
  var saveUrl = requireConfig("saveUrl");
  var llmReviewUrl = requireConfig("llmReviewUrl");
  var actionDecisionUrl = requireConfig("actionDecisionUrl");
  var undoUrl = requireConfig("undoUrl");
  var reviewUrl = requireConfig("reviewUrl");
  var returnUrl = requireConfig("returnUrl");
  var exportBase = requireConfig("exportBase");
  var pdfStyle = "ats";

  var msgSaving = requireConfig("msgSaving");
  var msgSaved = requireConfig("msgSaved");
  var msgSaveConfirm = requireConfig("msgSaveConfirm");
  var msgSaveError = requireConfig("msgSaveError");
  var msgReviewed = requireConfig("msgReviewed");
  var msgReviewError = requireConfig("msgReviewError");
  var msgReturned = requireConfig("msgReturned");
  var msgReturnError = requireConfig("msgReturnError");
  var msgLlmSaved = requireConfig("msgLlmSaved");
  var msgLlmSaveError = requireConfig("msgLlmSaveError");
  var msgLlmNeedsFix = requireConfig("msgLlmNeedsFix");
  var msgLlmCopied = requireConfig("msgLlmCopied");
  var msgLlmCopyError = requireConfig("msgLlmCopyError");
  var msgCopyTextDone = requireConfig("msgCopyTextDone");
  var msgCopyTextError = requireConfig("msgCopyTextError");
  var msgUndoDone = requireConfig("msgUndoDone");
  var msgUndoError = requireConfig("msgUndoError");
  var msgActionSaved = requireConfig("msgActionSaved");
  var msgActionRebuilt = requireConfig("msgActionRebuilt");
  var msgActionError = requireConfig("msgActionError");
  var stepWaitTitle = requireConfig("stepWaitTitle");
  var stepWaitHint = requireConfig("stepWaitHint");
  var stepReadyTitle = requireConfig("stepReadyTitle");
  var stepReadyHint = requireConfig("stepReadyHint");
  var badgeWait = requireConfig("badgeWait");
  var badgeReady = requireConfig("badgeReady");
  var pdfStatusChecking = requireConfig("pdfStatusChecking");
  var pdfStatusReady = requireConfig("pdfStatusReady");
  var pdfStatusWarn = requireConfig("pdfStatusWarn");
  var pdfPreviewTitleResume = requireConfig("pdfPreviewTitleResume");
  var pdfPreviewTitleLetter = requireConfig("pdfPreviewTitleLetter");
  var jobId = String(requireConfig("jobId")).trim();
  var storageKey = jobId ? ("jobhunt:draft-workbench:" + jobId) : "";
  var resumeMode = "view";
  var letterMode = "edit";
  var pdfPreviewVersion = 0;
  var pdfPreviewStatusRequestId = 0;
  var pdfPreviewBlobUrl = "";
  var pdfPreviewLoadedUrl = "";
  var editorBuffers = {
    resume: null,
    letter: null
  };

  function readStoredUiState() {
    if (!storageKey || !window.localStorage) return {};
    try {
      var raw = window.localStorage.getItem(storageKey);
      var parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_err) {
      return {};
    }
  }

  function persistUiState() {
    if (!storageKey || !window.localStorage) return;
    try {
      window.localStorage.setItem(storageKey, JSON.stringify({
        activeSection: activeSection,
        resumeMode: resumeMode,
        letterMode: letterMode
      }));
    } catch (_err) {}
  }

  (function restoreUiState() {
    var stored = readStoredUiState();
    var storedSection = String((stored || {}).activeSection || "").toLowerCase();
    var storedResumeMode = String((stored || {}).resumeMode || "").toLowerCase();
    var storedLetterMode = String((stored || {}).letterMode || "").toLowerCase();
    if (storedSection === "resume" || storedSection === "letter" || storedSection === "llm") {
      activeSection = storedSection;
    }
    if (storedResumeMode === "view" || storedResumeMode === "edit" || storedResumeMode === "pdf_preview") {
      resumeMode = storedResumeMode;
    }
    if (storedLetterMode === "edit" || storedLetterMode === "pdf_preview") {
      letterMode = storedLetterMode;
    }
  })();

  function llmReady() {
    return !!(((draft || {}).llm_review || {}).parse_ok);
  }

  function textField(section) {
    return section + "_text";
  }

  function persistedText(section) {
    return String(draft[textField(section)] || "");
  }

  function currentEditorValue(section) {
    if (Object.prototype.hasOwnProperty.call(editorBuffers, section) && editorBuffers[section] !== null) {
      return String(editorBuffers[section] || "");
    }
    return persistedText(section);
  }

  function clearEditorBuffer(section) {
    if (Object.prototype.hasOwnProperty.call(editorBuffers, section)) {
      editorBuffers[section] = null;
    }
  }

  function resetEditorBuffers() {
    Object.keys(editorBuffers).forEach(function (section) {
      editorBuffers[section] = null;
    });
  }

  function bumpPdfPreviewVersion() {
    pdfPreviewVersion += 1;
  }

  function pdfPreviewFrameUrl(baseUrl) {
    var sep = baseUrl.indexOf("?") >= 0 ? "&" : "?";
    return baseUrl + sep + "v=" + encodeURIComponent(String(pdfPreviewVersion));
  }

  function setPdfPreviewStatus(text, mode) {
    if (!pdfPreviewStatus) return;
    pdfPreviewStatus.textContent = String(text || "");
    pdfPreviewStatus.classList.toggle("ok", mode === "ok");
    pdfPreviewStatus.classList.toggle("warn", mode === "warn");
    pdfPreviewStatus.classList.toggle("muted", !mode);
  }

  function clearPdfPreviewBlob() {
    if (pdfPreviewBlobUrl && window.URL && window.URL.revokeObjectURL) {
      try {
        window.URL.revokeObjectURL(pdfPreviewBlobUrl);
      } catch (_err) {}
    }
    pdfPreviewBlobUrl = "";
    pdfPreviewLoadedUrl = "";
  }

  function cancelPdfPreviewLoad() {
    pdfPreviewStatusRequestId += 1;
    clearPdfPreviewBlob();
  }

  function pdfStatusTextFromHeaders(headers) {
    var ready = headers.get("X-JobHunt-PDF-Ready") === "1";
    var pages = headers.get("X-JobHunt-PDF-Pages") || "0";
    var rendered = headers.get("X-JobHunt-PDF-Rendered-Pages") || "0";
    var chars = headers.get("X-JobHunt-PDF-Text-Chars") || "0";
    var renderer = headers.get("X-JobHunt-PDF-Renderer") || "";
    var label = ready ? pdfStatusReady : pdfStatusWarn;
    var details = "pages " + pages + ", rendered " + rendered + ", text " + chars;
    if (renderer) details += ", " + renderer;
    return {
      text: label + " - " + details,
      mode: ready ? "ok" : "warn"
    };
  }

  function loadPdfPreview(url) {
    if (!pdfPreviewFrame) return;
    if (!window.fetch || !window.URL || !window.URL.createObjectURL) {
      pdfPreviewFrame.setAttribute("src", url);
      setPdfPreviewStatus("", "");
      return;
    }
    var requestId = ++pdfPreviewStatusRequestId;
    pdfPreviewLoadedUrl = url;
    setPdfPreviewStatus(pdfStatusChecking, "");
    fetch(url, {
      method: "GET",
      cache: "no-store",
      headers: {
        "X-Requested-With": "XMLHttpRequest",
      },
    }).then(function (resp) {
      if (requestId !== pdfPreviewStatusRequestId || pdfPreviewLoadedUrl !== url) return null;
      if (!resp.ok) {
        setPdfPreviewStatus(pdfStatusWarn, "warn");
        pdfPreviewFrame.setAttribute("src", url);
        return null;
      }
      var status = pdfStatusTextFromHeaders(resp.headers);
      setPdfPreviewStatus(status.text, status.mode);
      return resp.blob();
    }).then(function (blob) {
      if (!blob || requestId !== pdfPreviewStatusRequestId || pdfPreviewLoadedUrl !== url) return;
      clearPdfPreviewBlob();
      pdfPreviewLoadedUrl = url;
      pdfPreviewBlobUrl = window.URL.createObjectURL(blob);
      pdfPreviewFrame.setAttribute("src", pdfPreviewBlobUrl);
    }).catch(function () {
      if (requestId !== pdfPreviewStatusRequestId) return;
      setPdfPreviewStatus(pdfStatusWarn, "warn");
      pdfPreviewFrame.setAttribute("src", url);
    });
  }

  function autosizeDraftTextarea() {
    if (!textarea || textarea.style.display === "none") return;
    var minimumHeight = activeSection === "letter" ? 220 : 420;
    textarea.style.height = "auto";
    var nextHeight = Math.max(minimumHeight, textarea.scrollHeight || 0);
    textarea.style.height = String(nextHeight) + "px";
  }

  function updateSaveVisibility() {
    if (activeSection === "llm") return;
    if (saveBtn) {
      saveBtn.style.display = "none";
      saveBtn.disabled = true;
    }
    if (sectionSaveBtn) {
      sectionSaveBtn.style.display = "none";
      sectionSaveBtn.disabled = true;
    }
    if (sectionCopyBtn) {
      sectionCopyBtn.style.display = "none";
      sectionCopyBtn.disabled = true;
    }
    if (activeSection === "resume" && resumeMode !== "edit") {
      return;
    }
    if (activeSection === "letter" && letterMode !== "edit") {
      return;
    }
    var current = String(textarea.value || "");
    var persisted = persistedText(activeSection);
    var disabled = current === persisted;
    if (activeSection === "letter") {
      if (sectionSaveBtn) {
        sectionSaveBtn.style.display = "";
        sectionSaveBtn.disabled = disabled;
      }
      if (sectionCopyBtn) {
        sectionCopyBtn.style.display = "";
        sectionCopyBtn.disabled = !String(textarea.value || "").trim();
      }
      return;
    }
    if (saveBtn) {
      saveBtn.style.display = "";
      saveBtn.disabled = disabled;
    }
  }

  function updateUndoVisibility() {
    if (!undoBtn) return;
    if (activeSection === "llm") {
      undoBtn.style.display = "none";
      return;
    }
    var canUndo = !!(((draft || {}).can_undo || {})[activeSection]);
    undoBtn.style.display = canUndo ? "" : "none";
  }

  function setState(text, isError) {
    if (!stateNode) return;
    stateNode.textContent = text || "";
    stateNode.className = isError ? "state warn" : "state muted";
  }

  function applyTabState() {
    var ready = llmReady();
    sectionTabs.forEach(function (btn) {
      var sec = (btn.getAttribute("data-section") || "").toLowerCase();
      if (sec !== "llm") {
        btn.style.display = ready ? "" : "none";
      }
      btn.classList.toggle("active", sec === activeSection);
    });
  }

  function applyServerFragments() {
    var fragments = (draft && draft.fragments) || {};
    if (llmPromptText) {
      llmPromptText.value = String((((draft || {}).llm_review || {}).prompt_text) || "");
    }
    if (llmResponseText) {
      llmResponseText.value = String((((draft || {}).llm_review || {}).response_text) || "");
    }
    if (llmReviewMeta) {
      llmReviewMeta.textContent = String(fragments.llm_review_meta_text || "");
    }
    if (llmReviewPreviewNode) {
      domHelpers.setTrustedHtml(llmReviewPreviewNode, String(fragments.llm_review_preview_html || ""));
    }
    if (actionCenterNode) {
      domHelpers.setTrustedHtml(actionCenterNode, String(fragments.action_center_html || ""));
    }
    if (resumeViewContent) {
      domHelpers.setTrustedHtml(resumeViewContent, String(fragments.resume_view_html || ""));
    }
  }

  function copyTextValue(value, focusNode, successMessage, errorMessage) {
    var text = String(value || "");
    if (!text.trim()) {
      setState(errorMessage, true);
      return;
    }
    var copyPromise;
    copyPromise = domHelpers.copyText(text, focusNode);
    copyPromise.then(function () {
      setState(successMessage, false);
    }).catch(function () {
      setState(errorMessage, true);
    });
  }

  function applyResumeModeState() {
    var showResumeMode = llmReady() && activeSection === "resume";
    if (resumeModeTabs) {
      resumeModeTabs.style.display = showResumeMode ? "" : "none";
    }
    resumeModeButtons.forEach(function (btn) {
      var mode = String(btn.getAttribute("data-resume-mode") || "");
      btn.classList.toggle("active", showResumeMode && mode === resumeMode);
    });
  }

  function applyLetterModeState() {
    var showLetterMode = llmReady() && activeSection === "letter";
    if (letterModeTabs) {
      letterModeTabs.style.display = showLetterMode ? "" : "none";
    }
    letterModeButtons.forEach(function (btn) {
      var mode = String(btn.getAttribute("data-letter-mode") || "");
      btn.classList.toggle("active", showLetterMode && mode === letterMode);
    });
  }

  function applyStageState() {
    var ready = llmReady();
    if (currentStepTitle) {
      currentStepTitle.textContent = ready ? stepReadyTitle : stepWaitTitle;
    }
    if (currentStepHint) {
      currentStepHint.textContent = ready ? stepReadyHint : stepWaitHint;
    }
    if (llmReadyBadge) {
      llmReadyBadge.textContent = ready ? badgeReady : badgeWait;
      llmReadyBadge.classList.toggle("ok", ready);
      llmReadyBadge.classList.toggle("warn", !ready);
    }
  }

  function renderCurrent() {
    var ready = llmReady();
    if (!ready && activeSection !== "llm") {
      activeSection = "llm";
    }
    applyTabState();
    var isLlm = activeSection === "llm";
    if (draftEditorPane) draftEditorPane.style.display = (!ready || isLlm) ? "none" : "";
    if (llmPane) llmPane.style.display = isLlm ? "" : "none";
    if (actionPanel) actionPanel.style.display = ready ? "" : "none";
    if (pdfStyleRow) {
      pdfStyleRow.style.display = (activeSection === "resume" || activeSection === "letter") && ready ? "" : "none";
    }
    applyResumeModeState();
    applyLetterModeState();
    if (!isLlm) {
      textarea.value = currentEditorValue(activeSection);
      var showResumeView = ready && activeSection === "resume" && resumeMode === "view";
      var showLetterPdfPreview = ready && activeSection === "letter" && letterMode === "pdf_preview";
      var showPdfPreview = (ready && activeSection === "resume" && resumeMode === "pdf_preview") || showLetterPdfPreview;
      if (resumeViewPane) {
        resumeViewPane.style.display = showResumeView ? "" : "none";
      }
      if (pdfPreviewPane) {
        pdfPreviewPane.style.display = showPdfPreview ? "" : "none";
      }
      textarea.style.display = (showResumeView || showPdfPreview) ? "none" : "";
      exportLink.href = exportBase + "?section=" + encodeURIComponent(activeSection) + "&style=" + encodeURIComponent(pdfStyle);
      var previewSection = activeSection === "letter" ? "letter" : "resume";
      var resumePdfUrl = exportBase + "?section=" + encodeURIComponent(previewSection) + "&style=" + encodeURIComponent(pdfStyle);
      if (pdfPreviewPlaceholderLink) {
        pdfPreviewPlaceholderLink.href = resumePdfUrl;
      }
      if (pdfPreviewFrame) {
        if (showPdfPreview) {
          var frameUrl = pdfPreviewFrameUrl(resumePdfUrl);
          if (pdfPreviewLoadedUrl !== frameUrl) {
            loadPdfPreview(frameUrl);
          }
        } else {
          cancelPdfPreviewLoad();
          pdfPreviewFrame.setAttribute("src", "about:blank");
          setPdfPreviewStatus("", "");
        }
      }
      if (pdfPreviewStyleLabel && pdfStyleSelect) {
        var selected = pdfStyleSelect.options[pdfStyleSelect.selectedIndex];
        pdfPreviewStyleLabel.textContent = selected ? String(selected.text || "") : String(pdfStyle || "");
      }
      var pdfPreviewTitle = document.querySelector(".pdf-preview-title-row strong");
      if (pdfPreviewTitle) {
        pdfPreviewTitle.textContent = activeSection === "letter" ? pdfPreviewTitleLetter : pdfPreviewTitleResume;
      }
      textarea.classList.toggle("letter-editor-mode", activeSection === "letter");
      autosizeDraftTextarea();
      updateSaveVisibility();
      updateUndoVisibility();
    } else if (saveBtn || sectionSaveBtn) {
      if (saveBtn) {
        saveBtn.style.display = "none";
        saveBtn.disabled = true;
      }
      if (sectionSaveBtn) {
        sectionSaveBtn.style.display = "none";
        sectionSaveBtn.disabled = true;
      }
      if (sectionCopyBtn) {
        sectionCopyBtn.style.display = "none";
        sectionCopyBtn.disabled = true;
      }
      if (resumeViewPane) {
        resumeViewPane.style.display = "none";
      }
      if (pdfPreviewPane) {
        pdfPreviewPane.style.display = "none";
      }
      textarea.style.display = "none";
      updateUndoVisibility();
    }
    applyStageState();
    applyServerFragments();
    persistUiState();
  }

  function postForm(url, payload) {
    var bodyPayload = {};
    Object.keys(payload || {}).forEach(function (key) {
      bodyPayload[key] = payload[key];
    });
    if (!bodyPayload.active_section) {
      bodyPayload.active_section = activeSection;
    }
    return fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Requested-With": "XMLHttpRequest",
      },
      body: new URLSearchParams(bodyPayload).toString(),
    }).then(function (resp) {
      if (!resp.ok) {
        return resp.text().then(function (text) {
          throw new Error(String(text || ("HTTP " + resp.status)).trim());
        });
      }
      return resp.json();
    });
  }

  function saveNow() {
    var payload = {
      section: activeSection,
      text: textarea.value || "",
    };
    setState(msgSaving, false);
    return postForm(saveUrl, payload)
      .then(function (res) {
        if (res && res.draft) {
          draft = res.draft;
          clearEditorBuffer(activeSection);
          if (activeSection === "resume") {
            bumpPdfPreviewVersion();
          }
          renderCurrent();
        }
        setState(msgSaved, false);
      })
      .catch(function () {
        setState(msgSaveError, true);
      });
  }

  sectionTabs.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var nextSection = (btn.getAttribute("data-section") || "resume").toLowerCase();
      if (!llmReady() && nextSection !== "llm") {
        return;
      }
      activeSection = nextSection;
      renderCurrent();
    });
  });

  resumeModeButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (activeSection !== "resume") return;
      resumeMode = String(btn.getAttribute("data-resume-mode") || "view");
      renderCurrent();
    });
  });

  letterModeButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (activeSection !== "letter") return;
      letterMode = String(btn.getAttribute("data-letter-mode") || "edit");
      renderCurrent();
    });
  });

  textarea.addEventListener("input", function () {
    if (activeSection === "llm") return;
    if (Object.prototype.hasOwnProperty.call(editorBuffers, activeSection)) {
      editorBuffers[activeSection] = textarea.value || "";
    }
    autosizeDraftTextarea();
    updateSaveVisibility();
  });

  function handleSaveClick() {
    if (activeSection === "llm") return;
    if (typeof window !== "undefined" && window.confirm) {
      if (!window.confirm(msgSaveConfirm)) {
        return;
      }
    }
    saveNow();
  }

  saveBtn.addEventListener("click", handleSaveClick);
  if (sectionSaveBtn) {
    sectionSaveBtn.addEventListener("click", handleSaveClick);
  }

  if (sectionCopyBtn) {
    sectionCopyBtn.addEventListener("click", function () {
      if (activeSection !== "letter") return;
      copyTextValue(textarea.value || "", textarea, msgCopyTextDone, msgCopyTextError);
    });
  }

  if (copyLlmPromptBtn) {
    copyLlmPromptBtn.addEventListener("click", function () {
      copyTextValue(llmPromptText ? llmPromptText.value || "" : "", llmPromptText, msgLlmCopied, msgLlmCopyError);
    });
  }

  if (saveLlmReviewBtn) {
    saveLlmReviewBtn.addEventListener("click", function () {
      setState(msgSaving, false);
      saveLlmReviewBtn.disabled = true;
      postForm(llmReviewUrl, {
        response_text: llmResponseText ? (llmResponseText.value || "") : ""
      })
        .then(function (res) {
          if (res && res.draft) {
            draft = res.draft;
            resetEditorBuffers();
            bumpPdfPreviewVersion();
            if (res.parse_ok) {
              activeSection = "resume";
              resumeMode = "view";
            }
            renderCurrent();
          }
          if (res && res.parse_ok) {
            setState((res.message || msgLlmSaved), false);
            return;
          }
          setState(((res && res.message) || msgLlmNeedsFix), true);
        })
        .catch(function (err) {
          setState(((err && err.message) || msgLlmSaveError), true);
        })
        .finally(function () {
          saveLlmReviewBtn.disabled = false;
        });
    });
  }

  if (actionDecisionUrl && typeof document !== "undefined") {
    document.addEventListener("click", function (event) {
      var btn = event.target && event.target.closest ? event.target.closest("[data-action-key][data-action-status]") : null;
      if (!btn) return;
      btn.disabled = true;
      setState(msgSaving, false);
      postForm(actionDecisionUrl, {
        action_key: String(btn.getAttribute("data-action-key") || ""),
        kind: String(btn.getAttribute("data-action-kind") || ""),
        text: String(btn.getAttribute("data-action-text") || ""),
        status: String(btn.getAttribute("data-action-status") || ""),
        question_id: String(btn.getAttribute("data-action-question-id") || ""),
        subject_key: String(btn.getAttribute("data-action-subject-key") || ""),
        save_to_profile: String(btn.getAttribute("data-action-save-to-profile") || "")
      })
        .then(function (res) {
          if (res && res.draft) {
            draft = res.draft;
            resetEditorBuffers();
            bumpPdfPreviewVersion();
            renderCurrent();
          }
          setState((res && res.auto_regenerated) ? msgActionRebuilt : msgActionSaved, false);
        })
        .catch(function () {
          setState(msgActionError, true);
        })
        .finally(function () {
          btn.disabled = false;
        });
    });
  }

  if (undoBtn) {
    undoBtn.addEventListener("click", function () {
      if (activeSection === "llm" || !undoUrl) return;
      undoBtn.disabled = true;
      setState(msgSaving, false);
      postForm(undoUrl, {
        section: activeSection
      })
        .then(function (res) {
          if (res && res.draft) {
            draft = res.draft;
            clearEditorBuffer(activeSection);
            if (activeSection === "resume" || activeSection === "letter") {
              bumpPdfPreviewVersion();
            }
            renderCurrent();
          }
          setState(msgUndoDone, false);
        })
        .catch(function () {
          setState(msgUndoError, true);
        })
        .finally(function () {
          undoBtn.disabled = false;
        });
    });
  }

  if (reviewBtn) {
    reviewBtn.addEventListener("click", function () {
      reviewBtn.disabled = true;
      postForm(reviewUrl, {
        section: activeSection,
      })
        .then(function (res) {
          if (res && res.draft) {
            draft = res.draft;
            resetEditorBuffers();
            renderCurrent();
          }
          if (returnBtn) returnBtn.disabled = false;
          setState(msgReviewed, false);
          if (res && res.redirect_url) {
            window.location.href = String(res.redirect_url);
          }
        })
        .catch(function () {
          setState(msgReviewError, true);
        })
        .finally(function () {
          reviewBtn.disabled = false;
        });
    });
  }

  if (returnBtn) {
    returnBtn.addEventListener("click", function () {
      returnBtn.disabled = true;
      postForm(returnUrl, {
        section: activeSection,
      })
        .then(function () {
          resetEditorBuffers();
          setState(msgReturned, false);
        })
        .catch(function () {
          setState(msgReturnError, true);
          returnBtn.disabled = false;
        });
    });
  }

  if (pdfStyleSelect) {
    pdfStyle = (pdfStyleSelect.value || "ats").toLowerCase();
    pdfStyleSelect.addEventListener("change", function () {
      pdfStyle = (pdfStyleSelect.value || "ats").toLowerCase();
      cancelPdfPreviewLoad();
      renderCurrent();
    });
  }

  if (window.addEventListener) {
    window.addEventListener("pagehide", cancelPdfPreviewLoad);
  }

  renderCurrent();
})();
