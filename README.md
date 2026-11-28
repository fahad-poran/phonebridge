# PhoneBridge

**Use your iPhone as a wireless microphone for a Windows PC, and share the clipboard between them (Mac-style), with no app on the iPhone and no cloud.**

- 🎤 **Wireless mic:** the iPhone's microphone becomes a normal Windows mic ("CABLE Output") for Zoom, Teams, Discord, OBS, and others.
- 📋 **Clipboard:** copy text, links or screenshots on the PC and they show up on the iPhone. Send text from the iPhone straight to the PC clipboard.
- 🗂 **History:** the last 10 clips are kept, and you can pin the ones you want to keep.
- 🖥 **Control window:** connect or disconnect the iPhone, turn the mic on or off with a level meter and volume, see the clipboard, read live logs, change settings.
- 📶 Works over **Wi-Fi** or an **iPhone USB cable** (Personal Hotspot tethering).

> Everything stays on your local network. Nothing is sent to the internet.

---

## Contents
1. [Quick start](#1-quick-start)
2. [Set it up with Claude Code (the skill)](#2-set-it-up-with-claude-code-the-skill)
3. [The big picture](#3-the-big-picture)
4. [Tools used and why](#4-tools-used-and-why)
5. [How the wireless mic works](#5-how-the-wireless-mic-works)
6. [How VB-Cable makes a virtual microphone](#6-how-vb-cable-makes-a-virtual-microphone)
7. [Why the iPhone needs a certificate profile](#7-why-the-iphone-needs-a-certificate-profile)
8. [How the clipboard works](#8-how-the-clipboard-works)
9. [How it reconnects and refreshes by itself](#9-how-it-reconnects-and-refreshes-by-itself)
10. [Desktop app internals](#10-desktop-app-internals)
11. [Protocol reference](#11-protocol-reference)
12. [Build from source](#12-build-from-source)
13. [Limitations (cons)](#13-limitations-cons)
14. [Privacy and security: what to be careful about](#14-privacy-and-security-what-to-be-careful-about)
15. [Uninstall](#15-uninstall)

---

## 1. Quick start

**On the PC (Windows 10/11, Python 3.12+):**
```powershell
git clone https://github.com/fahad-poran/phonebridge "$env:USERPROFILE\Apps\PhoneBridge-src"
cd "$env:USERPROFILE\Apps\PhoneBridge-src"
.\build.bat
```
This builds `%USERPROFILE%\Apps\PhoneBridge\PhoneBridge.exe` and adds a **PhoneBridge** shortcut to the Desktop and Start menu.
For the mic, install the free [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) driver (`VBCABLE_Setup_x64.exe` → Run as administrator).

> Clone and build **outside** OneDrive or Dropbox folders. Sync tools lock files while PyInstaller is working.

**On the iPhone (same network: the same Wi-Fi, or office Wi-Fi while the PC is on a LAN cable):**
1. Open PhoneBridge on the PC and scan its QR code with the iPhone Camera.
2. First time only, install the certificate: tap **Download certificate**, then go to Settings → **Profile Downloaded** → Install, then Settings → General → About → **Certificate Trust Settings** → turn on *PhoneBridge Local CA*.
3. Tap Share → **Add to Home Screen**. After that, opening the icon is all you need to do.

**Mic:** click **Turn mic on** in the PC window, tap **Turn on microphone** on the iPhone, then choose **CABLE Output** as the microphone in your app.

---

## 2. Set it up with Claude Code (the skill)

[`skills/phonebridge/SKILL.md`](skills/phonebridge/SKILL.md) is a public [Claude Code](https://claude.com/claude-code) skill. It is a step-by-step runbook that lets Claude do the whole setup on a new Windows PC: it checks for Python and git, clones the repo, guides the VB-Cable install, builds, launches, checks that everything works, and walks you through the iPhone steps and troubleshooting.

Install the skill once per PC:
```powershell
git clone https://github.com/fahad-poran/phonebridge "$env:TEMP\phonebridge-skill"; New-Item -ItemType Directory -Force "$env:USERPROFILE\.claude\skills" | Out-Null; Copy-Item -Recurse -Force "$env:TEMP\phonebridge-skill\skills\phonebridge" "$env:USERPROFILE\.claude\skills\"
```
Then tell Claude Code:

> **GO and create Phone Bridge with my iPhone**

Claude asks before it downloads or installs anything. Steps that need administrator rights (the VB-Cable driver) and steps on the iPhone are left for you to do.

---

## 3. The big picture

```mermaid
flowchart LR
    subgraph IPHONE["iPhone · Safari web app, no install"]
        MIC["Microphone<br/>getUserMedia"] --> WL["AudioWorklet<br/>20 ms Int16 PCM"]
        UI["PhoneBridge page<br/>clips · Send to PC · mic"]
        SW["Service worker<br/>offline copy of the page"]
    end

    subgraph PC["Windows PC · PhoneBridge.exe, Python"]
        HTTPS["aiohttp HTTPS :8781<br/>/ws/phone"]
        HTTP["aiohttp HTTP :8780<br/>setup · cert · desktop UI"]
        ENG["Bridge engine<br/>state · pairing · logs"]
        PLAY["Audio player<br/>jitter buffer + gain"]
        CLIP["Clipboard watcher<br/>pywin32 + Pillow"]
        STORE["Clip store<br/>last 10 + pinned"]
        WIN["Control window<br/>pywebview / WebView2"]
        TRAY["Tray icon<br/>pystray"]
        MDNS["mDNS / Bonjour<br/>phonebridge-pc.local"]
    end

    VB["VB-Cable driver<br/>CABLE Input → CABLE Output"]
    APPS["Zoom · Teams · Discord<br/>mic = CABLE Output"]

    WL -- "binary audio frames, WSS" --> HTTPS
    UI <-- "JSON: clips, mic on/off, hosts" --> HTTPS
    HTTPS --> ENG
    ENG --> PLAY --> VB --> APPS
    CLIP <--> ENG
    ENG <--> STORE
    WIN <-- "localhost only /ws/desktop" --> HTTP
    HTTP --> ENG
    TRAY --> ENG
    MDNS -. "name → all PC IPs" .-> IPHONE
```

There is one Python process. The **engine** is an asyncio event loop running two small web servers:
- **:8781 (HTTPS)** for the iPhone, because Safari only allows the microphone on secure pages.
- **:8780 (HTTP)** for the one-time setup page, the certificate download, and the local control window. The desktop parts only accept connections from `127.0.0.1`.

The control window is the same kind of web page, shown in a native window by **pywebview**. Closing the window hides it to the tray, and the mic and clipboard keep running.

---

## 4. Tools used and why

| Tool / library | Used for | Why this one |
|---|---|---|
| **Python 3.12** | the whole PC side | Fast to build, with good Windows, audio and crypto libraries. |
| **aiohttp** | HTTPS/HTTP server and WebSockets | A single asyncio server handles pages, WebSockets and binary audio with low latency. |
| **sounddevice + numpy** | playing PCM into "CABLE Input"; gain; level meter | PortAudio bindings that support WASAPI. numpy makes gain and RMS cheap. |
| **pywin32** | clipboard read/write, sequence number, single-instance mutex | Direct Win32 clipboard formats (`CF_UNICODETEXT`, `CF_DIB`) without polling the contents. |
| **Pillow** | reading clipboard images (`ImageGrab`), PNG/DIB conversion, icons | The standard Python imaging library. |
| **cryptography** | local CA and server certificates | Creates the self-signed CA and short-lived server certificates with the right SANs. |
| **qrcode** | the QR code in the window | Pairing becomes one scan with the iPhone camera. |
| **pywebview** (Edge **WebView2**) | the desktop control window | Native window, modern HTML UI, built into Windows 11, nothing extra to install. |
| **pystray** | tray icon and menu | Keeps running in the background with quick mic on/off and Quit. |
| **psutil** | listing network interfaces | Picks out the Wi-Fi, wired and iPhone-tether addresses and ignores VM adapters. |
| **zeroconf** | mDNS/Bonjour name `phonebridge-<pc>.local` | A fixed name the iPhone resolves natively, so it doesn't matter when the IP changes. |
| **PyInstaller** | `PhoneBridge.exe` (onedir) | No Python needed on the user's side and no console window. |
| **VB-Audio Virtual Cable** | the virtual microphone | Windows has no user-mode API to create a mic, and VB-Cable is a free, signed driver. |
| **Safari web app** (HTML/JS, manifest, service worker) | the iPhone side | No App Store and nothing to install. Add to Home Screen makes it feel like an app. |
| **Web Audio AudioWorklet** | capturing mic samples on the iPhone | Runs on the audio thread, so frames stay steady at 20 ms even when the UI is busy. |

---

## 5. How the wireless mic works

```mermaid
sequenceDiagram
    autonumber
    participant U as You (PC window)
    participant E as Engine (PC)
    participant P as iPhone page
    participant A as Player → CABLE Input
    participant Z as Zoom/Teams (CABLE Output)

    P->>E: WSS /ws/phone?k=token  (connect)
    E-->>P: hello {pc, hosts, items}
    Note over P: user taps "Turn on microphone" (iOS needs one tap)
    P->>P: getUserMedia (echo cancellation, noise suppression)
    P->>E: {"type":"micready","sampleRate":48000}
    U->>E: Turn mic on
    E->>A: open output stream at 48 kHz mono int16 (WASAPI)
    E-->>P: {"type":"mic","on":true,"stream":true}
    loop every 20 ms
        P->>E: binary frame (960 samples × Int16)
        E->>A: feed → jitter buffer
        A->>Z: VB-Cable loopback
    end
    U->>E: Turn mic off
    E-->>P: {"type":"mic","on":false}
    E->>A: stop
```

Step by step:
1. **Capture (iPhone):** `getUserMedia` opens the mic. An `AudioWorklet` ([web/worklet.js](web/worklet.js)) runs on Safari's real-time audio thread. It clamps each float sample, converts it to **16-bit PCM**, and sends a frame every **20 ms** (`sampleRate / 50` samples).
2. **Transport:** each frame goes over the already-open secure WebSocket as a **binary message**. There's no encoding step, which keeps the delay low. The page drops frames instead of queueing when the socket is backed up (`bufferedAmount < 32 KB`).
3. **Control:** the PC decides whether the phone streams. The phone says `micready`, and the PC replies `mic on / stream` when you click **Turn mic on**. If you have several phones, only one is chosen as the source.
4. **Jitter buffer (PC):** [audio_out.py](audio_out.py) collects bytes until **60 ms** are buffered and only then starts playing, which absorbs Wi-Fi jitter. If the buffer grows past **250 ms** the oldest audio is dropped, so the delay can never build up. If the buffer runs dry it waits and primes again, rather than playing clicks.
5. **Gain and level:** the volume slider multiplies the samples with numpy (with clipping). The RMS level feeds the meter in the window.
6. **Output:** a `sounddevice` output stream plays into **"CABLE Input"**. It prefers WASAPI, then MME, then DirectSound, with automatic sample-rate conversion. If VB-Cable is missing, PhoneBridge refuses to play rather than sending your voice to the speakers.
7. **Screen wake lock:** while the mic is live the page asks iOS to keep the screen on, because iOS pauses Safari audio once the page is in the background.

Typical end-to-end delay is about **80–250 ms** on Wi-Fi, and less over a USB tether.

---

## 6. How VB-Cable makes a virtual microphone

Windows apps can only pick a microphone from *audio endpoints* registered by a driver. A normal program can't create one. **VB-Audio Virtual Cable** (installed from `VBCABLE_Driver_Pack46.zip` → `VBCABLE_Setup_x64.exe`) is a signed **kernel-mode audio driver** that registers two endpoints connected inside the driver:

```mermaid
flowchart LR
    PB["PhoneBridge.exe<br/>plays PCM"] --> CI["🔊 CABLE Input<br/>(playback device)"]
    CI -- "internal loopback<br/>inside the driver" --> CO["🎤 CABLE Output<br/>(recording device)"]
    CO --> APP["Zoom / Teams / OBS<br/>/ Windows voice typing"]
```

- Audio played into **CABLE Input** comes straight back out of **CABLE Output**, like a patch cable.
- It runs **in the background as part of Windows audio** (`audiodg.exe`). It has no window and nothing to start, and it is always available once installed (some systems need a reboot first).
- PhoneBridge never touches the driver directly. It just plays audio to a device named "CABLE Input", and the app checks for that device to show *Virtual mic: Ready*.
- VB-Cable is donationware from VB-Audio. This repo doesn't redistribute it, so download it from the official site.

---

## 7. Why the iPhone needs a certificate profile

**The rule:** Safari only allows `getUserMedia` (microphone), service workers and the async clipboard API in a **secure context**, meaning HTTPS with a certificate the phone trusts. A PC on your LAN can't get a public certificate for `192.168.x.x` or `something.local`.

**The solution:** PhoneBridge acts as its own small certificate authority ([certs.py](certs.py)):
1. On first run it creates **PhoneBridge Local CA**: an RSA key plus a 10-year self-signed root, saved in `%LOCALAPPDATA%\PhoneBridge`.
2. It issues a **server certificate** signed by that CA, valid for about 800 days (under Apple's 825-day limit), with `serverAuth` EKU. Its SANs cover **`phonebridge-<pc>.local`, the PC name, every LAN IP, localhost and 127.0.0.1**. When the PC's IPs change, a new certificate is issued automatically.
3. The iPhone downloads only the **CA certificate (public part)** as a configuration profile from `http://<pc>:8780/cert`. You install it and switch on *full trust* for it.
4. From then on Safari trusts `https://phonebridge-<pc>.local:8781`, so the mic, the service worker and the clipboard are all allowed.

```mermaid
flowchart TD
    A["Scan QR in PC window<br/>http://pc-ip:8780/setup?k=…"] --> B{"Does this iPhone already<br/>trust the PhoneBridge CA?"}
    B -- "setup page pings every<br/>https address (3 s timeout)" --> C{"any answered?"}
    C -- yes --> D["Redirect to the working<br/>https://phonebridge-pc.local:8781/?k=…&hosts=…"]
    C -- no --> E["Show 4 steps:<br/>Download → Install profile → Trust → come back"]
    E --> F["Page retries every 2 s"] --> C
    D --> G["Add to Home Screen<br/>token + all hosts saved in localStorage"]
```

> **Why the "profile" step can't be skipped:** iOS only trusts a new root CA if you install it *and* turn on full trust in Settings. That's a deliberate iOS security measure and no website can do it for you. See the [risks](#14-privacy-and-security-what-to-be-careful-about) for what trusting a CA means.

**Pairing token:** the QR link carries a random token (`?k=…`). Every phone request and WebSocket must include it, otherwise the PC answers `403`. **Reset pairing** in Settings creates a new token and disconnects all phones (close code `4003`).

---

## 8. How the clipboard works

### PC → iPhone (text, links, screenshots/images)
```mermaid
flowchart LR
    C["You press Ctrl+C<br/>or Win+Shift+S"] --> S["Windows bumps the<br/>clipboard sequence number"]
    S --> W["ClipboardWatcher thread<br/>checks every 0.3 s"]
    W --> R{"what's on it?"}
    R -- "CF_UNICODETEXT" --> T["text clip"]
    R -- "bitmap" --> I["ImageGrab → PNG clip"]
    T & I --> ST["ClipStore: dedupe by hash,<br/>keep 10 + pinned, save to disk"]
    ST --> D["push to the control window"]
    ST --> P["push to iPhones over WSS<br/>{type: items}"]
    P --> PH["iPhone list → tap Copy / Open / Save<br/>images load from /img/id?k=token"]
```

- [clipboard.py](clipboard.py) doesn't read the clipboard over and over. It only compares `GetClipboardSequenceNumber()`, which costs almost nothing, and reads the contents only when that number changes (waiting 50 ms so the copying app finishes writing every format).
- Text is read from `CF_UNICODETEXT`. Images are read with Pillow's `ImageGrab.grabclipboard()` and stored as PNG files.
- [store.py](store.py) keeps an `index.json` plus PNG files in `%LOCALAPPDATA%\PhoneBridge\clips`. Copying the same thing again moves it to the top instead of adding a duplicate.
- The iPhone gets new items straight away over the open WebSocket. On the phone, **Copy** uses `navigator.clipboard.write` (text, or an image as `image/png`), and **Save/Share** uses the iOS share sheet so photos can go to the Photos app.
- Images are sent as URLs with the token, not inside the WebSocket message, so the list stays small and the phone only downloads what it shows.

### iPhone → PC
```mermaid
flowchart LR
    A["Type or tap Paste & send<br/>on the iPhone"] --> B["{type: send, text} over WSS"]
    B --> C["Engine: set_text → CF_UNICODETEXT"]
    C --> D["remember the new sequence number<br/>(_ignore_seq, an echo guard)"]
    D --> E["Ctrl+V on the PC works"]
    C --> F["clip added to history<br/>source = iPhone"]
```
- iOS doesn't let a web page read the clipboard in the background, so sending from the phone always takes one tap: **Paste & send** reads the clipboard at that moment, with your permission.
- When the PC writes to its own clipboard, the watcher would normally see it as a "new copy" and send it back to the phone. The **echo guard** remembers the sequence number of PhoneBridge's own write and skips it.
- **Copy** on any clip in the PC window puts it back on the PC clipboard. Images are written as `CF_DIB`, so any Windows app can paste them.
- **Clipboard sync** can be switched off in the window, which stops PC → iPhone pushes.

---

## 9. How it reconnects and refreshes by itself

The first version broke when a PC with **two networks** (for example wired office LAN plus a Wi-Fi dongle) came back on a different IP, because the iPhone had saved the old address. That's fixed in several layers:

```mermaid
stateDiagram-v2
    [*] --> Open: tap Home Screen icon
    Open --> Connecting: page from network,<br/>or service-worker cache if PC unreachable
    Connecting --> Connected: WSS to phonebridge-pc.local
    Connected --> Connecting: socket closed<br/>(retry 0.5 s → 1 → 2 → 4 → 5 s)
    Connecting --> Failover: 2 failures in a row
    Failover --> Connecting: /check every saved host (2.5 s timeout),<br/>jump to the first that answers
    Connected --> Connected: PC network changed →<br/>{type: hosts} updates the saved list
    Connected --> Stopped: PC clicked Disconnect (4001)<br/>or Reset pairing (4003)
    Stopped --> [*]
```

| Layer | What it does | Where |
|---|---|---|
| **Fixed name** | `phonebridge-<pc>.local` is announced over mDNS/Bonjour on every network interface. iOS resolves `.local` names natively. | [netinfo.py](netinfo.py) `Advertiser` |
| **Remember every address** | the phone stores the name plus every PC IP (from the QR `hosts=`, the hello and later `hosts` messages) | [web/app.js](web/app.js) `pb_hosts` |
| **Failover** | after 2 failed connects it tries all saved hosts' `/check` in parallel and moves to one that works, keeping the token | `findPcElsewhere()` |
| **Offline page** | the service worker caches the page so the icon still opens (and can search) even when the old IP is dead. Network first, so updates appear straight away. | [web/sw.js](web/sw.js) |
| **Network watcher** | every 8 s the PC compares its interfaces; on a change it reissues the cert, re-announces mDNS, refreshes the window and tells phones | `Bridge.net_watch()` |
| **Live refresh** | everything (phones, mic, level meter at about 10 Hz, clips, logs) is *pushed* over WebSockets, so nothing needs a manual reload | `push_desktops()` / `push_phones()` |
| **QR uses the routed IP** | the QR code carries the PC's main IP (the one on Windows' default route), not the `.local` name, so a phone on another subnet can open it | `Bridge.ip`, `netinfo.primary_ip()` |
| **Network picker** | if automatic still picks a network the phone can't reach, choose one under the QR code | Desktop → iPhone card |

**PC on a LAN cable, iPhone on Wi-Fi (same office/home network):** this works too. Offices often give
wired PCs one address range (e.g. `192.168.1.x`) and Wi-Fi another (e.g. `192.168.2.x`), joined by the router.
mDNS `.local` names don't cross that router, so the QR code uses the PC's **main routed IP address**
(found by asking Windows which local address it would use to reach the internet; no packet is sent).
The iPhone reaches it through the router, and after pairing it still remembers every address.

```mermaid
flowchart LR
    PH["iPhone on office Wi-Fi<br/>192.168.2.x"] --> RT["Office router<br/>joins both ranges"]
    RT --> PC["PC on LAN cable<br/>192.168.1.x<br/>QR = this IP"]
    PH -. ".local name does not cross the router" .-> PC
```
If it still fails: `ping` the iPhone's IP from the PC. No reply means the Wi-Fi is a separate network (guest Wi-Fi, a
second router, client isolation): use the USB cable. Reply but no page means the PC firewall or antivirus is
blocking ports 8780/8781 on that network.

**USB-C / Lightning cable:** the iPhone can't be a USB microphone for Windows, but with **Personal Hotspot** on and the cable plugged in, Windows gets a `172.20.10.x` network over USB. PhoneBridge labels it *iPhone USB cable / hotspot* and prefers it. It's steadier and has less delay than Wi-Fi.

---

## 10. Desktop app internals

```mermaid
flowchart TD
    S["PhoneBridge.exe"] --> M{"mutex<br/>already running?"}
    M -- yes --> SH["call /local/show → bring the existing window forward, exit"]
    M -- no --> L["logging → rotating file + live UI buffer (500 lines)"]
    L --> B["Bridge thread: asyncio loop<br/>HTTPS :8781 + HTTP :8780"]
    B --> CW["ClipboardWatcher thread"]
    B --> NW["net_watch, level_loop tasks"]
    B --> AD["mDNS Advertiser"]
    L --> TR["pystray tray (detached)"]
    L --> WV["pywebview window → http://127.0.0.1:8780/desktop?t=desktop-token"]
    WV -- "close button" --> H["hide to tray (keeps running)"]
    TR -- "Quit" --> Q["stop player, close mDNS, exit"]
```

| File | Role |
|---|---|
| [app.py](app.py) | entry point: single-instance mutex, logging, window, tray, `--autostart` |
| [server.py](server.py) | `Bridge`: routes, phone and desktop WebSockets, state, mic control, network watcher, icon |
| [audio_out.py](audio_out.py) | `Player`: finds CABLE Input, jitter buffer, gain, level |
| [clipboard.py](clipboard.py) | `ClipboardWatcher`: watch, read, write text and images, echo guard |
| [store.py](store.py) | `ClipStore`: 10 clips plus pinned, saved to disk |
| [certs.py](certs.py) | local CA and server certificate |
| [netinfo.py](netinfo.py) | interface list (Wi-Fi / LAN / iPhone tether), mDNS name and advertiser |
| [winutil.py](winutil.py) | Start-with-Windows (HKCU `Run` key) |
| `web/index.html`, `app.js`, `style.css`, `worklet.js`, `sw.js`, `manifest.json` | iPhone web app |
| `web/setup.html` | first-time certificate page with auto-detect |
| `web/desktop.*` | control window UI |
| [build.bat](build.bat) | venv, PyInstaller build, shortcuts |

**Runtime data**, in `%LOCALAPPDATA%\PhoneBridge` and never in the repo:

| Item | Content |
|---|---|
| `config.json` | pairing token, ports, settings |
| `ca.key` / `ca.crt`, `server.*` | local CA and server certificate (**the private keys are sensitive**) |
| `clips/` | `index.json` plus PNGs of the last clips |
| `phonebridge.log` | rotating log |
| `venv/` | build environment |

The control window talks to the engine through `/ws/desktop`. That socket accepts **only 127.0.0.1** and needs a separate **desktop token**, so other devices on the LAN can't control the app.

---

## 11. Protocol reference

**HTTPS :8781 (iPhone, token `?k=` required)**

| Route | Purpose |
|---|---|
| `GET /` | the iPhone web app |
| `GET /sw.js` | service worker |
| `GET /check` | reachability and pairing check (CORS, used by failover) |
| `GET /ping` | setup-page trust probe |
| `GET /img/{id}` | clip image (PNG) |
| `GET /cert`, `/icon.png`, `/static/*` | CA certificate, icon, assets |
| `WS /ws/phone` | JSON control plus binary audio |

**HTTP :8780**: `/` and `/setup` (first-time page), `/cert`, `/icon.png`. Local only: `/desktop`, `/dimg/{id}`, `/ws/desktop`, `/local/show`.

**Phone WebSocket messages**

| Direction | Message |
|---|---|
| PC → phone | `hello {pc, hosts, items}`, `items {items}`, `mic {on, stream}`, `hosts {hosts}`, `sent {ok}` |
| phone → PC | `send {text}`, `micready {sampleRate}`, `micgone`, `micstop`, binary Int16 mono PCM frames |
| close codes | `4001` disconnected by the PC, `4003` pairing reset |

**Desktop WebSocket**: PC → window: `state`, `clips`, `logs`, `log`, `level`, `toast`. Window → PC commands: `mic`, `gain`, `disconnect`, `forget`, `copy`, `send_phone`, `pin`, `delete`, `clear`, `sync`, `autostart`, `start_minimized`, `get_cable`, `recheck_cable`, `qr_host`, `open_log`, `open_data`, `clear_logs`.

---

## 12. Build from source

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python app.py          # run without building
.\build.bat                             # → %USERPROFILE%\Apps\PhoneBridge\PhoneBridge.exe + shortcuts
```
Requirements: Windows 10/11 x64, Python 3.12+, the Edge WebView2 runtime (built into Windows 11), and optionally VB-Cable for the mic.

---

## 13. Limitations (cons)

- **The iPhone page must stay open with the screen on** while you use the mic. iOS pauses Safari audio in the background or when the phone is locked. A wake lock helps, but a native iOS app would be needed for true background audio.
- **One tap per session** to allow the mic, and one tap (*Paste & send*) to send from the phone. iOS doesn't allow silent access.
- **Phone → PC is text only.** Images go PC → phone.
- **Same network required:** the same Wi-Fi, a wired PC and Wi-Fi phone on one routed office/home network, or a USB tether through Personal Hotspot. Guest or "client isolation" Wi-Fi and some company networks block device-to-device traffic or mDNS.
- **Delay is about 80–250 ms.** That's fine for calls but not for music recording. One phone at a time is the mic source.
- **Windows only**, and it depends on a third-party driver (VB-Cable) for the mic.
- **First-time setup needs a trusted root certificate** on the iPhone (see below).
- Firewall or antivirus software can block ports 8780/8781. Company-managed devices may need IT approval.

---

## 14. Privacy and security: what to be careful about

| Risk | Why it matters | What to do |
|---|---|---|
| **Trusted root CA on your iPhone** | A trusted root can vouch for *any* website. If someone stole `ca.key` from your PC, they could intercept your iPhone's HTTPS traffic on a network they control. | Keep `%LOCALAPPDATA%\PhoneBridge` private, never upload it, and don't run PhoneBridge on a shared Windows account. **Remove the profile** (Settings → General → VPN & Device Management) when you stop using it. |
| **Pairing link = access** | Anyone on the same network who has the QR link or token can read your clipboard history and send text to your PC clipboard. | Don't share screenshots of the QR or link. Use **Reset pairing** if it leaks. Use it only on networks you trust, never on café, hotel or other public Wi-Fi. |
| **Clipboard history on disk** | The last 10 clips (and pinned ones) are stored **unencrypted**, and may include passwords, OTP codes or private images. | Turn **Clipboard sync** off before copying secrets, or **Clear** afterwards. Use a password manager's own autofill rather than copy/paste. |
| **Live microphone** | When the mic is on, your iPhone's audio goes to the PC and to whichever app uses CABLE Output. | Turn it off in the window when you're done. The iPhone shows a red "PC is listening" bar and iOS shows the orange mic dot. |
| **Open ports on the LAN** | 8780 (HTTP) and 8781 (HTTPS) listen on your network interfaces. The desktop API only accepts localhost, and phone routes need the token. | Allow them on **Private** networks only. Quit the app when you don't need it. |
| **mDNS broadcast** | The name `phonebridge-<pc-name>.local` is announced on the network, which shows your PC name. | Rename your PC if its name contains personal info. |
| **USB tethering** | Windows may route internet traffic through the iPhone's mobile data. | Mark the connection as metered, or watch your data usage. |
| **Workplace devices** | Installing a root CA, a kernel audio driver, or opening ports may break company policy. | Ask IT first. |
| **Logs** | `phonebridge.log` records connections and device names, not clip contents or audio. | Clear it from the Logs tab, and check it before sharing it for support. |

Nothing is sent to the internet, there's no telemetry, and no account is needed.

---

## 15. Uninstall

1. Tray icon → **Quit**.
2. Delete `%USERPROFILE%\Apps\PhoneBridge`, the source folder, `%LOCALAPPDATA%\PhoneBridge`, and the Desktop and Start-menu shortcuts.
3. If you turned on *Start with Windows*, turn it off in Settings first (or delete the `PhoneBridge` value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`).
4. iPhone: delete the Home Screen icon, then Settings → General → VPN & Device Management → *PhoneBridge Local CA* → **Remove Profile**.
5. Optional: run `VBCABLE_Setup_x64.exe` as administrator → **Remove Driver**.

---

MIT License. Not affiliated with Apple or VB-Audio.
