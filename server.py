"""PhoneBridge engine: serves the iPhone page, the desktop control page, and their WebSockets."""
from __future__ import annotations

import asyncio
import base64
import collections
import functools
import io
import json
import logging
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import time
import webbrowser
from pathlib import Path

import qrcode
from aiohttp import WSMsgType, web

import netinfo
import winutil
from audio_out import Player
from certs import ensure_server_cert
from clipboard import ClipboardWatcher
from store import ClipStore

log = logging.getLogger("phonebridge")

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
WEB = HERE / "web"
DATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PhoneBridge"
LOG_FILE = DATA / "phonebridge.log"
CABLE_URL = "https://vb-audio.com/Cable/"
LOCAL = {"127.0.0.1", "::1"}


# ---------------------------------------------------------------- helpers
def load_config() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    p = DATA / "config.json"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8-sig"))  # tolerate a BOM from Notepad/PowerShell
    except Exception:
        cfg = {}
    cfg.setdefault("token", secrets.token_urlsafe(12))
    cfg.setdefault("https_port", 8781)
    cfg.setdefault("http_port", 8780)
    cfg.setdefault("sync", True)
    cfg.setdefault("gain", 1.0)
    cfg.setdefault("start_minimized", True)
    save_config(cfg)
    return cfg


def save_config(cfg: dict) -> None:
    (DATA / "config.json").write_text(json.dumps(cfg, indent=2))


def phone_name(ua: str) -> str:
    m = re.search(r"(iPhone|iPad)[^)]*?OS (\d+)[_.](\d+)", ua)
    if m:
        return f"{m[1]} (iOS {m[2]}.{m[3]})"
    if "Android" in ua:
        return "Android phone"
    return "Web browser"


@functools.lru_cache(maxsize=4)
def qr_data_url(text: str) -> str:
    buf = io.BytesIO()
    qrcode.make(text, box_size=8, border=2).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class Phone:
    def __init__(self, ws: web.WebSocketResponse, ip: str, ua: str):
        self.id = secrets.token_hex(4)
        self.ws = ws
        self.ip = ip
        self.name = phone_name(ua)
        self.since = time.time()
        self.mic_ready = False
        self.rate = 48000

    def info(self) -> dict:
        return {"id": self.id, "name": self.name, "ip": self.ip, "since": self.since, "mic_ready": self.mic_ready}


class UiLogHandler(logging.Handler):
    def __init__(self, bridge: "Bridge"):
        super().__init__(logging.INFO)
        self.bridge = bridge

    def emit(self, record: logging.LogRecord) -> None:
        try:
            rec = {"t": record.created, "level": record.levelname, "msg": record.getMessage()}
            self.bridge.logbuf.append(rec)
            loop = self.bridge.loop
            if loop and not loop.is_closed():
                loop.call_soon_threadsafe(self.bridge.push_desktops, {"type": "log", "rec": rec})
        except Exception:
            pass


