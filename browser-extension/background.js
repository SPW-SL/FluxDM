"use strict";

const extApi = typeof browser !== "undefined" ? browser : chrome;

const DEFAULT_EXTENSIONS = [
  "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "zst", "tgz",
  "iso", "img", "exe", "msi", "apk", "dmg", "pkg", "deb", "rpm", "appimage",
  "torrent", "pdf", "epub", "mp4", "mkv", "webm", "avi", "mov",
  "mp3", "m4a", "flac", "wav", "ogg", "opus", "bin"
];

const INTERCEPT_MIME_PREFIXES = [
  "application/octet-stream",
  "binary/octet-stream",
  "application/x-bittorrent",
  "application/bittorrent",
  "application/zip",
  "application/x-zip",
  "application/gzip",
  "application/x-gzip",
  "application/x-tar",
  "application/x-7z",
  "application/x-rar",
  "application/vnd.rar",
  "application/x-xz",
  "application/x-bzip",
  "application/x-iso9660",
  "application/x-cd-image",
  "application/x-msdownload",
  "application/x-msdos-program",
  "application/x-msi",
  "application/vnd.microsoft.portable-executable",
  "application/x-executable",
  "application/x-apple-diskimage",
  "application/vnd.debian.binary-package",
  "application/x-rpm",
  "application/vnd.android.package-archive",
  "application/pdf",
  "application/epub+zip",
  "video/",
  "audio/"
];

const IGNORED_MIME_PREFIXES = [
  "text/html",
  "text/plain",
  "text/css",
  "text/javascript",
  "application/javascript",
  "application/json",
  "application/xml",
  "image/"
];

const DEFAULT_CONFIG = {
  autoCatch: true,
  syncMediaCookies: true,
  bridgePort: 16888,
  minSizeMb: 0,
  extensions: DEFAULT_EXTENSIONS,
  excludedHosts: []
};

// In-memory cached config for 0ms synchronous access inside download listeners
let cachedConfig = { ...DEFAULT_CONFIG };
let configLoaded = false;

const handledDownloadIds = new Set();
const pendingFilenameIds = new Set();

function refreshCachedConfig() {
  return new Promise((resolve) => {
    try {
      extApi.storage.local.get(DEFAULT_CONFIG, (items) => {
        cachedConfig = { ...DEFAULT_CONFIG, ...(items || {}) };
        configLoaded = true;
        resolve(cachedConfig);
      });
    } catch (_e) {
      configLoaded = true;
      resolve(cachedConfig);
    }
  });
}

void refreshCachedConfig();

if (extApi.storage && extApi.storage.onChanged) {
  extApi.storage.onChanged.addListener(() => {
    void refreshCachedConfig();
  });
}

