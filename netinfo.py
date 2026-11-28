"""Network helpers: which addresses this PC has, and a fixed .local name via mDNS/Bonjour.

The PC can be on several networks at once (office Ethernet, Wi-Fi, iPhone USB
hotspot) and its IP can change. The iPhone therefore connects to a fixed name,
phonebridge-<pc>.local, that we announce on every network with Bonjour (mDNS).
"""
from __future__ import annotations

import logging
import re
import socket

import psutil
from zeroconf import IPVersion, ServiceInfo, Zeroconf

log = logging.getLogger("phonebridge")

KIND_ORDER = {"iphone": 0, "wifi": 1, "lan": 2}
KIND_LABEL = {"iphone": "iPhone USB cable / hotspot", "wifi": "Wi-Fi", "lan": "Wired network"}


def addresses() -> list[dict]:
    """Usable IPv4 addresses, best first: [{ip, iface, kind, label}]."""
    stats = psutil.net_if_stats()
    out = []
    for iface, addrs in psutil.net_if_addrs().items():
        st = stats.get(iface)
        if st is not None and not st.isup:
            continue
        low = iface.lower()
        if "loopback" in low or "vethernet" in low or "virtualbox" in low or "vmware" in low:
            continue
        for a in addrs:
            if a.family != socket.AF_INET:
                continue
            ip = a.address
            if ip.startswith(("127.", "169.254.")):
                continue
            if ip.startswith("172.20.10."):  # what an iPhone hotspot / USB tether hands out
                kind = "iphone"
            elif "wi-fi" in low or "wlan" in low or "wireless" in low:
                kind = "wifi"
            else:
                kind = "lan"
            out.append({"ip": ip, "iface": iface, "kind": kind,
                        "label": f"{KIND_LABEL[kind]} ({iface}) · {ip}"})
    out.sort(key=lambda d: KIND_ORDER[d["kind"]])
    return out


def primary_ip() -> str | None:
    """The address Windows uses for its default route (internet / office router).

    A phone on another subnet of the same office network (e.g. Wi-Fi 192.168.2.x vs
    wired 192.168.1.x) can reach the PC only through the router, i.e. via this
    address, and it can't resolve .local names across subnets. Nothing is sent.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 53))
        ip = s.getsockname()[0]
        return None if ip.startswith(("0.", "127.")) else ip
    except OSError:
        return None
    finally:
        s.close()


def mdns_name(pc_name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", pc_name.lower()).strip("-") or "pc"
    return f"phonebridge-{slug}.local"


class Advertiser:
    """Announces <name>.local (and a PhoneBridge service) on all networks."""

    def __init__(self, host: str, port: int, pc_name: str):
        self.host = host.rstrip(".") + "."
        self.port = port
        self.pc_name = pc_name
        self.zc: Zeroconf | None = None
        self.info: ServiceInfo | None = None

    def _info(self, ips: list[str]) -> ServiceInfo:
        return ServiceInfo(
            "_https._tcp.local.",
            f"PhoneBridge {self.pc_name}._https._tcp.local.",
            addresses=[socket.inet_aton(i) for i in ips],
            port=self.port,
            server=self.host,
            properties={"path": "/"},
        )

    def start(self, ips: list[str]) -> None:
        try:
            self.zc = Zeroconf(ip_version=IPVersion.V4Only)
            self.info = self._info(ips)
            self.zc.register_service(self.info, allow_name_change=True)
            log.info("Announcing %s on the network", self.host.rstrip("."))
        except Exception as e:
            log.warning("Could not announce %s (%s) — use the address picker instead", self.host, e)
            self.zc = None

    def update(self, ips: list[str]) -> None:
        if not self.zc or not self.info:
            return self.start(ips)
        try:
            self.zc.unregister_service(self.info)
            self.zc.close()
        except Exception:
            pass
        self.zc = None
        self.start(ips)

    def close(self) -> None:
        if self.zc:
            try:
                self.zc.unregister_all_services()
                self.zc.close()
            except Exception:
                pass
