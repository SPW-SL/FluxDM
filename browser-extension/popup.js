"use strict";

const extApi = typeof browser !== "undefined" ? browser : chrome;

const DEFAULT_EXTENSIONS = [
  "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "zst", "tgz",
  "iso", "img", "exe", "msi", "apk", "dmg", "pkg", "deb", "rpm", "appimage",
  "torrent", "pdf", "epub", "mp4", "mkv", "webm", "avi", "mov",
  "mp3", "m4a", "flac", "wav", "ogg", "opus", "bin"
];

const DEFAULT_CONFIG = {
  autoCatch: true,
  syncMediaCookies: true,
  bridgePort: 16888,
  minSizeMb: 0,
  extensions: DEFAULT_EXTENSIONS,
  excludedHosts: []
};

let currentConfig = { ...DEFAULT_CONFIG };
let activeTabUrl = "";
let activeTabHost = "";

function formatSpeed(bps) {
  const val = Number(bps || 0);
  if (val <= 0) {
    return "0 B/s";
  }
  const units = ["B/s", "KB/s", "MB/s", "GB/s"];
  let num = val;
  let idx = 0;
  while (num >= 1024 && idx < units.length - 1) {
    num /= 1024;
    idx += 1;
  }
  return idx === 0 ? `${Math.round(num)} ${units[idx]}` : `${num.toFixed(1)} ${units[idx]}`;
}

function showFeedback(text, isError = false) {
  const el = document.getElementById("feedbackMsg");
  el.textContent = text;
  el.className = `feedback ${isError ? "err" : "ok"}`;
  el.classList.remove("hidden");
}

function bridgeUrl(path) {
  const port = Number(currentConfig.bridgePort) || 16888;
  return `http://127.0.0.1:${port}${path}`;
}

async function apiFetch(path, options = {}, timeoutMs = 2500) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(bridgeUrl(path), {
      ...options,
      headers: {
        "Content-Type": "application/json",
        "X-FluxDM-Client": "browser-extension",
        ...(options.headers || {})
      },
      signal: controller.signal
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  } finally {
    clearTimeout(timer);
  }
}

async function collectCookiesForUrl(urlStr) {
  if (!extApi.cookies || !extApi.cookies.getAll || !/^https?:\/\//i.test(urlStr)) {
    return [];
  }
  const getCookies = (query) =>
    new Promise((resolve) => {
      try {
        extApi.cookies.getAll(query, (list) => {
          void extApi.runtime.lastError;
          resolve(Array.isArray(list) ? list : []);
        });
      } catch (_e) {
        resolve([]);
      }
    });

  const collected = await getCookies({ url: urlStr });
  try {
    const host = new URL(urlStr).hostname.toLowerCase();
    if (host === "youtu.be" || host.endsWith("youtube.com")) {
      const ytExtra = await getCookies({ domain: "youtube.com" });
      collected.push(...ytExtra);
    }
  } catch (_e) {
    // ignore
  }

  const dedup = new Map();
  for (const c of collected) {
    if (c && c.name && c.domain) {
      dedup.set(`${c.domain}|${c.path || "/"}|${c.name}`, {
        domain: c.domain,
        hostOnly: Boolean(c.hostOnly),
        path: c.path || "/",
        secure: Boolean(c.secure),
        expirationDate: c.expirationDate || 0,
        name: c.name,
        value: c.value || ""
      });
    }
  }
  return Array.from(dedup.values());
}

async function refreshDesktopStatus() {
  const badge = document.getElementById("statusBadge");
  const statusText = document.getElementById("statusText");
  const strip = document.getElementById("telemetryStrip");

  try {
    const info = await apiFetch("/api/v1/ping", { method: "GET" }, 1200);
    badge.className = "status-pill online";
    statusText.textContent = `Connected v${info.version || "2.2"}`;
    document.getElementById("activeCount").textContent = String(info.active_downloads || 0);
    document.getElementById("liveSpeed").textContent = formatSpeed(info.speed_bps || 0);
    strip.classList.remove("hidden");
  } catch (_err) {
    badge.className = "status-pill offline";
    statusText.textContent = "Desktop Offline";
    strip.classList.add("hidden");
  }
}

function syncHostButton() {
  const btn = document.getElementById("btnToggleHost");
  if (!activeTabHost) {
    btn.disabled = true;
    btn.textContent = "Pause Auto-Catch on Site";
    return;
  }
  const excluded = (currentConfig.excludedHosts || []).includes(activeTabHost);
  if (excluded) {
    btn.textContent = `Paused on ${activeTabHost}`;
    btn.classList.add("active-warning");
  } else {
    btn.textContent = `Pause Auto-Catch on ${activeTabHost}`;
    btn.classList.remove("active-warning");
  }
}

