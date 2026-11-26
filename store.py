"""Clip history: the last 10 clips (plus pinned ones), saved to disk."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path


class ClipStore:
    def __init__(self, folder: Path, limit: int = 10):
        self.folder = folder
        self.limit = limit
        folder.mkdir(parents=True, exist_ok=True)
        self.index = folder / "index.json"
        self.items: list[dict] = []
        try:
            self.items = json.loads(self.index.read_text(encoding="utf-8"))
            self.items = [i for i in self.items if i["kind"] == "text" or self._png_path(i["id"]).exists()]
        except Exception:
            self.items = []

    # ---- helpers
    def _png_path(self, cid: str) -> Path:
        return self.folder / f"{cid}.png"

    def _save(self) -> None:
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.index)

    def _trim(self) -> None:
        unpinned = 0
        keep = []
        for it in self.items:
            if it.get("pinned"):
                keep.append(it)
            elif unpinned < self.limit:
                keep.append(it)
                unpinned += 1
            else:
                self._png_path(it["id"]).unlink(missing_ok=True)
        self.items = keep

    def get(self, cid: str) -> dict | None:
        return next((i for i in self.items if i["id"] == cid), None)

    def png(self, cid: str) -> bytes | None:
        p = self._png_path(cid)
        return p.read_bytes() if p.exists() else None

    def phone_items(self) -> list[dict]:
        return [i for i in self.items if i.get("to_phone")]

    # ---- changes
    def add(self, kind: str, source: str, *, text: str | None = None, png: bytes | None = None,
            w: int = 0, h: int = 0, to_phone: bool = True) -> dict | None:
        """Add a clip. Returns it, or None if it repeats the newest clip."""
        digest = hashlib.sha1(png if png is not None else (text or "").encode("utf-8")).hexdigest()
        same = next((i for i in self.items if i.get("hash") == digest), None)
        if same is not None:
            if same is self.items[0] and (same.get("to_phone") or not to_phone):
                return None  # nothing new
            # copied again: move the existing clip to the top instead of duplicating it
            self.items.remove(same)
            same["ts"] = time.time()
            same["source"] = source
            same["to_phone"] = same.get("to_phone") or to_phone
            self.items.insert(0, same)
            self._save()
            return same
        item = {"id": secrets.token_hex(5), "kind": kind, "source": source, "ts": time.time(),
                "hash": digest, "pinned": False, "to_phone": to_phone}
        if kind == "text":
            item["text"] = text
        else:
            self._png_path(item["id"]).write_bytes(png)
            item.update(w=w, h=h, size=len(png))
        self.items.insert(0, item)
        self._trim()
        self._save()
        return item

    def send_to_phone(self, cid: str) -> dict | None:
        it = self.get(cid)
        if it:
            self.items.remove(it)
            it["to_phone"] = True
            it["ts"] = time.time()
            self.items.insert(0, it)
            self._save()
        return it

    def pin(self, cid: str, on: bool) -> None:
        it = self.get(cid)
        if it:
            it["pinned"] = bool(on)
            self._trim()
            self._save()

    def delete(self, cid: str) -> None:
        it = self.get(cid)
        if it:
            self.items.remove(it)
            self._png_path(cid).unlink(missing_ok=True)
            self._save()

    def clear(self) -> None:
        for it in [i for i in self.items if not i.get("pinned")]:
            self.items.remove(it)
            self._png_path(it["id"]).unlink(missing_ok=True)
        self._save()
