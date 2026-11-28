---
name: phonebridge
description: Set up PhoneBridge on a Windows PC so an iPhone works as the PC's wireless microphone and shares the clipboard both ways (text, links, images). Use when the user says "GO and create Phone Bridge with my iPhone", "set up PhoneBridge", "use my iPhone as a mic on Windows", "iPhone clipboard sync with Windows", or asks to install/repair/uninstall PhoneBridge.
---

# PhoneBridge setup runbook

PhoneBridge = a small Windows app (Python, packaged as `PhoneBridge.exe`) + a web page the iPhone opens in Safari.
No app is installed on the iPhone. Source: https://github.com/fahad-poran/phonebridge

Follow the steps in order. Keep the user informed in plain, non-technical words. Ask before anything that
downloads, installs, or needs admin rights. Never ask the user for passwords.

## 0. Plan + checks
Make a task list from the steps below. Then check (read-only):
- Windows 10/11 x64: `[Environment]::OSVersion`, `$env:PROCESSOR_ARCHITECTURE`.
- Python 3.12+: `py -3 --version` or `python --version`. If missing, ask, then `winget install -e --id Python.Python.3.12`
  (open a new shell afterwards so PATH updates).
- git: `git --version`. If missing, ask, then `winget install -e --id Git.Git`
  (fallback: download the repo ZIP from GitHub with the user's OK).
- Is PhoneBridge already installed? `Test-Path "$env:USERPROFILE\Apps\PhoneBridge\PhoneBridge.exe"`.
  If yes, offer to update (stop it first: `Stop-Process -Name PhoneBridge`).

## 1. Get the source (outside OneDrive)
OneDrive/Dropbox folders lock files during the build, so use a local folder:
```powershell
git clone https://github.com/fahad-poran/phonebridge "$env:USERPROFILE\Apps\PhoneBridge-src"
# update instead: git -C "$env:USERPROFILE\Apps\PhoneBridge-src" pull
```

## 2. Virtual microphone driver (VB-Cable)
Windows has no API for an app to *be* a microphone, so PhoneBridge plays the iPhone audio into the free
VB-Audio Virtual Cable driver: whatever is played into **"CABLE Input"** comes out of the recording device **"CABLE Output"**.

Check whether it is installed:
```powershell
Get-PnpDevice -Class AudioEndpoint -ErrorAction SilentlyContinue | Where-Object FriendlyName -like '*CABLE*'
```
If nothing is listed:
1. Ask the user's permission to download `VBCABLE_Driver_Pack46.zip` (~1 MB) from the **official site only**:
   https://vb-audio.com/Cable/ (the download link on that page; currently
   `https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip`). Never use a mirror.
2. Extract into a new empty folder, e.g. `$env:TEMP\vbcable`.
3. Tell the user to right-click **VBCABLE_Setup_x64.exe → Run as administrator → Install Driver** themselves
   (it needs an admin/UAC prompt; do not try to bypass it). Reboot if the installer asks.
4. Re-check with the command above. The app also shows "Virtual mic: Ready" once it sees it.

The clipboard part works without VB-Cable, so you can continue while the user installs it.

## 3. Build and install the app
```powershell
cd "$env:USERPROFILE\Apps\PhoneBridge-src"
cmd /c "echo.| build.bat"
```
`build.bat` creates a venv in `%LOCALAPPDATA%\PhoneBridge\venv`, installs `requirements.txt` + PyInstaller,
builds to `%USERPROFILE%\Apps\PhoneBridge\PhoneBridge.exe`, and creates Desktop + Start-menu shortcuts.
It takes 2–5 minutes the first time — run it in the background and wait for it to finish.
If it fails with `PermissionError`, an old PhoneBridge.exe is still running or the folder is synced: stop it and retry.

Launch it: `Start-Process "$env:USERPROFILE\Apps\PhoneBridge\PhoneBridge.exe"`

## 4. Verify the PC side
- `Invoke-WebRequest http://127.0.0.1:8780/local/show -UseBasicParsing` → status 200 (also brings the window up).
- `Resolve-DnsName "phonebridge-$($env:COMPUTERNAME.ToLower()).local" -ErrorAction SilentlyContinue` → the PC's LAN IPs.
- Log file: `%LOCALAPPDATA%\PhoneBridge\phonebridge.log` should list each network ("Network: Wi-Fi …").
- If Windows Firewall pops up, tell the user to tick **Private networks** and click Allow
  (Public too only if their office network is marked Public). Do not change firewall settings yourself without asking.

## 5. iPhone side (tell the user exactly this)
The iPhone and PC must be on the **same network**. Any of these works:
- PC on Wi-Fi, iPhone on the same Wi-Fi.
- **PC on a wired LAN cable, iPhone on the office/home Wi-Fi** of the same network, even when the
  address ranges differ (e.g. PC `192.168.1.x`, iPhone `192.168.2.x`) as long as the router connects them.
- iPhone plugged in by USB cable with Personal Hotspot on (step 7).