async function loadInitialState() {
  currentConfig = await new Promise((resolve) => {
    extApi.storage.local.get(DEFAULT_CONFIG, (items) => {
      resolve({ ...DEFAULT_CONFIG, ...(items || {}) });
    });
  });

  document.getElementById("toggleAutoCatch").checked = Boolean(currentConfig.autoCatch);
  document.getElementById("inputPort").value = String(currentConfig.bridgePort || 16888);
  document.getElementById("inputMinSize").value = String(currentConfig.minSizeMb || 0);
  document.getElementById("inputExtensions").value = (currentConfig.extensions || DEFAULT_EXTENSIONS).join(", ");

  extApi.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const tab = tabs && tabs[0];
    if (tab && tab.url && /^https?:\/\//i.test(tab.url)) {
      activeTabUrl = tab.url;
      try {
        activeTabHost = new URL(tab.url).hostname.toLowerCase();
      } catch (_e) {
        activeTabHost = "";
      }
    }
    syncHostButton();
  });

  await refreshDesktopStatus();
}

document.getElementById("toggleAutoCatch").addEventListener("change", (ev) => {
  currentConfig.autoCatch = ev.target.checked;
  extApi.storage.local.set({ autoCatch: currentConfig.autoCatch });
});

document.getElementById("btnToggleHost").addEventListener("click", () => {
  if (!activeTabHost) {
    return;
  }
  const set = new Set(currentConfig.excludedHosts || []);
  if (set.has(activeTabHost)) {
    set.delete(activeTabHost);
  } else {
    set.add(activeTabHost);
  }
  currentConfig.excludedHosts = Array.from(set);
  extApi.storage.local.set({ excludedHosts: currentConfig.excludedHosts });
  syncHostButton();
});

document.getElementById("btnSyncCookies").addEventListener("click", async () => {
  const target = activeTabUrl || "https://www.youtube.com/";
  const cookies = await collectCookiesForUrl(target);
  if (cookies.length === 0) {
    showFeedback("No cookies found for this site. Open YouTube while signed in first.", true);
    return;
  }
  try {
    const res = await apiFetch(
      "/api/v1/cookies",
      {
        method: "POST",
        body: JSON.stringify({ cookies })
      },
      3500
    );
    showFeedback(`Synced ${res.synced_count || cookies.length} session cookies to FluxDM!`);
  } catch (_err) {
    showFeedback("FluxDM Desktop is offline on port " + currentConfig.bridgePort + ".", true);
  }
});

document.getElementById("btnSendTab").addEventListener("click", async () => {
  if (!activeTabUrl) {
    showFeedback("Active tab does not have an HTTP/HTTPS URL.", true);
    return;
  }
  try {
    const cookies = await collectCookiesForUrl(activeTabUrl);
    await apiFetch(
      "/api/v1/downloads",
      {
        method: "POST",
        body: JSON.stringify({
          url: activeTabUrl,
          referrer: activeTabUrl,
          user_agent: navigator.userAgent,
          interactive: true,
          cookies
        })
      },
      3500
    );
    showFeedback(
      cookies.length > 0
        ? `Opened in FluxDM (synced ${cookies.length} site cookies)!`
        : "Opened in FluxDM Desktop!"
    );
  } catch (_err) {
    showFeedback("FluxDM Desktop is not running on port " + currentConfig.bridgePort + ".", true);
  }
});

document.getElementById("btnCatchUrl").addEventListener("click", async () => {
  const input = document.getElementById("inputManualUrl");
  const url = input.value.trim();
  if (!/^(https?:\/\/|magnet:\?)/i.test(url)) {
    showFeedback("Enter a valid http://, https://, or magnet:? link.", true);
    return;
  }
  try {
    const cookies = /^https?:\/\//i.test(url) ? await collectCookiesForUrl(url) : [];
    await apiFetch(
      "/api/v1/downloads",
      {
        method: "POST",
        body: JSON.stringify({
          url,
          referrer: activeTabUrl || "",
          user_agent: navigator.userAgent,
          interactive: true,
          cookies
        })
      },
      3500
    );
    input.value = "";
    showFeedback("Sent to FluxDM Desktop!");
  } catch (_err) {
    showFeedback("Could not connect to FluxDM Desktop.", true);
  }
});

