const DEFAULT_SETTINGS = {
  mode: "mask",
  threshold: 0.55,
  categories: ["names", "emails", "phones", "ids", "documents", "account_numbers"],
  redaction_style: "black",
};
const DEFAULT_CONFIG = {
  engineUrl: "http://127.0.0.1:8765",
  pairingToken: "",
  enabled: true,
  settings: DEFAULT_SETTINGS,
  pausedSites: [],
};
const snapshotsByTab = new Map();
const pendingTimers = new Map();
const rawCapturesByTab = new Map();
const visualDetectionsByTab = new Map();

chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: false });
  if (reason === "install") {
    chrome.tabs.create({ url: chrome.runtime.getURL("src/onboarding.html") });
  }
});

chrome.commands.onCommand.addListener(async (command) => {
  if (command !== "toggle-protection") return;
  const config = await getConfig();
  const enabled = !config.enabled;
  await chrome.storage.local.set({ enabled });
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (tab?.id) {
    if (!enabled) visualDetectionsByTab.delete(tab.id);
    await chrome.tabs.sendMessage(
      tab.id,
      { type: enabled ? "PV_REQUEST_SNAPSHOT" : "PV_CLEAR_OVERLAY" },
    ).catch(() => {});
  }
  await updateActiveBadge(config.enabled ? "Paused" : "Protected");
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.type === "PV_SNAPSHOT" && sender.tab?.id !== undefined) {
    const frameId = sender.frameId ?? 0;
    const snapshots = snapshotsByTab.get(sender.tab.id) ?? new Map();
    snapshots.set(frameId, message.snapshot);
    snapshotsByTab.set(sender.tab.id, snapshots);
    scheduleAnalysis(sender.tab.id);
    return false;
  }
  if (message?.type === "PV_GET_STATE") {
    getState(sender.tab?.id).then(sendResponse);
    return true;
  }
  if (message?.type === "PV_GET_COMPARISON") {
    chrome.tabs.query({ active: true, lastFocusedWindow: true }).then(([tab]) => {
      const rawImage = tab?.id === undefined ? "" : rawCapturesByTab.get(tab.id) || "";
      chrome.storage.local.get("lastAnalysis").then(({ lastAnalysis }) => {
        sendResponse({
          rawImage,
          safeImage: lastAnalysis?.sanitized_png_base64
            ? `data:image/png;base64,${lastAnalysis.sanitized_png_base64}`
            : "",
        });
      });
    });
    return true;
  }
  if (message?.type === "PV_CLEAR_LOCAL_DATA") {
    chrome.scripting.unregisterContentScripts({ ids: ["privvision-pages"] }).catch(() => {});
    rawCapturesByTab.clear();
    visualDetectionsByTab.clear();
    snapshotsByTab.clear();
    chrome.storage.local.clear().then(async () => {
      const tabs = await chrome.tabs.query({});
      await Promise.all(tabs.map((tab) =>
        tab.id === undefined
          ? Promise.resolve()
          : chrome.tabs.sendMessage(tab.id, { type: "PV_CLEAR_OVERLAY" }).catch(() => {}),
      ));
      sendResponse({ ok: true });
    });
    return true;
  }
  if (message?.type === "PV_SET_ENABLED") {
    chrome.storage.local.set({ enabled: Boolean(message.enabled) }).then(async () => {
      if (!message.enabled) {
        visualDetectionsByTab.clear();
        const tabs = await chrome.tabs.query({});
        await Promise.all(tabs.map((tab) =>
          tab.id === undefined
            ? Promise.resolve()
            : chrome.tabs.sendMessage(tab.id, { type: "PV_CLEAR_OVERLAY" }).catch(() => {}),
        ));
      } else {
        const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
        if (tab?.id) await chrome.tabs.sendMessage(tab.id, { type: "PV_REQUEST_SNAPSHOT" }).catch(() => {});
      }
      sendResponse({ ok: true });
    });
    return true;
  }
  if (message?.type === "PV_ANALYZE_NOW" && sender.tab?.id !== undefined) {
    snapshotsByTab.delete(sender.tab.id);
    chrome.tabs.sendMessage(sender.tab.id, { type: "PV_REQUEST_SNAPSHOT" }).catch(() => {});
    sendResponse({ ok: true });
    return false;
  }
  if (message?.type === "PV_TOGGLE_SITE_PAUSE" && typeof message.hostname === "string") {
    chrome.storage.local.get("pausedSites").then(async ({ pausedSites = [] }) => {
      const hostname = message.hostname.toLowerCase();
      const paused = pausedSites.includes(hostname);
      const updated = paused
        ? pausedSites.filter((site) => site !== hostname)
        : [...pausedSites, hostname];
      if (!paused) {
        const tabs = await chrome.tabs.query({});
        for (const tab of tabs) {
          if (tab.id !== undefined && safeHostname(tab.url || "") === hostname) {
            visualDetectionsByTab.delete(tab.id);
          }
        }
      }
      await chrome.storage.local.set({ pausedSites: updated });
      const tabs = await chrome.tabs.query({});
      await Promise.all(tabs
        .filter((tab) => tab.id !== undefined && safeHostname(tab.url || "") === hostname)
        .map((tab) => chrome.tabs.sendMessage(
          tab.id,
          { type: paused ? "PV_CLEAR_OVERLAY" : "PV_REQUEST_SNAPSHOT" },
        ).catch(() => {})));
      sendResponse({ paused: !paused });
    });
    return true;
  }
  if (message?.type === "PV_REGISTER_ALL_SITES") {
    registerContentScripts(["http://*/*", "https://*/*"])
      .then(() => sendResponse({ ok: true }))
      .catch(() => sendResponse({ ok: false, error: "Could not enable page access. Check extension permissions." }));
    return true;
  }
  if (message?.type === "PV_REGISTER_SITE" && (message.url || sender.tab?.url)) {
    const origin = new URL(message.url || sender.tab.url).origin;
    registerContentScripts([`${origin}/*`])
      .then(() => sendResponse({ ok: true }))
      .catch(() => sendResponse({ ok: false, error: "Could not enable this site. Check extension permissions." }));
    return true;
  }
  if (message?.type === "PV_OPEN_SIDEPANEL" && sender.tab?.id !== undefined) {
    chrome.sidePanel.open({ tabId: sender.tab.id }).then(() => sendResponse({ ok: true }));
    return true;
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  snapshotsByTab.delete(tabId);
  rawCapturesByTab.delete(tabId);
  visualDetectionsByTab.delete(tabId);
  clearTimeout(pendingTimers.get(tabId));
  pendingTimers.delete(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.status === "loading") {
    snapshotsByTab.delete(tabId);
    rawCapturesByTab.delete(tabId);
    visualDetectionsByTab.delete(tabId);
  }
});

