"""Watches the Windows clipboard and can set it from phone text."""
from __future__ import annotations

import io
import logging
import threading
import time
from pathlib import Path
from typing import Callable

import win32clipboard
import win32con
from PIL import Image, ImageGrab

log = logging.getLogger("clipboard")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
MAX_TEXT = 200_000


def _open_clipboard(retries: int = 10) -> bool:
    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(0.05)
    return False


class ClipboardWatcher(threading.Thread):
    """Calls on_item(dict) whenever the PC clipboard gets new text or an image.

    dict is {"kind": "text", "text": str} or {"kind": "image", "png": bytes, "w": int, "h": int}
    """

    def __init__(self, on_item: Callable[[dict], None], interval: float = 0.3):
        super().__init__(daemon=True, name="clipboard")
        self.on_item = on_item
        self.interval = interval
        self._ignore_seq = -1
        self._lock = threading.Lock()

    def run(self) -> None:
        last = win32clipboard.GetClipboardSequenceNumber()
        while True:
            time.sleep(self.interval)
            seq = win32clipboard.GetClipboardSequenceNumber()
            if seq == last:
                continue
            last = seq
            if seq == self._ignore_seq:
                continue
            time.sleep(0.05)  # let the copying app finish writing all formats
            try:
                item = self.read()
            except Exception as e:
                log.warning("clipboard read failed: %s", e)
                continue
            if item:
                self.on_item(item)

    def read(self) -> dict | None:
        with self._lock:
            text = None
            if _open_clipboard():
                try:
                    if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                        text = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                finally:
                    win32clipboard.CloseClipboard()
            if text and text.strip():
                return {"kind": "text", "text": text[:MAX_TEXT]}

            grabbed = ImageGrab.grabclipboard()
            img = None
            if isinstance(grabbed, Image.Image):
                img = grabbed
            elif isinstance(grabbed, list):  # files copied in Explorer
                for f in grabbed:
                    if Path(f).suffix.lower() in IMAGE_EXTS:
                        try:
                            img = Image.open(f)
                            img.load()
                        except Exception:
                            img = None
                        break
            if img is None:
                return None
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA")
            out = io.BytesIO()
            img.save(out, "PNG", optimize=False)
            return {"kind": "image", "png": out.getvalue(), "w": img.width, "h": img.height}

    def set_image(self, png: bytes) -> bool:
        img = Image.open(io.BytesIO(png)).convert("RGB")
        bmp = io.BytesIO()
        img.save(bmp, "BMP")
        dib = bmp.getvalue()[14:]  # strip the BMP file header -> CF_DIB
        with self._lock:
            if not _open_clipboard():
                return False
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_DIB, dib)
            finally:
                win32clipboard.CloseClipboard()
            self._ignore_seq = win32clipboard.GetClipboardSequenceNumber()
            return True

    def set_text(self, text: str) -> bool:
        with self._lock:
            if not _open_clipboard():
                return False
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
            # don't bounce our own change back to the phone as a "PC copy"
            self._ignore_seq = win32clipboard.GetClipboardSequenceNumber()
            return True