# ---------------------------------------------------------------- bridge
class Bridge:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.pc_name = socket.gethostname()
        self.mdns_host = netinfo.mdns_name(self.pc_name)
        self.addrs = netinfo.addresses()
        self.advertiser = netinfo.Advertiser(self.mdns_host, cfg["https_port"], self.pc_name)
        self.ssl_ctx: ssl.SSLContext | None = None
        self.player = Player()
        self.player.gain = float(cfg.get("gain", 1.0))
        self.store = ClipStore(DATA / "clips", limit=10)
        self.watcher = ClipboardWatcher(self._from_watcher_thread)
        self.phones: dict[str, Phone] = {}
        self.desktops: set[web.WebSocketResponse] = set()
        self.desktop_token = secrets.token_urlsafe(16)
        self.mic_enabled = False
        self.mic_source: str | None = None
        self.mic_error = ""
        self._mic_lock = asyncio.Lock()
        self.logbuf: collections.deque[dict] = collections.deque(maxlen=500)
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ready = threading.Event()
        self.error: str | None = None
        self.on_show = None   # set by the app: bring the window to front
        self.on_change = None  # set by the app: refresh tray

    # ---------------- urls / state
    @property
    def token(self) -> str:
        return self.cfg["token"]

    @property
    def ips(self) -> list[str]:
        return [a["ip"] for a in self.addrs]

    @property
    def ip(self) -> str:
        """Address for the QR code: the one picked in the window, else the PC's main
        (default-route) IP. Not the .local name: iPhones on another subnet of the same
        network (office Wi-Fi vs wired LAN) can't resolve it. Once paired, the phone
        remembers every host (.local first) and fails over between them."""
        pref = self.cfg.get("qr_host", "auto")
        if pref != "auto" and pref in self.ips:
            return pref
        main = netinfo.primary_ip()
        if main in self.ips:
            return main
        return self.ips[0] if self.ips else self.mdns_host

    @property
    def hosts(self) -> list[str]:
        """Every way the iPhone can reach this PC, best first."""
        main = netinfo.primary_ip()
        ips = sorted(self.ips, key=lambda i: i != main)  # main (routed) IP first
        return [self.mdns_host] + ips

    def app_url_for(self, host: str) -> str:
        return f"https://{host}:{self.cfg['https_port']}/?k={self.token}"

    @property
    def app_url(self) -> str:
        return self.app_url_for(self.mdns_host)

    @property
    def setup_url(self) -> str:
        return f"http://{self.ip}:{self.cfg['http_port']}/setup?k={self.token}"

    @property
    def desktop_url(self) -> str:
        return f"http://127.0.0.1:{self.cfg['http_port']}/desktop?t={self.desktop_token}"

    @property
    def mic_live(self) -> bool:
        return self.mic_enabled and self.player.active and self.mic_source in self.phones

    def state(self) -> dict:
        return {
            "type": "state",
            "pc_name": self.pc_name,
            "ip": self.ip,
            "mdns": self.mdns_host,
            "addresses": self.addrs,
            "qr_host": self.cfg.get("qr_host", "auto"),
            "phones": [p.info() for p in self.phones.values()],
            "mic": {
                "enabled": self.mic_enabled,
                "live": self.mic_live,
                "source": self.mic_source,
                "device": self.player.device_name if self.player.active else None,
                "cable": self.player.virtual_cable_installed(),
                "error": self.mic_error,
                "gain": self.player.gain,
            },
            "sync": self.cfg["sync"],
            "autostart": winutil.autostart_enabled(),
            "start_minimized": self.cfg["start_minimized"],
            "qr": qr_data_url(self.setup_url),
            "setup_url": self.setup_url,
        }

    def tray_status(self) -> str:
        n = len(self.phones)
        phone = "iPhone connected" if n == 1 else f"{n} phones connected" if n else "No iPhone connected"
        return f"{phone} · mic {'ON' if self.mic_enabled else 'off'}"

    # ---------------- sending
    @staticmethod
    async def _send(ws: web.WebSocketResponse, msg: dict) -> None:
        try:
            await ws.send_json(msg)
        except Exception:
            pass

    def push_desktops(self, msg: dict) -> None:
        for ws in list(self.desktops):
            asyncio.ensure_future(self._send(ws, msg))

    def push_phones(self, msg: dict) -> None:
        for p in list(self.phones.values()):
            asyncio.ensure_future(self._send(p.ws, msg))

    def push_state(self) -> None:
        self.push_desktops(self.state())
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass

    def push_clips(self) -> None:
        self.push_desktops({"type": "clips", "items": self.store.items})
        self.push_phones({"type": "items", "items": self.store.phone_items()})

    def phone_mic_msg(self, p: Phone) -> dict:
        return {"type": "mic", "on": self.mic_enabled,
                "stream": self.mic_live and p.id == self.mic_source}

    # ---------------- clipboard
    def _from_watcher_thread(self, raw: dict) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self._add_clip, raw, "pc")

    def _add_clip(self, raw: dict, source: str) -> None:
        to_phone = source == "phone" or self.cfg["sync"]
        if raw["kind"] == "text":
            item = self.store.add("text", source, text=raw["text"], to_phone=to_phone)
        else:
            item = self.store.add("image", source, png=raw["png"], w=raw["w"], h=raw["h"], to_phone=to_phone)
        if item is None:
            return
        what = "image" if item["kind"] == "image" else "text"
        log.info("Clipboard: new %s from %s", what, "iPhone" if source == "phone" else "PC")
        self.push_clips()

    # ---------------- mic
    async def apply_mic(self) -> None:
        async with self._mic_lock:
            ready = [p for p in self.phones.values() if p.mic_ready]
            if self.mic_source not in self.phones or not self.phones[self.mic_source].mic_ready:
                self.mic_source = ready[-1].id if ready else None
            src = self.phones.get(self.mic_source) if self.mic_source else None
            if self.mic_enabled and src:
                if not self.player.active or self.player.rate != src.rate:
                    ok, info = await asyncio.to_thread(self.player.start, src.rate)
                    self.mic_error = "" if ok else info
                    if ok:
                        log.info("Mic ON: %s → %s", src.name, info)
                    else:
                        log.error("Mic: %s", info)
            elif self.player.active:
                self.player.stop()
                log.info("Mic OFF")
            for p in self.phones.values():
                await self._send(p.ws, self.phone_mic_msg(p))
            self.push_state()

    async def set_mic(self, on: bool) -> None:
        self.mic_enabled = bool(on)
        if on and not self.phones:
            log.info("Mic switched on — waiting for the iPhone to connect")
        elif on and not any(p.mic_ready for p in self.phones.values()):
            log.info("Mic switched on — tap the red button on the iPhone to allow the microphone")
        if not on:
            self.mic_error = ""
        await self.apply_mic()

    async def level_loop(self) -> None:
        while True:
            await asyncio.sleep(0.12)
            if self.desktops and self.mic_live:
                stale = time.monotonic() - self.player.last_feed > 0.4
                self.push_desktops({"type": "level", "v": 0 if stale else self.player.level})

    # ---------------- http handlers
    def _authed(self, req: web.Request) -> bool:
        return secrets.compare_digest(req.query.get("k", ""), self.token)

    def _desktop_ok(self, req: web.Request) -> bool:
        return req.remote in LOCAL and secrets.compare_digest(req.query.get("t", ""), self.desktop_token)

    async def index(self, req):
        return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    async def check(self, req):
        ok = self._authed(req)
        return web.Response(text="ok" if ok else "unpaired", status=200 if ok else 403,
                            headers={"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"})

    async def service_worker(self, req):
        return web.FileResponse(WEB / "sw.js", headers={
            "Content-Type": "application/javascript", "Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    async def ping(self, req):
        return web.Response(text="ok", headers={"Access-Control-Allow-Origin": "*"})

    async def phone_image(self, req):
        it = self.store.get(req.match_info["id"])
        if not self._authed(req) or not it or not it.get("to_phone"):
            raise web.HTTPNotFound()
        png = self.store.png(it["id"])
        if png is None:
            raise web.HTTPNotFound()
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    async def desktop_image(self, req):
        if not self._desktop_ok(req):
            raise web.HTTPForbidden()
        png = self.store.png(req.match_info["id"])
        if png is None:
            raise web.HTTPNotFound()
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "max-age=86400"})

    async def icon(self, req):
        return web.Response(body=make_icon_png(), content_type="image/png")

    async def cert(self, req):
        # this content type makes iOS Safari offer to install it as a profile
        return web.Response(body=(DATA / "ca.crt").read_bytes(), content_type="application/x-x509-ca-cert")

    async def setup(self, req):
        html = (WEB / "setup.html").read_text(encoding="utf-8")
        ok = self._authed(req)
        # every address the phone might reach the secure app on, best first
        cands = [self.app_url_for(h) for h in self.hosts] if ok else []
        html = html.replace("{{CANDIDATES}}", json.dumps(cands))
        html = html.replace("{{HOSTS}}", json.dumps(self.hosts if ok else []))
        html = html.replace("{{PC_NAME}}", self.pc_name)
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def desktop(self, req):
        if not self._desktop_ok(req):
            raise web.HTTPForbidden()
        return web.FileResponse(WEB / "desktop.html", headers={"Cache-Control": "no-cache"})

    async def local_show(self, req):
        if req.remote not in LOCAL:
            raise web.HTTPForbidden()
        if self.on_show:
            self.on_show()
        return web.Response(text="ok")

    # ---------------- phone websocket
    async def ws_phone(self, req):
        if not self._authed(req):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=1 << 20)
        await ws.prepare(req)
        p = Phone(ws, req.remote or "?", req.headers.get("User-Agent", ""))
        self.phones[p.id] = p
        log.info("%s connected (%s)", p.name, p.ip)
        await ws.send_json({"type": "hello", "pc": self.pc_name, "hosts": self.hosts,
                            "items": self.store.phone_items()})
        await ws.send_json(self.phone_mic_msg(p))
        self.push_state()
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    if p.id == self.mic_source and self.mic_live:
                        self.player.feed(msg.data)
                    continue
                if msg.type != WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                t = data.get("type")
                if t == "send" and isinstance(data.get("text"), str) and data["text"].strip():
                    text = data["text"][:200_000]
                    ok = await asyncio.to_thread(self.watcher.set_text, text)
                    if ok:
                        self._add_clip({"kind": "text", "text": text}, "phone")
                    await ws.send_json({"type": "sent", "ok": ok})
                elif t == "micready":
                    p.mic_ready = True
                    p.rate = int(data.get("sampleRate", 48000))
                    log.info("%s: microphone allowed (%d Hz)", p.name, p.rate)
                    await self.apply_mic()
                elif t == "micgone":
                    p.mic_ready = False
                    log.info("%s: microphone released", p.name)
                    await self.apply_mic()
                elif t == "micstop":
                    log.info("%s: turned the mic off from the phone", p.name)
                    await self.set_mic(False)
        finally:
            self.phones.pop(p.id, None)
            log.info("%s disconnected", p.name)
            if self.loop and not self.loop.is_closed():
                await self.apply_mic()
        return ws

    # ---------------- desktop websocket
    async def ws_desktop(self, req):
        if not self._desktop_ok(req):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(req)
        self.desktops.add(ws)
        await ws.send_json(self.state())
        await ws.send_json({"type": "clips", "items": self.store.items})
        await ws.send_json({"type": "logs", "recs": list(self.logbuf)})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        await self.command(ws, json.loads(msg.data))
                    except Exception as e:
                        log.exception("command failed")
                        await self._send(ws, {"type": "toast", "msg": f"Error: {e}"})
        finally:
            self.desktops.discard(ws)
        return ws

    async def command(self, ws, d: dict) -> None:
        cmd = d.get("cmd")
        toast = lambda m: self._send(ws, {"type": "toast", "msg": m})  # noqa: E731
        if cmd == "mic":
            await self.set_mic(bool(d.get("on")))
        elif cmd == "gain":
            self.player.gain = max(0.25, min(4.0, float(d.get("value", 1))))
            self.cfg["gain"] = self.player.gain
            save_config(self.cfg)
        elif cmd == "disconnect":
            p = self.phones.get(d.get("id"))
            if p:
                log.info("Disconnecting %s", p.name)
                await p.ws.close(code=4001, message=b"disconnected by PC")
        elif cmd == "forget":
            self.cfg["token"] = secrets.token_urlsafe(12)
            save_config(self.cfg)
            log.warning("Pairing reset — phones must scan the new QR code")
            for p in list(self.phones.values()):
                await p.ws.close(code=4003, message=b"pairing reset")
            self.push_state()
        elif cmd == "copy":
            it = self.store.get(d.get("id"))
            if it:
                if it["kind"] == "text":
                    ok = await asyncio.to_thread(self.watcher.set_text, it["text"])
                else:
                    ok = await asyncio.to_thread(self.watcher.set_image, self.store.png(it["id"]))
                await toast("Copied — press Ctrl+V to paste" if ok else "Clipboard is busy, try again")
        elif cmd == "send_phone":
            if self.store.send_to_phone(d.get("id")):
                self.push_clips()
                await toast("Sent to iPhone" if self.phones else "Will show on iPhone when it connects")
        elif cmd == "pin":
            self.store.pin(d.get("id"), bool(d.get("on")))
            self.push_clips()
        elif cmd == "delete":
            self.store.delete(d.get("id"))
            self.push_clips()
        elif cmd == "clear":
            self.store.clear()
            self.push_clips()
            log.info("Clipboard history cleared (pinned clips kept)")
        elif cmd == "sync":
            self.cfg["sync"] = bool(d.get("on"))
            save_config(self.cfg)
            log.info("Auto-send PC copies to iPhone: %s", "on" if self.cfg["sync"] else "off")
            self.push_state()
        elif cmd == "autostart":
            winutil.set_autostart(bool(d.get("on")))
            self.push_state()
        elif cmd == "start_minimized":
            self.cfg["start_minimized"] = bool(d.get("on"))
            save_config(self.cfg)
            self.push_state()
        elif cmd == "get_cable":
            webbrowser.open(CABLE_URL)
        elif cmd == "recheck_cable":
            await asyncio.to_thread(self.player.refresh_devices)
            found = self.player.virtual_cable_installed()
            log.info("Virtual mic %s", "found" if found else "still not found (restart the PC after installing)")
            self.push_state()
            if found and self.mic_enabled:
                await self.apply_mic()
        elif cmd == "open_log":
            os.startfile(LOG_FILE)
        elif cmd == "open_data":
            os.startfile(DATA)
        elif cmd == "clear_logs":
            self.logbuf.clear()
        elif cmd == "qr_host":
            h = d.get("host", "auto")
            self.cfg["qr_host"] = h if h in self.ips else "auto"
            save_config(self.cfg)
            self.push_state()

    # ---------------- network changes
    def _refresh_cert(self) -> None:
        crt, key = ensure_server_cert(DATA, self.ips + ["127.0.0.1"], [self.mdns_host, self.pc_name])
        if self.ssl_ctx is None:
            self.ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.ssl_ctx.load_cert_chain(crt, key)  # applies to new connections

    async def net_watch(self) -> None:
        """Notice when the PC joins/leaves a network or gets a new IP."""
        while True:
            await asyncio.sleep(8)
            try:
                new = await asyncio.to_thread(netinfo.addresses)
            except Exception:
                continue
            if [a["ip"] for a in new] == self.ips:
                continue
            old = set(self.ips)
            self.addrs = new
            added = [a["label"] for a in new if a["ip"] not in old]
            gone = old - set(self.ips)
            log.info("Network changed%s%s", f" — new: {', '.join(added)}" if added else "",
                     f" — gone: {', '.join(sorted(gone))}" if gone else "")
            await asyncio.to_thread(self._refresh_cert)
            await asyncio.to_thread(self.advertiser.update, self.ips)
            self.push_state()
            self.push_phones({"type": "hosts", "hosts": self.hosts})

    # ---------------- lifecycle
    def build_https_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.index)
        app.router.add_get("/sw.js", self.service_worker)
        app.router.add_get("/check", self.check)
        app.router.add_get("/ping", self.ping)
        app.router.add_get("/img/{id}", self.phone_image)
        app.router.add_get("/icon.png", self.icon)
        app.router.add_get("/cert", self.cert)
        app.router.add_get("/ws/phone", self.ws_phone)
        app.router.add_static("/static/", WEB)
        return app

    def build_http_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.setup)
        app.router.add_get("/setup", self.setup)
        app.router.add_get("/cert", self.cert)
        app.router.add_get("/icon.png", self.icon)
        app.router.add_get("/desktop", self.desktop)
        app.router.add_get("/dimg/{id}", self.desktop_image)
        app.router.add_get("/ws/desktop", self.ws_desktop)
        app.router.add_get("/local/show", self.local_show)
        app.router.add_static("/static/", WEB)
        return app

    async def serve(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._mic_lock = asyncio.Lock()
        self._refresh_cert()
        r1 = web.AppRunner(self.build_https_app(), access_log=None)
        r2 = web.AppRunner(self.build_http_app(), access_log=None)
        await r1.setup()
        await r2.setup()
        await web.TCPSite(r1, "0.0.0.0", self.cfg["https_port"], ssl_context=self.ssl_ctx).start()
        await web.TCPSite(r2, "0.0.0.0", self.cfg["http_port"]).start()
        self.watcher.start()
        asyncio.ensure_future(self.level_loop())
        asyncio.ensure_future(self.net_watch())
        log.info("PhoneBridge started on %s", self.pc_name)
        for a in self.addrs:
            log.info("Network: %s", a["label"])
        await asyncio.to_thread(self.advertiser.start, self.ips)
        if not self.player.virtual_cable_installed():
            log.warning("Virtual mic (VB-Cable) is not installed — the mic needs it")
        self.ready.set()
        await asyncio.Event().wait()

    def run_forever(self) -> None:
        try:
            asyncio.run(self.serve())
        except Exception as e:
            self.error = str(e)
            log.exception("server stopped")
            self.ready.set()

    def call(self, coro_fn, *args) -> None:
        """Run a Bridge coroutine from another thread (tray menu)."""
        if self.loop:
            asyncio.run_coroutine_threadsafe(coro_fn(*args), self.loop)


_icon_cache: dict[int, bytes] = {}


def make_icon_image(size: int = 180):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 180
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=int(40 * s), fill=(15, 118, 110))
    d.rounded_rectangle([50 * s, 28 * s, 112 * s, 152 * s], radius=12 * s, outline="white", width=max(2, int(9 * s)))
    for r in (22, 40):
        d.arc([112 * s - r * s, 90 * s - r * s, 112 * s + r * s, 90 * s + r * s],
              -50, 50, fill=(153, 246, 228), width=max(2, int(8 * s)))
    return img


def make_icon_png(size: int = 180) -> bytes:
    if size not in _icon_cache:
        buf = io.BytesIO()
        img = make_icon_image(size)
        if size == 180:  # iOS home-screen icons must be opaque
            bg = make_icon_image(size).convert("RGB")
            bg.paste((15, 118, 110), [0, 0, size, size])
            bg.paste(img, (0, 0), img)
            img = bg
        img.save(buf, "PNG")
        _icon_cache[size] = buf.getvalue()
    return _icon_cache[size]
