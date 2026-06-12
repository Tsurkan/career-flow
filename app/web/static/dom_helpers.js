(function (global) {
  function hasNode(node) {
    return !!(node && typeof node === "object");
  }

  function setTrustedHtml(node, html) {
    if (!hasNode(node)) return;
    node.innerHTML = String(html || "");
  }

  function clearNode(node) {
    if (!hasNode(node)) return;
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function copyText(text, focusNode) {
    var value = String(text || "");
    if (!value) return Promise.reject(new Error("EMPTY_TEXT"));
    if (!global.navigator || !global.navigator.clipboard || !global.navigator.clipboard.writeText) {
      return Promise.reject(new Error("CLIPBOARD_UNAVAILABLE"));
    }
    if (focusNode && typeof focusNode.focus === "function") {
      focusNode.focus();
    }
    return global.navigator.clipboard.writeText(value);
  }

  global.JobhuntDom = {
    clearNode: clearNode,
    copyText: copyText,
    setTrustedHtml: setTrustedHtml,
  };
})(window);
