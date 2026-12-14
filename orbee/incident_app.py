"""The incident page as an MCP App: a `ui://` view that shows the page Orbee rendered.

The view holds no chart logic: `investigate_incident` renders the same page as
`orbee incident -o html` and hands it to the view in the result's `_meta`, which the host gives
to the view and keeps out of the model's context. The view only displays it, follows the host's
theme, reports its height and opens the evidence links through the host (the sandbox blocks
plain links). Clients without MCP Apps get the plain answer and never the page.
"""

from __future__ import annotations

VIEW_URI = "ui://orbee/incident.html"
PAGE_META_KEY = "orbee/page"
"""Key of the rendered page in the `_meta` of the tool result."""

VIEW_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Orbee incident</title>
<style id="orbee-view">
body { margin:0; font:14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
#orbee-waiting { padding:16px; color:#6b7078; }
#orbee-fallback { margin:0; padding:16px; white-space:pre-wrap; font:12px/1.45 ui-monospace, monospace; }
#orbee-fullscreen { position:fixed; top:8px; right:8px; z-index:1; font:12px sans-serif; padding:3px 10px;
  border-radius:6px; border:1px solid #9aa0a8; background:transparent; color:inherit; cursor:pointer; }
</style>
</head>
<body>
<p id="orbee-waiting">Waiting for the incident…</p>
<script>
(() => {
  "use strict";
  let nextId = 1, lastHeight = 0, ready = false, context = {};
  const pending = new Map();

  function send(message) { window.parent.postMessage({ jsonrpc: "2.0", ...message }, "*"); }
  function notify(method, params) { send({ method, params: params || {} }); }
  function request(method, params) {
    const id = nextId++;
    send({ id, method, params: params || {} });
    return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
  }

  function applyContext(update) {
    context = { ...context, ...(update || {}) };
    if (context.theme === "light" || context.theme === "dark") {
      document.documentElement.dataset.theme = context.theme;
    }
    showFullscreenButton();
  }

  function showFullscreenButton() {
    const modes = context.availableDisplayModes || [];
    let button = document.getElementById("orbee-fullscreen");
    if (!modes.includes("fullscreen") || !document.querySelector("main")) {
      if (button) button.remove();
      return;
    }
    const target = context.displayMode === "fullscreen" ? "inline" : "fullscreen";
    if (!button) {
      button = document.createElement("button");
      button.id = "orbee-fullscreen";
      button.addEventListener("click", () =>
        request("ui/request-display-mode", { mode: button.dataset.mode })
          .then((result) => applyContext({ displayMode: result && result.mode }))
          .catch(() => {}));
      document.body.appendChild(button);
    }
    button.dataset.mode = target;
    button.textContent = target === "fullscreen" ? "Full screen" : "Exit full screen";
  }

  function showPage(html) {
    const page = new DOMParser().parseFromString(html, "text/html");
    document.querySelectorAll("style[data-orbee-page]").forEach((node) => node.remove());
    page.querySelectorAll("style").forEach((style) => {
      const copy = document.createElement("style");
      copy.dataset.orbeePage = "";
      copy.textContent = style.textContent;
      document.head.appendChild(copy);
    });
    document.title = page.title || document.title;
    document.body.replaceChildren(...Array.from(page.body.childNodes, (node) => document.importNode(node, true)));
    showFullscreenButton();
  }

  function showText(result) {
    const text = ((result && result.content) || [])
      .filter((item) => item.type === "text").map((item) => item.text).join("\\n");
    const pre = document.createElement("pre");
    pre.id = "orbee-fallback";
    pre.textContent = text || "No incident page in this answer.";
    document.body.replaceChildren(pre);
  }

  function showResult(result) {
    const page = result && result._meta && result._meta["orbee/page"];
    if (typeof page === "string" && !result.isError) showPage(page); else showText(result);
    reportSize();
  }

  function reportSize() {
    if (!ready) return;  // nothing goes to the host before the handshake ends
    const height = Math.ceil(document.body.getBoundingClientRect().height);  // the content, not the frame
    if (height !== lastHeight) {
      lastHeight = height;
      notify("ui/notifications/size-changed", { width: document.documentElement.clientWidth, height });
    }
  }

  document.addEventListener("click", (event) => {
    const link = event.target.closest && event.target.closest("a[href]");
    if (!link || !/^https?:/.test(link.href)) return;
    event.preventDefault();
    request("ui/open-link", { url: link.href }).catch(() => window.open(link.href, "_blank", "noopener"));
  });

  window.addEventListener("message", (event) => {
    if (event.source !== window.parent) return;
    const message = event.data;
    if (!message || message.jsonrpc !== "2.0") return;
    if (message.id !== undefined && !message.method) {
      const waiter = pending.get(message.id);
      if (waiter) {
        pending.delete(message.id);
        message.error ? waiter.reject(message.error) : waiter.resolve(message.result);
      }
      return;
    }
    switch (message.method) {
      case "ui/notifications/tool-result": showResult(message.params); break;
      case "ui/notifications/host-context-changed": applyContext(message.params); break;
      case "ui/resource-teardown": send({ id: message.id, result: {} }); break;
      default:
        if (message.id !== undefined) send({ id: message.id, error: { code: -32601, message: "Unknown method" } });
    }
  });

  new ResizeObserver(reportSize).observe(document.body);

  const appInfo = { name: "orbee-incident", version: "1" };
  request("ui/initialize", {
    protocolVersion: "2026-01-26",
    appInfo,
    clientInfo: appInfo,
    appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] },
  }).then((result) => applyContext(result && result.hostContext), () => {}).then(() => {
    ready = true;
    notify("ui/notifications/initialized");
    reportSize();
  });
})();
</script>
</body>
</html>
"""
