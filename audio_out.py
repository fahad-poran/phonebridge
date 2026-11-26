"""Plays microphone audio coming from the phone into the VB-Audio virtual cable.

Anything played into "CABLE Input" comes out of the "CABLE Output" recording
device, which Windows apps (Zoom, Teams, Discord, ...) can use as a microphone.
"""
from __future__ import annotations

import logging
import threading
import time

import numpy as np
import sounddevice as sd

log = logging.getLogger("audio")

HOSTAPI_PREFERENCE = ["Windows WASAPI", "MME", "Windows DirectSound"]


class Player:
    def __init__(self, device_hint: str = "CABLE Input"):
        self.device_hint = device_hint.lower()
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._stream: sd.OutputStream | None = None
        self._primed = False
        self.rate = 48000
        self.device_name: str | None = None
        self.active = False
        self.gain = 1.0
        self.level = 0.0
        self.last_feed = 0.0

    # ---- device discovery -------------------------------------------------
    @staticmethod
    def refresh_devices() -> None:
        """Re-scan sound devices (e.g. after VB-Cable was installed)."""
        try:
            sd._terminate()
            sd._initialize()
        except Exception as e:
            log.warning("device refresh failed: %s", e)

    def candidates(self) -> list[tuple[int, str, str]]:
        """Output devices matching the hint, best host API first."""
        apis = sd.query_hostapis()
        found = []
        for idx, dev in enumerate(sd.query_devices()):
            if dev["max_output_channels"] < 1:
                continue
            if self.device_hint not in dev["name"].lower():
                continue
            api = apis[dev["hostapi"]]["name"]
            if api not in HOSTAPI_PREFERENCE:
                continue
            found.append((idx, dev["name"], api))
        found.sort(key=lambda c: HOSTAPI_PREFERENCE.index(c[2]))
        return found

    def virtual_cable_installed(self) -> bool:
        return bool(self.candidates())

    # ---- stream control ---------------------------------------------------
    def start(self, rate: int) -> tuple[bool, str]:
        """Open the output stream. Returns (ok, message)."""
        self.stop()
        self.rate = int(rate)
        with self._lock:
            self._buf.clear()
            self._primed = False

        cands = self.candidates()
        if not cands:
            return False, (
                "VB-Audio Virtual Cable not found. Install it from vb-audio.com, "
                "reboot, then restart PhoneBridge."
            )

        last_err = ""
        for idx, name, api in cands:
            extra = sd.WasapiSettings(auto_convert=True) if api == "Windows WASAPI" else None
            try:
                stream = sd.OutputStream(
                    samplerate=self.rate, channels=1, dtype="int16", device=idx,
                    latency="low", callback=self._callback, extra_settings=extra,
                )
                stream.start()
            except Exception as e:  # try the next host API
                last_err = f"{api}: {e}"
                log.warning("could not open %s via %s: %s", name, api, e)
                continue
            self._stream = stream
            self.device_name = f"{name} ({api})"
            self.active = True
            log.info("playing phone mic into %s at %d Hz", self.device_name, self.rate)
            return True, self.device_name
        return False, f"Could not open the virtual cable: {last_err}"

    def stop(self) -> None:
        s, self._stream = self._stream, None
        self.active = False
        self.level = 0.0
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    # ---- data path --------------------------------------------------------
    def feed(self, pcm: bytes) -> None:
        bps = 2  # int16 mono
        prime = int(self.rate * 0.06) * bps      # start after 60 ms buffered
        high = int(self.rate * 0.25) * bps       # never lag more than 250 ms
        a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
        if self.gain != 1.0:
            a = np.clip(a * self.gain, -32768, 32767)
        self.level = float(np.sqrt(np.mean((a / 32768) ** 2))) if a.size else 0.0
        self.last_feed = time.monotonic()
        pcm = a.astype(np.int16).tobytes()
        with self._lock:
            self._buf += pcm
            if len(self._buf) > high:            # network hiccup: drop old audio
                del self._buf[: len(self._buf) - prime]
            if not self._primed and len(self._buf) >= prime:
                self._primed = True

    def _callback(self, outdata, frames, _time, _status) -> None:
        need = frames * 2
        with self._lock:
            if not self._primed:
                outdata.fill(0)
                return
            chunk = bytes(self._buf[:need])
            del self._buf[:need]
            if len(chunk) < need:                # underflow: wait to re-prime
                self._primed = False
        if len(chunk) < need:
            chunk += b"\x00" * (need - len(chunk))
        outdata[:] = np.frombuffer(chunk, dtype=np.int16).reshape(-1, 1)