async function getConfig() {
  const stored = await chrome.storage.local.get(Object.keys(DEFAULT_CONFIG));
  return { ...DEFAULT_CONFIG, ...stored, settings: { ...DEFAULT_SETTINGS, ...stored.settings } };
}

async function getState(tabId) {
  const config = await getConfig();
  const tab = tabId === undefined
    ? (await chrome.tabs.query({ active: true, lastFocusedWindow: true }))[0]
    : await chrome.tabs.get(tabId).catch(() => undefined);
  const hostname = tab?.url ? safeHostname(tab.url) : "";
  const policy = await chrome.storage.local.get(["siteRuleMode", "siteRules"]);
  const siteRules = policy.siteRules || [];
  const policyBlocked = policy.siteRuleMode === "allowlist"
    ? !siteRules.includes(hostname)
    : siteRules.includes(hostname);
  const paused = Boolean(hostname && config.pausedSites.includes(hostname));
  const result = await chrome.storage.local.get(["engineOnline", "lastAnalysis", "engineError"]);
  return {
    enabled: config.enabled,
    paused,
    siteRuleBlocked: Boolean(policyBlocked),
    hostname,
    mode: config.settings.mode,
    engineOnline: Boolean(result.engineOnline),
    engineError: result.engineError || "",
    lastAnalysis: result.lastAnalysis || null,
    paired: Boolean(config.pairingToken),
  };
}

function safeHostname(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}

function scheduleAnalysis(tabId) {
  clearTimeout(pendingTimers.get(tabId));
  pendingTimers.set(
    tabId,
    setTimeout(() => {
      pendingTimers.delete(tabId);
      analyzeTab(tabId).catch((error) => {
        const detail = error instanceof Error ? error.message.slice(0, 180) : "unknown error";
        setOffline(`Could not analyze this page: ${detail}`);
      });
    }, 500),
  );
}

function assertLoopbackEngine(url) {
  const parsed = new URL(url);
  if (parsed.protocol !== "http:" || parsed.hostname !== "127.0.0.1" || parsed.username || parsed.password) {
    throw new Error("The engine URL must use http://127.0.0.1.");
  }
  return parsed.origin;
}

