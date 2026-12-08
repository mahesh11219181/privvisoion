const status = document.querySelector("#side-status");
const safeText = document.querySelector("#safe-text");
const safeImage = document.querySelector("#safe-image");
const detectionList = document.querySelector("#detections");
const rawImage = document.querySelector("#raw-image");
const slider = document.querySelector("#compare-slider");

async function refresh() {
  const { lastAnalysis } = await chrome.storage.local.get("lastAnalysis");
  if (!lastAnalysis) {
    status.textContent = "No safe observation yet. Open a supported page and start analysis.";
    return;
  }
  const comparison = await chrome.runtime.sendMessage({ type: "PV_GET_COMPARISON" });
  safeText.textContent = lastAnalysis.safe_text.join("\n");
  safeImage.src = `data:image/png;base64,${lastAnalysis.sanitized_png_base64}`;
  rawImage.src = comparison.rawImage || safeImage.src;
  document.querySelector("#download").href = safeImage.src;
  detectionList.replaceChildren();
  const groups = [
    ["DOM", "dom"],
    ["OCR", "ocr"],
    ["Face", "face"],
    ["Document", "document"],
  ];
  for (const [label, source] of groups) {
    const matches = lastAnalysis.detections.filter((detection) => detection.sources.includes(source));
    if (!matches.length) continue;
    const heading = document.createElement("h3");
    heading.textContent = label;
    detectionList.append(heading);
    const list = document.createElement("ul");
    for (const detection of matches) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "detection-row";
      button.textContent = `${detection.kind.toUpperCase()} · ${Math.round(detection.conf * 100)}% — ${explanation(detection.kind)}`;
      button.addEventListener("click", async () => {
        const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
        if (tab?.id) await chrome.tabs.sendMessage(tab.id, { type: "PV_HIGHLIGHT", id: detection.id }).catch(() => {});
      });
      item.append(button);
      list.append(item);
    }
    detectionList.append(list);
  }
  const latency = document.querySelector("#latency");
  latency.replaceChildren();
  for (const [stage, milliseconds] of Object.entries(lastAnalysis.stats.latency_ms || {})) {
    const item = document.createElement("li");
    item.textContent = `${stage.replace("_ms", "")}: ${Number(milliseconds).toFixed(1)} ms`;
    latency.append(item);
  }
  status.textContent = `${lastAnalysis.stats.n_detections} protected item(s). Score means detected findings were masked; it is not a leak-free guarantee.`;
}

function explanation(kind) {
  const reasons = {
    email: "email-like text",
    phone: "phone-number pattern",
    id: "identity-number pattern",
    account_number: "long account-number pattern",
    name: "name following a name label",
    credential: "password field",
    document: "document-like content",
    PRIVATE_DOCUMENT: "document identified by text or multiple sensitive findings",
  };
  return `Masked because the local engine found ${reasons[kind] || "sensitive-looking content"}.`;
}

function updateComparison() {
  const position = Number(slider.value);
  safeImage.style.clipPath = `inset(0 0 0 ${100 - position}%)`;
}

slider.addEventListener("input", updateComparison);
document.querySelector("#copy").addEventListener("click", async () => {
  await navigator.clipboard.writeText(safeText.textContent);
  status.textContent = "Safe text copied.";
});
document.querySelector("#send-agent").addEventListener("click", async () => {
  const { lastAnalysis, agentUrl } = await chrome.storage.local.get(["lastAnalysis", "agentUrl"]);
  if (!lastAnalysis || !agentUrl) {
    status.textContent = "Set a local agent URL in Options and run an analysis first.";
    return;
  }
  let endpoint;
  try {
    endpoint = new URL(agentUrl);
  } catch {
    status.textContent = "Invalid agent endpoint. Configure a loopback URL in Options.";
    return;
  }
  if (endpoint.protocol !== "http:" || endpoint.hostname !== "127.0.0.1" || endpoint.username || endpoint.password) {
    status.textContent = "For privacy, the agent endpoint must use http://127.0.0.1.";
    return;
  }
  status.textContent = "Sending only the sanitized observation to your local agent…";
  try {
    const response = await fetch(endpoint.href, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        safe_text: lastAnalysis.safe_text,
        sanitized_png_base64: lastAnalysis.sanitized_png_base64,
      }),
    });
    status.textContent = response.ok ? "Safe observation sent to the local agent." : `Local agent returned HTTP ${response.status}.`;
  } catch {
    status.textContent = "Could not reach the local agent endpoint.";
  }
});
chrome.storage.onChanged.addListener((changes) => {
  if (changes.lastAnalysis) refresh();
});
refresh().catch(() => {
  status.textContent = "Could not load the safe observation.";
});
