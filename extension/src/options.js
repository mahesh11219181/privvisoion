const engineInput = document.querySelector("#engine-url");
const tokenInput = document.querySelector("#token");
const pairStatus = document.querySelector("#pair-status");
const permissionStatus = document.querySelector("#permission-status");
const thresholdSlider = document.querySelector("#threshold");
const thresholdValue = document.querySelector("#threshold-value");

function isLoopbackUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "http:" && url.hostname === "127.0.0.1" && !url.username && !url.password;
  } catch {
    return false;
  }
}

function validAgentUrl(value) {
  if (!value) return true;
  try {
    const url = new URL(value);
    return url.protocol === "http:" && url.hostname === "127.0.0.1" && !url.username && !url.password;
  } catch {
    return false;
  }
}

async function load() {
  const config = await chrome.storage.local.get([
    "engineUrl", "pairingToken", "settings", "siteRuleMode", "siteRules", "agentUrl",
  ]);
  engineInput.value = config.engineUrl || "http://127.0.0.1:8765";
  tokenInput.value = config.pairingToken || "";
  const settings = config.settings || {};
  thresholdSlider.value = String(settings.threshold ?? 0.55);
  thresholdValue.value = `${Math.round(Number(thresholdSlider.value) * 100)}%`;
  document.querySelector("#redaction-style").value = settings.redaction_style || "black";
  for (const checkbox of document.querySelectorAll(".categories input")) {
    checkbox.checked = Boolean(settings.categories?.includes(checkbox.value));
  }
  document.querySelector("#site-rule-mode").value = config.siteRuleMode || "denylist";
  document.querySelector("#site-rules").value = (config.siteRules || []).join("\n");
  document.querySelector("#agent-url").value = config.agentUrl || "";
}

async function save() {
  if (!isLoopbackUrl(engineInput.value)) {
    pairStatus.textContent = "For privacy, the engine must be http://127.0.0.1.";
    return false;
  }
  await chrome.storage.local.set({ engineUrl: new URL(engineInput.value).origin, pairingToken: tokenInput.value.trim() });
  return true;
}

async function saveAllSettings() {
  if (!await save()) return;
  const categories = [...document.querySelectorAll(".categories input:checked")].map((checkbox) => checkbox.value);
  if (!categories.length) {
    pairStatus.textContent = "Choose at least one category to protect.";
    return;
  }
  const agentUrl = document.querySelector("#agent-url").value.trim();
  if (!validAgentUrl(agentUrl)) {
    pairStatus.textContent = "Agent endpoints must use http://127.0.0.1.";
    return;
  }
  const siteRules = document.querySelector("#site-rules").value
    .split(/[\n,]+/)
    .map((host) => host.trim().toLowerCase())
    .filter(Boolean);
  if (siteRules.some((host) => !/^(?:[a-z0-9-]+\.)*[a-z0-9-]+$/.test(host))) {
    pairStatus.textContent = "Site rules must be hostnames only, without a scheme or path.";
    return;
  }
  const current = await chrome.storage.local.get("settings");
  await chrome.storage.local.set({
    settings: {
      mode: current.settings?.mode || "mask",
      threshold: Number(thresholdSlider.value),
      categories,
      redaction_style: document.querySelector("#redaction-style").value,
    },
    siteRuleMode: document.querySelector("#site-rule-mode").value,
    siteRules: [...new Set(siteRules)],
    agentUrl,
  });
  pairStatus.textContent = "Settings saved on this device.";
}

document.querySelector("#save").addEventListener("click", async () => {
  await saveAllSettings();
});

