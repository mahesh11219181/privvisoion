const MAX_NODES = 8000;
const SKIPPED_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE"]);
let overlayHost;
let overlayRoot;
let debounce;
let isRevealing = false;
const observedRoots = new WeakSet();

function visible(element) {
  const style = getComputedStyle(element);
  return style.display !== "none" && style.visibility !== "hidden" && Number(style.opacity) !== 0;
}

function getFrameOffset() {
  let x = 0;
  let y = 0;
  let current = window;
  while (current !== current.top) {
    try {
      const frame = current.frameElement;
      if (!frame) return null;
      const rect = frame.getBoundingClientRect();
      x += rect.left;
      y += rect.top;
      current = current.parent;
    } catch {
      return null;
    }
  }
  return { x, y };
}

function rootsIncludingOpenShadows() {
  const roots = [document];
  for (let index = 0; index < roots.length; index += 1) {
    const root = roots[index];
    for (const element of root.querySelectorAll("*")) {
      if (element.shadowRoot) roots.push(element.shadowRoot);
    }
  }
  return roots;
}

function codePointOffset(text, utf16Offset) {
  let codePoints = 0;
  for (let index = 0; index < utf16Offset; index += 1) {
    const code = text.charCodeAt(index);
    if (code < 0xdc00 || code > 0xdfff) codePoints += 1;
  }
  return codePoints;
}

function extractDom(frameOffset) {
  const nodes = [];
  const opaque = [];
  const inputs = [];
  const seen = new Set();
  for (const root of rootsIncludingOpenShadows()) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode() && nodes.length < MAX_NODES) {
      const textNode = walker.currentNode;
      const parent = textNode.parentElement;
      if (!parent || SKIPPED_TAGS.has(parent.tagName) || !visible(parent)) continue;
      const text = (textNode.nodeValue || "").slice(0, 10000);
      if (!text.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(textNode);
      const rects = [...range.getClientRects()];
      range.detach();
      if (!rects.length) continue;
      let left = Infinity;
      let top = Infinity;
      let right = -Infinity;
      let bottom = -Infinity;
      for (const rect of rects) {
        left = Math.min(left, rect.left);
        top = Math.min(top, rect.top);
        right = Math.max(right, rect.right);
        bottom = Math.max(bottom, rect.bottom);
      }
      const words = [...text.matchAll(/\S+/g)];
      if (!words.length) continue;
      const lineBox = {
        x: left + frameOffset.x,
        y: top + frameOffset.y,
        w: Math.max(1, right - left),
        h: Math.max(1, bottom - top),
      };
      const spans = [];
      for (const word of words.slice(0, 1000)) {
        const index = word.index;
        const end = index + word[0].length;
        const wordRange = document.createRange();
        wordRange.setStart(textNode, index);
        wordRange.setEnd(textNode, end);
        const wordRect = wordRange.getBoundingClientRect();
        wordRange.detach();
        spans.push({
          start: codePointOffset(text, index),
          end: codePointOffset(text, end),
          box: {
            x: wordRect.left + frameOffset.x,
            y: wordRect.top + frameOffset.y,
            w: Math.max(1, wordRect.width),
            h: Math.max(1, wordRect.height),
          },
        });
      }
      nodes.push({ text, box: lineBox, spans });
    }
    for (const element of root.querySelectorAll("canvas,img,embed,object,iframe,video")) {
      if (!visible(element) || seen.has(element)) continue;
      seen.add(element);
      const rect = element.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) continue;
      const kind = element.tagName.toLowerCase();
      opaque.push({
        kind,
        box: {
          x: rect.left + frameOffset.x,
          y: rect.top + frameOffset.y,
          w: rect.width,
          h: rect.height,
        },
      });
    }
    for (const element of root.querySelectorAll("input,textarea")) {
      if (!visible(element)) continue;
      const rect = element.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) continue;
      inputs.push({
        value: element.value.slice(0, 10000),
        input_type: element.type || "text",
        box: {
          x: rect.left + frameOffset.x,
          y: rect.top + frameOffset.y,
          w: rect.width,
          h: rect.height,
        },
      });
    }
  }
  return { nodes: nodes.slice(0, MAX_NODES), opaque: opaque.slice(0, 1000), inputs: inputs.slice(0, 1000) };
}

function sendSnapshot() {
  if (isRevealing || !chrome?.runtime?.id) return;
  observePageRoots();
  const frameOffset = getFrameOffset();
  if (!frameOffset) return;
  const snapshot = {
    isTopFrame: window === window.top,
    viewport: {
      w: window.innerWidth,
      h: window.innerHeight,
      dpr: window.devicePixelRatio || 1,
      scrollX: window.scrollX,
      scrollY: window.scrollY,
    },
    dom: extractDom(frameOffset),
  };
  chrome.runtime.sendMessage({ type: "PV_SNAPSHOT", snapshot }).catch(() => {});
}

