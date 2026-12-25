# Installing & Publishing the FluxDM Web Extension

## Option A — Install Immediately (No Store Wait)

### Chrome / Microsoft Edge / Brave / Opera / Vivaldi
1. Download **`FluxDM-Browser-Extension-v2.2.0-chrome-edge.zip`** from [GitHub Releases](https://github.com/SPW-SL/FluxDM/releases/latest) and extract it to a permanent folder (e.g., `C:\FluxDM-Extension` or `~/FluxDM-Extension`).
2. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
3. Toggle **Developer mode** ON (top-right corner).
4. Click **Load unpacked** and select the extracted folder.
5. Make sure **FluxDM Desktop** (`v2.2.0+`) is running — click the FluxDM extension icon in your browser toolbar to see **`● Connected v2.2.0`**.

### Mozilla Firefox
1. Download **`FluxDM-Browser-Extension-v2.2.0-firefox.zip`** from [GitHub Releases](https://github.com/SPW-SL/FluxDM/releases/latest).
2. Open `about:debugging#/runtime/this-firefox` → **Load Temporary Add-on...** and select the `.zip` (or sign it for free as a self-distributed `.xpi` on [addons.mozilla.org](https://addons.mozilla.org/developers/)).

---

## Option B — Publish to Official Browser Stores (Copy-Paste Ready)

Because browser stores require your personal developer account sign-in (and Google charges a one-time \$5 developer registration fee on Chrome Web Store), upload the pre-built `.zip` from GitHub Releases using the exact fields below:

| Store | Developer Dashboard | File to Upload | Cost |
| :--- | :--- | :--- | :--- |
| **Chrome Web Store** | `https://chrome.google.com/webstore/devconsole` | `FluxDM-Browser-Extension-v2.2.0-chrome-edge.zip` | \$5 one-time |
| **Microsoft Edge Add-ons** | `https://partner.microsoft.com/dashboard/microsoftedge` | `FluxDM-Browser-Extension-v2.2.0-chrome-edge.zip` | **Free (\$0)** |
| **Firefox Add-ons (AMO)** | `https://addons.mozilla.org/developers/` | `FluxDM-Browser-Extension-v2.2.0-firefox.zip` | **Free (\$0)** |

### Ready-to-Paste Chrome Web Store Privacy Tab Answers

- **Single Purpose Description:**
  > Integrates the browser with the open-source FluxDM Desktop Download Manager running locally on `127.0.0.1`, forwarding matching file/torrent downloads, magnet links, and user-selected media URLs to the desktop app.

- **Permission Justifications:**
  - **`downloads`:** Required to detect newly started file and `.torrent` downloads matching the user's configured extensions/size threshold, cancel the duplicate in-browser transfer once FluxDM Desktop confirms receipt, and fall back to normal browser downloading whenever FluxDM Desktop is closed.
  - **`contextMenus`:** Provides right-click context menu actions ("Download Link / Magnet with FluxDM", "Download Media with FluxDM", and "Send Page / Video Stream to FluxDM").
  - **`activeTab`:** Used only when the user clicks the toolbar popup button to send the current tab's URL or scan downloadable links/magnets on the current tab.
  - **`scripting`:** Executes an on-demand DOM link query on the active tab strictly when the user clicks "Scan Page Links" in the popup (no persistent content scripts on all sites).
  - **`cookies`:** Used strictly when the user clicks "Sync Media Cookies" or "Send Current Tab / Media to FluxDM" so authenticated non-DRM media streams can be fetched locally by `yt-dlp` on `127.0.0.1` without external data transmission.
  - **`storage`:** Stores local user preferences (bridge port, auto-catch toggle, file extension filter list, and bypassed site hostnames).
  - **`notifications`:** Displays a local desktop notification if FluxDM Desktop is offline when the user manually triggers a context-menu handoff.
  - **Host Permissions (`http://127.0.0.1/*`, `https://*/*`):** Communicates exclusively with the local FluxDM Desktop application's loopback bridge server on `127.0.0.1` and reads site cookies on explicit user media handoff; zero external network requests are made.

- **Remote Code:** Select **"No, I am not using Remote code"** (all JavaScript is self-contained inside the package).
- **Data Usage Checkboxes:** Certify that **no user data is collected or transmitted outside the local device**.
- **Privacy Policy URL:**
  `https://github.com/SPW-SL/FluxDM/blob/main/browser-extension/PRIVACY_POLICY.md`