How to check the wired-PC + Wi-Fi-phone case: ask the user for the iPhone's IP
(Settings → Wi-Fi → ⓘ → IP Address), then from the PC run `ping <iphone-ip>` and
`tracert -d -h 3 <iphone-ip>`. A reply (usually via the office router) means it can work.
No reply = the Wi-Fi is a separate network (guest Wi-Fi, a separate router, client isolation): use the
USB cable (step 7) or put the PC's Wi-Fi on the same Wi-Fi as the phone.
1. Open the **PhoneBridge** window on the PC. Point the iPhone **Camera** at the QR code and tap the link.
2. First time only — install the certificate (Safari only allows the microphone on secure pages):
   - Tap **Download certificate → Allow → Close**.
   - **Settings → Profile Downloaded → Install** (enter the iPhone passcode on the phone).
   - **Settings → General → About → Certificate Trust Settings →** turn on **PhoneBridge Local CA**.
   - Go back to Safari; the page opens PhoneBridge by itself.
3. Tap **Share → Add to Home Screen**. From now on just open that icon.
4. The PC window turns green ("iPhone: Connected").

## 6. Microphone + clipboard check
- In the PC window click **Turn mic on**; on the iPhone tap **Turn on microphone** → **Allow**.
  Speak: the level meter in the PC window should move.
- In Zoom/Teams/Discord/Windows Sound settings choose the microphone **CABLE Output (VB-Audio Virtual Cable)**.
- Copy some text on the PC → it appears on the iPhone; tap **Copy**. On the iPhone use **Paste & send** → it lands on the PC clipboard.
- Copy a screenshot on the PC (Win+Shift+S) → it appears on the iPhone; long-press or Share → Save Image.

## 7. Optional: USB-C / Lightning cable instead of Wi-Fi
The iPhone cannot be a USB microphone for Windows, but the cable can carry the network:
iPhone **Settings → Personal Hotspot → Allow Others to Join**, plug in, tap **Trust**. Windows needs Apple's
driver (install "Apple Devices" from the Microsoft Store if the PC has never seen an iPhone). The PC gets a
`172.20.10.x` address that PhoneBridge labels "iPhone USB cable / hotspot". Warn: Windows may use the phone's
mobile data for internet while plugged in.

## Troubleshooting
| Symptom | Cause | Fix |
|---|---|---|
| Worked once, then "can't connect" | PC on two networks / IP changed | Re-scan the QR once (the app has a fixed `.local` name + auto-failover). In the PC window pick the right **Network** under the QR. |
| QR scan: page never opens, PC on LAN cable, phone on Wi-Fi | Different subnets: `.local` names don't cross routers, or the **Network** picker is pinned to an address the Wi-Fi can't reach | Set **Network** under the QR to **Automatic** (the QR then uses the PC's main routed IP, the one on the default gateway). Check with `ping <iphone-ip>`. If ping works but the page still doesn't open, the firewall (Windows "Public" profile / company antivirus) blocks ports 8780/8781: ask before adding an allow rule. |
| Page loads but stays "Connecting…" | Firewall/antivirus blocks ports 8780/8781 | Allow PhoneBridge on Private networks; company antivirus may need IT. |
| "This connection is not private" | Certificate not trusted | Redo step 5.2, especially Certificate Trust Settings. |
| Mic meter flat | iPhone locked / page in background, or mic not allowed | Keep the PhoneBridge page open and the screen on; tap Turn on microphone again. |
| Apps hear nothing | Wrong input device | Select **CABLE Output** as the mic in the app. |
| "Virtual mic: Not installed" | VB-Cable missing or needs reboot | Step 2, then click **Check again**. |
| Build `PermissionError` | App running or folder synced by OneDrive | Quit PhoneBridge from the tray; build outside OneDrive. |

## Uninstall
Quit from the tray, then delete `%USERPROFILE%\Apps\PhoneBridge`, `%USERPROFILE%\Apps\PhoneBridge-src`,
`%LOCALAPPDATA%\PhoneBridge`, the Desktop/Start shortcuts, and the `PhoneBridge` value under
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (ask before deleting). On the iPhone:
Settings → General → VPN & Device Management → PhoneBridge Local CA → **Remove Profile**.
VB-Cable: run its setup again as admin → Remove Driver.

## Safety rules for you (Claude)
- Never print, upload or commit anything from `%LOCALAPPDATA%\PhoneBridge` (pairing token, CA private key, clips, logs).
- Never put the pairing link/token in chat, issues, or URLs sent elsewhere.
- Don't edit `%LOCALAPPDATA%\PhoneBridge\config.json` with Windows PowerShell 5 `Set-Content -Encoding utf8`
  (it adds a BOM; older builds then reset the pairing key). Change settings in the app window instead.
- Don't disable the firewall or antivirus; only add an allow rule with the user's OK.
- Remind the user that the clipboard history may contain passwords; "Reset pairing" and "Clear" are in the app.
