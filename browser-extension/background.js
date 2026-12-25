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

const recentlyHandledIds = new Set();

async function getConfig() {
  return new Promise((resolve) => {
    extApi.storage.local.get(DEFAULT_CONFIG, (items) => {
      resolve({ ...DEFAULT_CONFIG, ...(items || {}) });
    });
  });
}

function bridgeBaseUrl(port) {
  const safePort = Number(port) >= 1024 && Number(port) <= 65535 ? Number(port) : 16888;
  return `http://127.0.0.1:${safePort}`;
}

async function fetchWithTimeout(url, options = {}, timeoutMs = 1500) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const headers = {
      "Content-Type": "application/json",
      "X-FluxDM-Client": "browser-extension",
      ...(options.headers || {})
    };
    return await fetch(url, { ...options, headers, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function pingDesktop(port) {
  try {
    const resp = await fetchWithTimeout(`${bridgeBaseUrl(port)}/api/v1/ping`, { method: "GET" }, 1200);
    if (!resp.ok) {
      return null;
    }
    return await resp.json();
  } catch (_err) {
    return null;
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
    // Ignore URL parse error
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

async function sendToFluxDM(payload, port) {
  const resp = await fetchWithTimeout(
    `${bridgeBaseUrl(port)}/api/v1/downloads`,
    {
      method: "POST",
      body: JSON.stringify(payload)
    },
    3500
  );
  if (!resp.ok) {
    const errBody = await resp.json().catch(() => ({}));
    throw new Error(errBody.error || `HTTP ${resp.status}`);
  }
  return await resp.json();
}

function flashBadge(text, color) {
  if (!extApi.action || !extApi.action.setBadgeText) {
    return;
  }
  extApi.action.setBadgeBackgroundColor({ color });
  extApi.action.setBadgeText({ text });
  setTimeout(() => {
    extApi.action.setBadgeText({ text: "" });
  }, 2600);
}

function showNotification(title, message) {
  if (!extApi.notifications || !extApi.notifications.create) {
    return;
  }
  extApi.notifications.create({
    type: "basic",
    iconUrl: "icons/icon128.png",
    title,
    message
  });
}

function extractExtensionFromUrlOrName(urlStr, filename) {
  const candidate = (filename || "").trim() || (() => {
    try {
      return decodeURIComponent(new URL(urlStr).pathname.split("/").pop() || "");
    } catch (_e) {
      return "";
    }
  })();

  const clean = candidate.split("?")[0].split("#")[0].toLowerCase();
  const dotIdx = clean.lastIndexOf(".");
  if (dotIdx <= 0 || dotIdx === clean.length - 1) {
    return "";
  }
  return clean.slice(dotIdx + 1);
}

function extractBasename(filepath) {
  if (!filepath) {
    return "";
  }
  const normalized = String(filepath).replace(/\\/g, "/");
  return normalized.split("/").pop() || "";
}

function isHostExcluded(urlStr, referrerStr, excludedHosts) {
  const list = (excludedHosts || []).map((h) => String(h).trim().toLowerCase()).filter(Boolean);
  if (list.length === 0) {
    return false;
  }
  for (const raw of [urlStr, referrerStr]) {
    if (!raw) {
      continue;
    }
    try {
      const host = new URL(raw).hostname.toLowerCase();
      if (list.some((ex) => host === ex || host.endsWith(`.${ex}`))) {
        return true;
      }
    } catch (_e) {
      // Ignore unparseable referrer
    }
  }
  return false;
}

function shouldInterceptDownload(item, config) {
  if (!config.autoCatch) {
    return false;
  }
  const targetUrl = (item.finalUrl || item.url || "").trim();
  if (!/^https?:\/\//i.test(targetUrl)) {
    return false;
  }
  if (isHostExcluded(targetUrl, item.referrer || "", config.excludedHosts)) {
    return false;
  }

  const ext = extractExtensionFromUrlOrName(targetUrl, item.filename);
  const mime = String(item.mime || "").toLowerCase();

  // Always intercept .torrent metadata files even when minSizeMb threshold is set
  if (ext === "torrent" || mime.startsWith("application/x-bittorrent")) {
    return true;
  }

  const minBytes = Math.max(0, Number(config.minSizeMb || 0)) * 1024 * 1024;
  if (minBytes > 0 && typeof item.fileSize === "number" && item.fileSize > 0 && item.fileSize < minBytes) {
    return false;
  }

  const allowedSet = new Set((config.extensions || DEFAULT_EXTENSIONS).map((e) => e.toLowerCase().replace(/^\./, "")));
  if (ext && allowedSet.has(ext)) {
    return true;
  }

  if (
    mime.startsWith("application/octet-stream") ||
    mime.startsWith("application/zip") ||
    mime.startsWith("application/x-iso9660") ||
    mime.startsWith("application/x-7z") ||
    mime.startsWith("application/x-rar") ||
    mime.startsWith("application/x-msdownload")
  ) {
    return true;
  }

  return false;
}

function setupContextMenus() {
  if (!extApi.contextMenus) {
    return;
  }
  extApi.contextMenus.removeAll(() => {
    extApi.contextMenus.create({
      id: "fluxdm-download-link",
      title: "Download Link / Magnet with FluxDM",
      contexts: ["link"]
    });
    extApi.contextMenus.create({
      id: "fluxdm-download-media",
      title: "Download Media with FluxDM",
      contexts: ["video", "audio", "image"]
    });
    extApi.contextMenus.create({
      id: "fluxdm-send-page",
      title: "Send Page / Video Stream to FluxDM (with Cookies)...",
      contexts: ["page"]
    });
  });
}

extApi.runtime.onInstalled.addListener(() => {
  setupContextMenus();
});

if (extApi.runtime.onStartup) {
  extApi.runtime.onStartup.addListener(() => {
    setupContextMenus();
  });
}

if (extApi.contextMenus && extApi.contextMenus.onClicked) {
  extApi.contextMenus.onClicked.addListener(async (info, tab) => {
    const config = await getConfig();
    let targetUrl = "";
    let interactive = false;

    if (info.menuItemId === "fluxdm-download-link" && info.linkUrl) {
      targetUrl = info.linkUrl;
      interactive = /^magnet:\?/i.test(targetUrl);
    } else if (info.menuItemId === "fluxdm-download-media" && info.srcUrl) {
      targetUrl = info.srcUrl;
      interactive = false;
    } else if (info.menuItemId === "fluxdm-send-page") {
      targetUrl = info.pageUrl || (tab && tab.url) || "";
      interactive = true;
    }

    if (!/^(https?:\/\/|magnet:\?)/i.test(targetUrl)) {
      showNotification("FluxDM", "Only HTTP/HTTPS or BitTorrent magnet:? links can be sent to FluxDM.");
      return;
    }

    const cookies =
      config.syncMediaCookies && /^https?:\/\//i.test(targetUrl)
        ? await collectCookiesForUrl(targetUrl)
        : [];

    try {
      await sendToFluxDM(
        {
          url: targetUrl,
          referrer: (tab && tab.url) || info.pageUrl || "",
          user_agent: navigator.userAgent,
          interactive,
          cookies
        },
        config.bridgePort
      );
      flashBadge("OK", "#10B981");
    } catch (_err) {
      flashBadge("OFF", "#F43F5E");
      showNotification(
        "FluxDM Desktop Offline",
        "Launch FluxDM on your desktop so the browser extension can hand off downloads."
      );
    }
  });
}

if (extApi.downloads && extApi.downloads.onCreated) {
  extApi.downloads.onCreated.addListener(async (downloadItem) => {
    if (!downloadItem || recentlyHandledIds.has(downloadItem.id)) {
      return;
    }
    if (downloadItem.state && downloadItem.state !== "in_progress") {
      return;
    }

    const config = await getConfig();
    if (!shouldInterceptDownload(downloadItem, config)) {
      return;
    }

    const status = await pingDesktop(config.bridgePort);
    if (!status || status.status !== "ok") {
      return;
    }

    recentlyHandledIds.add(downloadItem.id);
    setTimeout(() => recentlyHandledIds.delete(downloadItem.id), 30000);

    const targetUrl = (downloadItem.finalUrl || downloadItem.url || "").trim();
    const cleanFilename = extractBasename(downloadItem.filename);

    try {
      await sendToFluxDM(
        {
          url: targetUrl,
          filename: cleanFilename || null,
          referrer: downloadItem.referrer || "",
          user_agent: navigator.userAgent,
          file_size: downloadItem.fileSize > 0 ? downloadItem.fileSize : 0,
          interactive: false
        },
        config.bridgePort
      );

      extApi.downloads.cancel(downloadItem.id, () => {
        void extApi.runtime.lastError;
        if (extApi.downloads.erase) {
          extApi.downloads.erase({ id: downloadItem.id }, () => {
            void extApi.runtime.lastError;
          });
        }
      });

      flashBadge("↓", "#4F46E5");
    } catch (_err) {
      recentlyHandledIds.delete(downloadItem.id);
    }
  });
}