document.querySelector("#pair").addEventListener("click", async () => {
  if (!isLoopbackUrl(engineInput.value) || !tokenInput.value.trim()) {
    pairStatus.textContent = "Enter the local engine address and pairing token.";
    return;
  }
  pairStatus.textContent = "Checking the local engine…";
  try {
    const origin = new URL(engineInput.value).origin;
    const response = await fetch(`${origin}/v1/health`, {
      headers: { Authorization: `Bearer ${tokenInput.value.trim()}` },
      cache: "no-store",
    });
    if (!response.ok) throw new Error(response.status === 401 ? "Token rejected. Check the pairing token." : "Engine check failed.");
    const health = await response.json();
    await save();
    const faceStatus = health.face_status?.status === "ready"
      ? `${health.face_status.backend} ready`
      : `unavailable (${health.face_status?.reason || "status unknown"})`;
    pairStatus.textContent = `Paired. Engine ready; OCR ${health.ocr_ok ? "available" : "unavailable"}, face detection ${faceStatus}.`;
  } catch (error) {
    pairStatus.textContent = error.message || "Engine offline. Start privvision-engine and try again.";
  }
});

document.querySelector("#all-sites").addEventListener("click", async () => {
  const granted = await chrome.permissions.request({ origins: ["http://*/*", "https://*/*"] });
  if (!granted) {
    permissionStatus.textContent = "Permission not granted. You can enable individual sites from the extension popup.";
    return;
  }
  const result = await chrome.runtime.sendMessage({ type: "PV_REGISTER_ALL_SITES" });
  permissionStatus.textContent = result?.ok
    ? "Protection is enabled on websites you visit. You can revoke this in browser extension settings."
    : result?.error || "Could not register site protection.";
});

thresholdSlider.addEventListener("input", () => {
  thresholdValue.value = `${Math.round(Number(thresholdSlider.value) * 100)}%`;
});

document.querySelector("#export").addEventListener("click", async () => {
  const { settings, siteRuleMode, siteRules, agentUrl, engineUrl } =
    await chrome.storage.local.get(["settings", "siteRuleMode", "siteRules", "agentUrl", "engineUrl"]);
  const data = { settings, siteRuleMode, siteRules, agentUrl, engineUrl };
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  link.download = "privvision-settings.json";
  link.click();
  URL.revokeObjectURL(link.href);
});

document.querySelector("#import").addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const imported = JSON.parse(await file.text());
    if (imported.engineUrl && !isLoopbackUrl(imported.engineUrl)) throw new Error("Engine URL must be loopback.");
    if (imported.agentUrl && !validAgentUrl(imported.agentUrl)) throw new Error("Agent URL must be loopback.");
    if (imported.settings?.categories?.some((category) =>
      !["names", "emails", "phones", "ids", "faces", "documents", "account_numbers"].includes(category))) {
      throw new Error("Settings contain an unsupported category.");
    }
    if (imported.settings && (
      !Array.isArray(imported.settings.categories)
      || imported.settings.categories.length === 0
      || !Number.isFinite(imported.settings.threshold)
      || imported.settings.threshold < 0
      || imported.settings.threshold > 1
      || !["black", "blur", "pixelate"].includes(imported.settings.redaction_style)
    )) {
      throw new Error("Detection settings are incomplete or invalid.");
    }
    await chrome.storage.local.set({
      ...(imported.engineUrl ? { engineUrl: new URL(imported.engineUrl).origin } : {}),
      ...(imported.settings ? { settings: imported.settings } : {}),
      ...(Array.isArray(imported.siteRules) ? { siteRules: imported.siteRules } : {}),
      ...(imported.siteRuleMode ? { siteRuleMode: imported.siteRuleMode } : {}),
      ...(imported.agentUrl ? { agentUrl: imported.agentUrl } : {}),
    });
    await load();
    pairStatus.textContent = "Settings imported. Pairing token was not changed.";
  } catch (error) {
    pairStatus.textContent = error.message || "Could not import settings.";
  }
  event.target.value = "";
});

document.querySelector("#clear-data").addEventListener("click", async () => {
  if (!confirm("Clear pairing, settings, and cached safe observations from this extension?")) return;
  await chrome.runtime.sendMessage({ type: "PV_CLEAR_LOCAL_DATA" });
  await load();
  pairStatus.textContent = "Local extension data cleared.";
});

load().catch(() => {
  pairStatus.textContent = "Could not load local settings.";
});
