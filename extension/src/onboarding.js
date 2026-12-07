const status = document.querySelector("#status");
document.querySelector("#pair").addEventListener("click", async () => {
  const token = document.querySelector("#token").value.trim();
  if (!token) {
    status.textContent = "Enter the token shown by the local engine.";
    return;
  }
  status.textContent = "Checking the engine on this computer…";
  try {
    const response = await fetch("http://127.0.0.1:8765/v1/health", {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    if (!response.ok) throw new Error(response.status === 401 ? "Token not accepted. Check it and try again." : "Engine is not ready.");
    const health = await response.json();
    await chrome.storage.local.set({
      engineUrl: "http://127.0.0.1:8765",
      pairingToken: token,
      enabled: true,
    });
    status.textContent = `Paired. Local OCR is ${health.ocr_ok ? "ready" : "unavailable"}. Choose where page protection should run in Settings.`;
  } catch (error) {
    status.textContent = error.message || "Engine offline. Start the engine and try again.";
  }
});
