# Privacy Policy — FluxDM Download Manager Integration Extension

**Effective Date:** December 25, 2026  
**Publisher:** SPW-SL (`https://github.com/SPW-SL/FluxDM`)

## 1. Zero Data Collection & Zero External Servers
The **FluxDM Download Manager Integration** browser extension operates **100% locally** on the user's own computer.

- We **do not** collect, transmit, store, sell, or share any personal data, browsing history, cookies, IP addresses, analytics, or telemetry to any remote or third-party server.
- All communication initiated by the extension occurs exclusively over the local loopback interface (`http://127.0.0.1:<port>`) between your web browser and the locally installed **FluxDM Desktop** application running on the same device.

## 2. Local Storage
User preferences (such as the local bridge port number, auto-catch toggle, minimum file size threshold, intercepted file extensions, and excluded site hostnames) are stored strictly locally inside your browser via `chrome.storage.local` / `browser.storage.local` and never leave your machine.

## 3. Permissions Used
- **`downloads`**: Detects newly initiated file downloads matching your configured extension/size rules so they can be handed off to FluxDM Desktop when it is running locally.
- **`contextMenus`**: Adds right-click menu items (*"Download Link with FluxDM"*, *"Download Media with FluxDM"*, and *"Send Page / Video Stream to FluxDM"*).
- **`activeTab` & `scripting`**: Accessed **only** when you explicitly click *"Send Current Tab"* or *"Scan Links on Page"* inside the extension popup to locate downloadable file links on the active tab.
- **`cookies`**: Accessed **only** when you click *"Sync Media Cookies"* or *"Send Current Tab / Media to FluxDM"* to pass your own active media-site session cookies strictly to your local FluxDM Desktop application over `127.0.0.1` (never transmitted externally).
- **`storage`**: Saves your extension preferences locally.
- **`notifications`**: Alerts you if FluxDM Desktop is not running when you manually send a link.
- **`http://127.0.0.1/*` & `https://*/*`**: Connects strictly to your local FluxDM Desktop application on `127.0.0.1` and reads site cookies on user-triggered media handoff.

## 4. Open Source Transparency
The complete source code for both the browser extension and the desktop application is publicly auditable under the MIT License at:
https://github.com/SPW-SL/FluxDM