document.getElementById("btnScanLinks").addEventListener("click", () => {
  extApi.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const tab = tabs && tabs[0];
    if (!tab || !tab.id || !/^https?:\/\//i.test(tab.url || "")) {
      showFeedback("Cannot scan internal browser page.", true);
      return;
    }

    const allowedExts = (currentConfig.extensions || DEFAULT_EXTENSIONS).map((e) => e.toLowerCase());
    extApi.scripting.executeScript(
      {
        target: { tabId: tab.id },
        func: (exts) => {
          const found = new Set();
          const nodes = document.querySelectorAll("a[href], video[src], video source[src], audio[src]");
          for (const el of nodes) {
            const raw = (el.href || el.src || "").trim();
            if (/^magnet:\?xt=urn:/i.test(raw)) {
              found.add(raw);
              continue;
            }
            if (!/^https?:\/\//i.test(raw)) {
              continue;
            }
            try {
              const u = new URL(raw);
              const cleanPath = u.pathname.toLowerCase();
              if (exts.some((ext) => cleanPath.endsWith(`.${ext}`))) {
                found.add(u.href);
              }
            } catch (_e) {
              // skip invalid URL
            }
          }
          return Array.from(found).slice(0, 100);
        },
        args: [allowedExts]
      },
      (results) => {
        if (extApi.runtime.lastError || !results || !results[0]) {
          showFeedback("Unable to scan links on this tab.", true);
          return;
        }
        renderScannedLinks(results[0].result || []);
      }
    );
  });
});

function renderScannedLinks(urls) {
  const card = document.getElementById("scanResultsCard");
  const list = document.getElementById("scannedLinksList");
  const countLbl = document.getElementById("scanCountLabel");
  list.replaceChildren();

  if (urls.length === 0) {
    card.classList.add("hidden");
    showFeedback("No matching downloadable files or magnet links found on page.", true);
    return;
  }

  countLbl.textContent = `Found ${urls.length} downloadable link${urls.length === 1 ? "" : "s"}`;
  for (const url of urls) {
    const row = document.createElement("label");
    row.className = "link-row";

    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = true;
    cb.dataset.url = url;

    const span = document.createElement("span");
    let shortName = url;
    if (/^magnet:\?/i.test(url)) {
      const dnMatch = url.match(/[?&]dn=([^&]+)/i);
      shortName = dnMatch ? `[Magnet] ${decodeURIComponent(dnMatch[1])}` : `[Magnet] ${url.slice(0, 42)}...`;
    } else {
      try {
        shortName = decodeURIComponent(new URL(url).pathname.split("/").pop() || url);
      } catch (_e) {
        shortName = url;
      }
    }
    span.textContent = shortName || url;
    span.title = url;

    row.appendChild(cb);
    row.appendChild(span);
    list.appendChild(row);
  }
  card.classList.remove("hidden");
}

document.getElementById("btnSelectAllLinks").addEventListener("click", () => {
  document.querySelectorAll("#scannedLinksList input[type='checkbox']").forEach((cb) => {
    cb.checked = true;
  });
});

document.getElementById("btnSelectNoLinks").addEventListener("click", () => {
  document.querySelectorAll("#scannedLinksList input[type='checkbox']").forEach((cb) => {
    cb.checked = false;
  });
});

document.getElementById("btnQueueBatch").addEventListener("click", async () => {
  const selected = [];
  document.querySelectorAll("#scannedLinksList input[type='checkbox']:checked").forEach((cb) => {
    if (cb.dataset.url) {
      selected.push(cb.dataset.url);
    }
  });
  if (selected.length === 0) {
    showFeedback("Select at least one link to queue.", true);
    return;
  }
  try {
    const res = await apiFetch(
      "/api/v1/batch",
      {
        method: "POST",
        body: JSON.stringify({ urls: selected, referrer: activeTabUrl || "" })
      },
      5000
    );
    document.getElementById("scanResultsCard").classList.add("hidden");
    showFeedback(`Queued ${res.queued_count || selected.length} downloads in FluxDM!`);
  } catch (_err) {
    showFeedback("FluxDM Desktop is offline.", true);
  }
});

document.getElementById("btnSaveSettings").addEventListener("click", async () => {
  const port = Math.min(65535, Math.max(1024, Number(document.getElementById("inputPort").value) || 16888));
  const minSizeMb = Math.max(0, Number(document.getElementById("inputMinSize").value) || 0);
  const extensions = document
    .getElementById("inputExtensions")
    .value.split(",")
    .map((s) => s.trim().toLowerCase().replace(/^\./, ""))
    .filter(Boolean);

  currentConfig.bridgePort = port;
  currentConfig.minSizeMb = minSizeMb;
  currentConfig.extensions = extensions.length > 0 ? extensions : DEFAULT_EXTENSIONS;

  extApi.storage.local.set({
    bridgePort: currentConfig.bridgePort,
    minSizeMb: currentConfig.minSizeMb,
    extensions: currentConfig.extensions
  });

  await refreshDesktopStatus();
  showFeedback("Extension rules saved.");
});

document.addEventListener("DOMContentLoaded", () => {
  void loadInitialState();
});
