"""PhoneBridge desktop app: control window + tray icon around the engine in server.py."""
from __future__ import annotations

import io
import logging
import logging.handlers
import os
import sys
import threading
import urllib.request

import pystray
import webview
import win32api
import win32event
import winerror
from PIL import Image

from server import DATA, LOG_FILE, Bridge, UiLogHandler, load_config, make_icon_png

MUTEX_NAME = "Local\\PhoneBridgeSingleInstance"


def already_running(cfg: dict) -> bool:
    """If another PhoneBridge is running, ask it to show its window and return True."""
    _mutex = win32event.CreateMutex(None, False, MUTEX_NAME)
    globals()["_mutex"] = _mutex  # keep the handle alive for the life of the process
    if win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS:
        return False
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{cfg['http_port']}/local/show", timeout=3)
    except Exception:
        pass
    return True


def setup_logging(bridge: Bridge) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(fh)
    if sys.stdout:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root.addHandler(sh)
    ui = UiLogHandler(bridge)
    logging.getLogger("phonebridge").addHandler(ui)
    for name in ("audio", "clipboard"):
        logging.getLogger(name).addHandler(ui)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


def main() -> None:
    cfg = load_config()
    if already_running(cfg):
        return

    bridge = Bridge(cfg)
    setup_logging(bridge)
    threading.Thread(target=bridge.run_forever, daemon=True, name="engine").start()
    bridge.ready.wait(20)
    if bridge.error:
        win32api.MessageBox(0, f"PhoneBridge could not start:\n\n{bridge.error}", "PhoneBridge", 0x10)
        return

    autostart = "--autostart" in sys.argv
    start_hidden = autostart and cfg.get("start_minimized", True)
    state = {"quitting": False, "told_tray": False}

    window = webview.create_window(
        "PhoneBridge", bridge.desktop_url, width=1120, height=730, min_size=(880, 600),
        hidden=start_hidden, background_color="#0b1110",
    )

    # ---------------- tray
    def show_window(*_):
        window.show()
        window.restore()

    def toggle_mic(*_):
        bridge.call(bridge.set_mic, not bridge.mic_enabled)

    def quit_app(*_):
        state["quitting"] = True
        bridge.player.stop()
        bridge.advertiser.close()
        tray.stop()
        window.destroy()

    tray = pystray.Icon(
        "PhoneBridge",
        Image.open(io.BytesIO(make_icon_png(64))),
        "PhoneBridge",
        pystray.Menu(
            pystray.MenuItem("Open PhoneBridge", show_window, default=True),
            pystray.MenuItem(lambda _i: bridge.tray_status(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Microphone on", toggle_mic, checked=lambda _i: bridge.mic_enabled),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit PhoneBridge", quit_app),
        ),
    )

    def on_change():
        tray.title = "PhoneBridge — " + bridge.tray_status()
        tray.update_menu()

    bridge.on_show = show_window
    bridge.on_change = on_change

    # closing the window only hides it; the tray keeps everything running
    def on_closing():
        if state["quitting"]:
            return True
        window.hide()
        if not state["told_tray"]:
            state["told_tray"] = True
            try:
                tray.notify("PhoneBridge keeps running here. Right-click the icon to quit.", "PhoneBridge")
            except Exception:
                pass
        return False

    window.events.closing += on_closing
    tray.run_detached()
    webview.start()
    os._exit(0)


if __name__ == "__main__":
    main()