async function getConfig() {
  if (configLoaded) {
    return cachedConfig;
  }
  return await refreshCachedConfig();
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

async function sendToFluxDM(payload, port, timeoutMs = 2000) {
  const resp = await fetchWithTimeout(
    `${bridgeBaseUrl(port)}/api/v1/downloads`,
    {
      method: "POST",
      body: JSON.stringify(payload)
    },
    timeoutMs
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

function extractBasename(filepath) {
  if (!filepath) {
    return "";
  }
  const normalized = String(filepath).replace(/\\/g, "/");
  return normalized.split("/").pop() || "";
}

function extractExtension(candidateStr) {
  if (!candidateStr) {
    return "";
  }
  const clean = candidateStr.split("?")[0].split("#")[0].trim().toLowerCase();
  const base = extractBasename(clean);
  const dotIdx = base.lastIndexOf(".");
  if (dotIdx <= 0 || dotIdx === base.length - 1) {
    return "";
  }
  return base.slice(dotIdx + 1);
}

function extractExtensionFromItem(urlStr, filename) {
  const fromFile = extractExtension(filename);
  if (fromFile) {
    return fromFile;
  }
  try {
    const pathname = decodeURIComponent(new URL(urlStr).pathname);
    return extractExtension(pathname);
  } catch (_e) {
    return "";
  }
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

function itemTotalBytes(item) {
  if (typeof item.totalBytes === "number" && item.totalBytes > 0) {
    return item.totalBytes;
  }
  if (typeof item.fileSize === "number" && item.fileSize > 0) {
    return item.fileSize;
  }
  return 0;
}

function shouldInterceptDownload(item, config, explicitFilename = "") {
  if (!config.autoCatch) {
    return false;
  }
  const targetUrl = (item.finalUrl || item.url || "").trim();
  // Never intercept blob:, data:, file:, chrome-extension:, or internal URLs
  if (!/^https?:\/\//i.test(targetUrl)) {
    return false;
  }
  // Never intercept loopback bridge itself
  if (/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?\//i.test(targetUrl)) {
    return false;
  }
  if (isHostExcluded(targetUrl, item.referrer || "", config.excludedHosts)) {
    return false;
  }

  const effectiveFilename = explicitFilename || item.filename || "";
  const ext = extractExtensionFromItem(targetUrl, effectiveFilename);
  const mime = String(item.mime || "").split(";")[0].trim().toLowerCase();

  // Always intercept .torrent files regardless of size threshold
  if (ext === "torrent" || mime.startsWith("application/x-bittorrent") || mime.startsWith("application/bittorrent")) {
    return true;
  }

  const minBytes = Math.max(0, Number(config.minSizeMb || 0)) * 1024 * 1024;
  const knownBytes = itemTotalBytes(item);
  if (minBytes > 0 && knownBytes > 0 && knownBytes < minBytes) {
    return false;
  }

  const allowedSet = new Set(
    (config.extensions || DEFAULT_EXTENSIONS).map((e) => e.toLowerCase().replace(/^\./, ""))
  );
  if (ext && allowedSet.has(ext)) {
    return true;
  }

  if (mime && !IGNORED_MIME_PREFIXES.some((prefix) => mime.startsWith(prefix))) {
    if (INTERCEPT_MIME_PREFIXES.some((prefix) => mime.startsWith(prefix))) {
      return true;
    }
  }

  return false;
}

/**
 * Aggressively stop, delete any partial/completed local file, and erase the browser download entry.
 */
function stopAndEraseBrowserDownload(downloadId) {
  if (!extApi.downloads) {
    return;
  }

  const cleanupEntry = () => {
    if (extApi.downloads.removeFile) {
      try {
        extApi.downloads.removeFile(downloadId, () => {
          void extApi.runtime.lastError;
        });
      } catch (_e) {
        // ignore if file wasn't created yet
      }
    }
    if (extApi.downloads.erase) {
      try {
        extApi.downloads.erase({ id: downloadId }, () => {
          void extApi.runtime.lastError;
        });
      } catch (_e) {
        // ignore
      }
    }
  };

  try {
    extApi.downloads.cancel(downloadId, () => {
      void extApi.runtime.lastError;
      cleanupEntry();
      // Second sweep 180ms later in case browser finalized file stream asynchronously
      setTimeout(cleanupEntry, 180);
    });
  } catch (_e) {
    cleanupEntry();
  }
}

function safePauseBrowserDownload(downloadId) {
  if (extApi.downloads && extApi.downloads.pause) {
    try {
      extApi.downloads.pause(downloadId, () => {
        void extApi.runtime.lastError;
      });
    } catch (_e) {
      // ignore if browser disallow pausing at current state
    }
  }
}

function safeResumeBrowserDownload(downloadId) {
  if (extApi.downloads && extApi.downloads.resume) {
    try {
      extApi.downloads.resume(downloadId, () => {
        void extApi.runtime.lastError;
      });
    } catch (_e) {
      // ignore
    }
  }
}

/**
 * Intercept a browser download immediately:
 * 1. Pause native browser download synchronously so it stops fetching bytes / popping Save As.
 * 2. Hand off to FluxDM Desktop's non-blocking local endpoint (<5ms loopback).
 * 3. Cancel + removeFile + erase browser download on accept, OR resume native download if Desktop is offline.
 */
async function attemptInterceptDownload(downloadItem, explicitFilename = "") {
  if (!downloadItem || typeof downloadItem.id !== "number") {
    return false;
  }
  if (handledDownloadIds.has(downloadItem.id)) {
    return true;
  }

  const config = await getConfig();
  if (!shouldInterceptDownload(downloadItem, config, explicitFilename)) {
    return false;
  }

  handledDownloadIds.add(downloadItem.id);
  pendingFilenameIds.delete(downloadItem.id);
  setTimeout(() => handledDownloadIds.delete(downloadItem.id), 60000);

  // Immediately pause browser transfer before awaiting loopback handoff
  safePauseBrowserDownload(downloadItem.id);

  const targetUrl = (downloadItem.finalUrl || downloadItem.url || "").trim();
  const cleanFilename = extractBasename(explicitFilename || downloadItem.filename);
  const totalBytes = itemTotalBytes(downloadItem);

  try {
    await sendToFluxDM(
      {
        url: targetUrl,
        filename: cleanFilename || null,
        referrer: downloadItem.referrer || "",
        user_agent: navigator.userAgent,
        file_size: totalBytes,
        interactive: false
      },
      config.bridgePort,
      1800
    );

    stopAndEraseBrowserDownload(downloadItem.id);
    flashBadge("↓", "#4F46E5");
    return true;
  } catch (_err) {
    // FluxDM Desktop is closed/unreachable — resume native browser download seamlessly
    handledDownloadIds.delete(downloadItem.id);
    safeResumeBrowserDownload(downloadItem.id);
    return false;
  }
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
  void refreshCachedConfig();
  setupContextMenus();
});

if (extApi.runtime.onStartup) {
  extApi.runtime.onStartup.addListener(() => {
    void refreshCachedConfig();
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
        config.bridgePort,
        3000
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

// 1. Early hook: fires the instant a download starts (catches direct URLs before headers even finish)
if (extApi.downloads && extApi.downloads.onCreated) {
  extApi.downloads.onCreated.addListener((downloadItem) => {
    if (!downloadItem || handledDownloadIds.has(downloadItem.id)) {
      return;
    }
    // Ignore historical completed/interrupted entries loaded at browser startup
    if (downloadItem.state && downloadItem.state !== "in_progress") {
      return;
    }

    if (shouldInterceptDownload(downloadItem, cachedConfig)) {
      void attemptInterceptDownload(downloadItem);
    } else {
      // Filename may arrive moments later via Content-Disposition (onDeterminingFilename / onChanged)
      pendingFilenameIds.add(downloadItem.id);
      setTimeout(() => pendingFilenameIds.delete(downloadItem.id), 30000);
    }
  });
}

// 2. Chromium Content-Disposition hook: fires BEFORE Chrome creates file on disk or opens Save As dialog!
if (extApi.downloads && extApi.downloads.onDeterminingFilename) {
  extApi.downloads.onDeterminingFilename.addListener((downloadItem, suggest) => {
    if (!downloadItem) {
      return;
    }
    if (handledDownloadIds.has(downloadItem.id)) {
      stopAndEraseBrowserDownload(downloadItem.id);
      if (typeof suggest === "function") {
        suggest();
      }
      return;
    }

    if (shouldInterceptDownload(downloadItem, cachedConfig, downloadItem.filename || "")) {
      // Pause synchronously right inside onDeterminingFilename and hand off
      safePauseBrowserDownload(downloadItem.id);
      attemptInterceptDownload(downloadItem, downloadItem.filename || "").finally(() => {
        if (typeof suggest === "function") {
          try {
            suggest();
          } catch (_e) {
            // suggest already resolved or download canceled
          }
        }
      });
      return true;
    }

    if (typeof suggest === "function") {
      suggest();
    }
    return false;
  });
}

// 3. Firefox fallback & safety sweep: catches Content-Disposition filename resolution & cleans up completed races
if (extApi.downloads && extApi.downloads.onChanged) {
  extApi.downloads.onChanged.addListener((delta) => {
    if (!delta || typeof delta.id !== "number") {
      return;
    }

    // If an already-intercepted download transitioned state before cancel finished, wipe its local file & entry
    if (handledDownloadIds.has(delta.id)) {
      if (delta.state && delta.state.current === "complete") {
        stopAndEraseBrowserDownload(delta.id);
      }
      return;
    }

    // Firefox resolves downloadItem.filename via onChanged (since it lacks onDeterminingFilename)
    if (delta.filename && delta.filename.current && pendingFilenameIds.has(delta.id)) {
      pendingFilenameIds.delete(delta.id);
      if (extApi.downloads.search) {
        extApi.downloads.search({ id: delta.id }, (items) => {
          void extApi.runtime.lastError;
          const item = items && items[0];
          if (item && (!item.state || item.state === "in_progress")) {
            void attemptInterceptDownload(item, delta.filename.current);
          }
        });
      }
    }
  });
}