async function analyzeTab(tabId) {
  const config = await getConfig();
  const tab = await chrome.tabs.get(tabId).catch(() => undefined);
  if (!tab?.active || !tab.url || !/^https?:/.test(tab.url)) return;
  const hostname = safeHostname(tab.url);
  const siteRules = config.siteRules || [];
  const blockedByRule = config.siteRuleMode === "allowlist"
    ? !siteRules.includes(hostname)
    : siteRules.includes(hostname);
  if (!config.enabled || config.settings.mode === "off" || config.pausedSites.includes(hostname) || blockedByRule) {
    await chrome.tabs.sendMessage(tabId, { type: "PV_CLEAR_OVERLAY" }).catch(() => {});
    return;
  }
  if (!config.pairingToken) {
    await setOffline("Pair PrivVision in Options to connect the local engine.");
    return;
  }
  const snapshots = snapshotsByTab.get(tabId);
  const page = snapshots?.get(0);
  if (!page) return;
  const url = assertLoopbackEngine(config.engineUrl);
  const body = {
    url: tab.url,
    viewport: page.viewport,
    dom: {
      nodes: [],
      opaque: [],
      inputs: [],
    },
    settings: config.settings,
  };
  for (const snapshot of snapshots.values()) {
    body.dom.nodes.push(...snapshot.dom.nodes);
    body.dom.opaque.push(...snapshot.dom.opaque);
    body.dom.inputs.push(...snapshot.dom.inputs);
  }
  if (body.dom.nodes.length > 8000) body.dom.nodes.length = 8000;
  if (body.dom.opaque.length > 1000) body.dom.opaque.length = 1000;
  if (body.dom.inputs.length > 1000) body.dom.inputs.length = 1000;

  const imagePromise = chrome.tabs.captureVisibleTab(tab.windowId, { format: "png" });
  const domResponse = await fetch(`${url}/v1/analyze/dom`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${config.pairingToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  if (!domResponse.ok) {
    const safeErrors = {
      401: "Pairing token is invalid. Pair the extension again in Options.",
      413: "This page is too large to analyze. Try a smaller viewport.",
      429: "PrivVision is busy. Wait a moment and try again.",
    };
    await setOffline(safeErrors[domResponse.status] || "The local engine could not analyze this page.");
    return;
  }
  const domResult = await domResponse.json();
  let overlayDetections = domResult.detections;
  if (config.settings.mode === "mask") {
    const visualDetections = visualDetectionsByTab.get(tabId) || [];
    const carriedVisual = visualDetections
      .map((detection, index) => ({ ...detection, id: `carried-${index}-${detection.id}` }));
    overlayDetections = [...domResult.detections, ...carriedVisual];
    await applyOverlay(tabId, {
      type: "PV_APPLY_OVERLAY",
      detections: overlayDetections,
      dpr: page.viewport.dpr,
      style: config.settings.redaction_style,
    });
  } else {
    await chrome.tabs.sendMessage(tabId, { type: "PV_CLEAR_OVERLAY" }).catch(() => {});
  }
  await chrome.action.setBadgeText({ tabId, text: overlayDetections.length ? String(overlayDetections.length) : "" });

  const image = await imagePromise;
  rawCapturesByTab.set(tabId, image);
  const response = await fetch(`${url}/v1/analyze`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${config.pairingToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ...body, screenshot_png_base64: image.slice(image.indexOf(",") + 1) }),
    cache: "no-store",
  });
  if (!response.ok) {
    await setOffline("The local engine could not finish visual analysis. The DOM findings remain masked.");
    return;
  }
  const result = await response.json();
  visualDetectionsByTab.set(
    tabId,
    result.detections.filter((detection) =>
      detection.sources.some((source) => ["ocr", "face", "document"].includes(source)),
    ),
  );
  await applyOverlay(tabId, {
    type: "PV_APPLY_OVERLAY",
    detections: result.detections,
    dpr: page.viewport.dpr,
    style: config.settings.redaction_style,
  });
  await chrome.storage.local.set({
    engineOnline: true,
    engineError: "",
    lastDomAnalysis: domResult,
    lastAnalysis: {
      detections: result.detections,
      safe_text: result.safe_text,
      sanitized_png_base64: result.sanitized_png_base64,
      stats: result.stats,
      updatedAt: Date.now(),
    },
  });
  await chrome.action.setBadgeText({ tabId, text: result.detections.length ? String(result.detections.length) : "" });
  await chrome.action.setBadgeBackgroundColor({ tabId, color: "#136f63" });
}

async function applyOverlay(tabId, message) {
  try {
    const acknowledgement = await chrome.tabs.sendMessage(tabId, message, { frameId: 0 });
    if (!acknowledgement?.applied) throw new Error("Page did not acknowledge the mask update");
  } catch {
    await setOffline("Analysis finished, but the page could not display its masks. Reload the page and retry.");
  }
}

async function setOffline(message) {
  await chrome.storage.local.set({ engineOnline: false, engineError: message });
  await updateActiveBadge("!");
}

async function updateActiveBadge(text) {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab?.id) return;
  await chrome.action.setBadgeText({ tabId: tab.id, text: text === "Protected" ? "" : text === "Paused" ? "Ⅱ" : text });
  await chrome.action.setBadgeBackgroundColor({ tabId: tab.id, color: text === "!" ? "#b42318" : "#667085" });
}

async function registerContentScripts(matches) {
  const stored = await chrome.storage.local.get("registeredSitePatterns");
  const requested = [...new Set([...(stored.registeredSitePatterns || []), ...matches])];
  const grantedPatterns = [];
  for (const pattern of requested) {
    if (await chrome.permissions.contains({ origins: [pattern] })) grantedPatterns.push(pattern);
  }
  if (!grantedPatterns.length) throw new Error("Page access permission is missing");
  await chrome.scripting.unregisterContentScripts({ ids: ["privvision-pages"] }).catch(() => {});
  await chrome.scripting.registerContentScripts([{
    id: "privvision-pages",
    matches: grantedPatterns,
    js: ["src/lib/coordinates.js", "src/content.js"],
    allFrames: true,
    runAt: "document_idle",
    persistAcrossSessions: true,
  }]);
  await chrome.storage.local.set({ registeredSitePatterns: grantedPatterns });
}
