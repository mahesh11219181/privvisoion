const statusElement = document.querySelector("#status");
const toggleButton = document.querySelector("#toggle");
const allowSiteButton = document.querySelector("#allow-site");
const modeSelect = document.querySelector("#mode");
const thresholdSlider = document.querySelector("#threshold");
const thresholdValue = document.querySelector("#threshold-value");
const pauseSiteButton = document.querySelector("#pause-site");
const scoreElement = document.querySelector("#privacy-score");

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab;
}

async function refresh() {
  const tab = await activeTab();
  const state = await chrome.runtime.sendMessage({ type: "PV_GET_STATE" });
  modeSelect.value = state.mode || "mask";
  const config = await chrome.storage.local.get("settings");
  thresholdSlider.value = String(config.settings?.threshold ?? 0.55);
  thresholdValue.value = `${Math.round(Number(thresholdSlider.value) * 100)}%`;
  for (const checkbox of document.querySelectorAll(".categories input")) {
    checkbox.checked = Boolean(config.settings?.categories?.includes(checkbox.value));
  }
  toggleButton.setAttribute("aria-pressed", String(state.enabled));
  toggleButton.textContent = state.enabled ? "Turn protection off" : "Turn protection on";
  const text = !state.paired
    ? "Pair with your local engine in Settings."
    : !state.engineOnline
      ? state.engineError || "Engine offline. Page content stays on this device."
      : state.siteRuleBlocked
        ? `Paused by your site rules on ${state.hostname}.`
      : state.paused
        ? `Paused on ${state.hostname}.`
        : state.enabled && state.mode !== "off"
          ? "Protected locally. Page content is not sent anywhere else."
          : "Protection is off.";
  statusElement.textContent = text;
  statusElement.className = `status ${state.engineOnline && state.enabled && !state.paused ? "good" : "notice"}`;
  allowSiteButton.disabled = !tab?.url || !/^https?:/.test(tab.url);
  allowSiteButton.textContent = state.paused ? `Resume on ${state.hostname}` : "Enable protection on this site";
  pauseSiteButton.disabled = !state.hostname || state.siteRuleBlocked;
  pauseSiteButton.textContent = state.siteRuleBlocked
    ? "Blocked by site rules"
    : state.paused ? `Resume on ${state.hostname}` : "Pause on this site";
  const score = state.lastAnalysis?.stats?.privacy_score;
  scoreElement.textContent = score === undefined ? "Not analyzed" : `${score}% of findings masked`;
}

toggleButton.addEventListener("click", async () => {
  const state = await chrome.runtime.sendMessage({ type: "PV_GET_STATE" });
  if (state.siteRuleBlocked) {
    statusElement.textContent = "This site is blocked by your Options rules.";
    return;
  }
  await chrome.runtime.sendMessage({ type: "PV_SET_ENABLED", enabled: !state.enabled });
  await refresh();
});

allowSiteButton.addEventListener("click", async () => {
  const tab = await activeTab();
  if (!tab?.url) return;
  const state = await chrome.runtime.sendMessage({ type: "PV_GET_STATE" });
  if (state.paused) {
    await chrome.runtime.sendMessage({ type: "PV_TOGGLE_SITE_PAUSE", hostname: new URL(tab.url).hostname });
    await refresh();
    return;
  }
  const url = new URL(tab.url);
  const granted = await chrome.permissions.request({ origins: [`${url.protocol}//${url.hostname}/*`] });
  if (!granted) {
    statusElement.textContent = "Site access was not granted. No page content was read.";
    return;
  }
  const result = await chrome.runtime.sendMessage({ type: "PV_REGISTER_SITE", url: tab.url });
  statusElement.textContent = result?.ok ? `Protection enabled for ${url.hostname}.` : result?.error;
  await chrome.runtime.sendMessage({ type: "PV_ANALYZE_NOW" });
});

async function saveSettings() {
  const stored = await chrome.storage.local.get("settings");
  const categories = [...document.querySelectorAll(".categories input:checked")].map((checkbox) => checkbox.value);
  if (!categories.length) {
    statusElement.textContent = "Choose at least one category to protect.";
    return;
  }
  await chrome.storage.local.set({
    settings: {
      ...stored.settings,
      mode: modeSelect.value,
      threshold: Number(thresholdSlider.value),
      categories,
    },
  });
  const tab = await activeTab();
  if (tab?.id) await chrome.tabs.sendMessage(tab.id, { type: "PV_REQUEST_SNAPSHOT" }).catch(() => {});
}

modeSelect.addEventListener("change", saveSettings);
thresholdSlider.addEventListener("input", () => {
  thresholdValue.value = `${Math.round(Number(thresholdSlider.value) * 100)}%`;
});
thresholdSlider.addEventListener("change", saveSettings);
document.querySelector(".categories").addEventListener("change", saveSettings);

pauseSiteButton.addEventListener("click", async () => {
  const tab = await activeTab();
  if (!tab?.url) return;
  const result = await chrome.runtime.sendMessage({
    type: "PV_TOGGLE_SITE_PAUSE",
    hostname: new URL(tab.url).hostname,
  });
  statusElement.textContent = result?.paused ? "Protection paused on this site." : "Protection resumed on this site.";
  await refresh();
});

document.querySelector("#open-options").addEventListener("click", () => chrome.runtime.openOptionsPage());
document.querySelector("#open-panel").addEventListener("click", async () => {
  const tab = await activeTab();
  if (tab?.id) await chrome.sidePanel.open({ tabId: tab.id });
});

refresh().catch(() => {
  statusElement.textContent = "Could not read extension status. Try reloading this extension.";
});