function scheduleSnapshot() {
  if (isRevealing) return;
  clearTimeout(debounce);
  debounce = setTimeout(sendSnapshot, 500);
}

function ensureOverlay() {
  if (overlayHost?.isConnected) return overlayRoot.querySelector(".layer");
  overlayHost = document.createElement("div");
  overlayHost.setAttribute("aria-hidden", "true");
  overlayHost.style.cssText = "all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none;";
  overlayRoot = overlayHost.attachShadow({ mode: "closed" });
  const style = document.createElement("style");
  style.textContent = `
    :host { all: initial; }
    .layer { position: fixed; inset: 0; pointer-events: none; }
    .box { position: absolute; box-sizing: border-box; background: #101828; border: 1px solid #fff; }
    .label { position: absolute; left: 0; bottom: 100%; color: #fff; background: #101828; font: 600 10px/16px sans-serif; padding: 0 4px; white-space: nowrap; }
  `;
  const layer = document.createElement("div");
  layer.className = "layer";
  overlayRoot.append(style, layer);
  document.documentElement.append(overlayHost);
  return layer;
}

function applyOverlay(detections, dpr, style) {
  const layer = ensureOverlay();
  layer.replaceChildren();
  for (const detection of detections || []) {
    const box = globalThis.PrivVisionCoordinates.screenshotBoxToViewport(detection.box, dpr);
    const element = document.createElement("div");
    element.className = "box";
    element.dataset.detectionId = detection.id;
    element.style.left = `${box.x}px`;
    element.style.top = `${box.y}px`;
    element.style.width = `${box.w}px`;
    element.style.height = `${box.h}px`;
    if (style === "blur") {
      element.style.background = "rgba(16, 24, 40, .45)";
      element.style.backdropFilter = "blur(12px)";
    }
    const label = document.createElement("span");
    label.className = "label";
    label.textContent = detection.kind.toUpperCase();
    element.append(label);
    layer.append(element);
  }
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "PV_APPLY_OVERLAY") {
    applyOverlay(message.detections, message.dpr, message.style);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      sendResponse({ applied: true, count: message.detections?.length || 0 });
    }));
    return true;
  }
  if (message?.type === "PV_CLEAR_OVERLAY") {
    overlayHost?.remove();
    sendResponse({ applied: true });
  }
  if (message?.type === "PV_HIGHLIGHT") {
    const target = overlayRoot?.querySelector(`[data-detection-id="${CSS.escape(message.id)}"]`);
    if (target) {
      target.style.outline = "4px solid #fdb022";
      target.style.zIndex = "1";
    }
  }
  if (message?.type === "PV_REVEAL") {
    isRevealing = Boolean(message.revealing);
    if (overlayHost) overlayHost.style.display = isRevealing ? "none" : "block";
    if (!isRevealing) scheduleSnapshot();
  }
  if (message?.type === "PV_REQUEST_SNAPSHOT") sendSnapshot();
});

document.addEventListener("keydown", (event) => {
  if (event.altKey && event.shiftKey && event.key.toLowerCase() === "r") {
    isRevealing = true;
    if (overlayHost) overlayHost.style.display = "none";
  }
});
document.addEventListener("keyup", (event) => {
  if (event.key.toLowerCase() === "r" || !event.altKey || !event.shiftKey) {
    isRevealing = false;
    if (overlayHost) overlayHost.style.display = "block";
    scheduleSnapshot();
  }
});

const mutationObserver = new MutationObserver((records) => {
  const pageChanged = records.some((record) => {
    if (overlayHost && (record.target === overlayHost || overlayHost.contains(record.target))) return false;
    const changedNodes = [...record.addedNodes, ...record.removedNodes];
    return !(
      changedNodes.length
      && overlayHost
      && changedNodes.every((node) => node === overlayHost || overlayHost.contains(node))
    );
  });
  if (pageChanged) scheduleSnapshot();
});
function observePageRoots() {
  for (const root of rootsIncludingOpenShadows()) {
    if (observedRoots.has(root)) continue;
    mutationObserver.observe(root === document ? document.documentElement : root, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
    });
    observedRoots.add(root);
  }
}
observePageRoots();
window.addEventListener("scroll", scheduleSnapshot, { passive: true });
window.addEventListener("resize", scheduleSnapshot, { passive: true });
sendSnapshot();
