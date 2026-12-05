"""Updating the exe to the latest release on GitHub.

At startup the exe asks GitHub for the latest release; if it is newer and carries Verba.exe with its
SHA-256 digest, the UI offers it. Installing downloads the exe next to the running one, checks the
digest, swaps the files (a running exe cannot be overwritten, but it can be renamed) and hands over
to app.py, which quits and starts the new exe. Run from source, nothing is checked: people update with git.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from .config import APP_NAME, VERSION
from .errors import UserError

log = logging.getLogger(__name__)

REPO = "tomoking2004/verba"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = f"{APP_NAME}.exe"
HEADERS = {"User-Agent": f"{APP_NAME}/{VERSION}"}  # Nothing about the user or the PC
CHUNK = 1 << 16

FAILED = "更新できませんでした。"
OFFLINE = FAILED + "インターネットに接続できません"
BROKEN = FAILED + "ダウンロードしたファイルが壊れています"
UNWRITABLE = FAILED + f"{APP_NAME} のフォルダに書き込めません"
REFUSED = FAILED + "GitHub から新しい版を受け取れません"
UNKNOWN = FAILED + "もう一度試してください"
NONE_NEWER = "新しい版が見つかりません"

# The status when there is nothing to update (run from source, or no updater given).
NO_UPDATE = {"latest": None, "phase": "idle", "progress": 0, "error": None}


class _Cancelled(Exception):
    """The user cancelled the download."""


def parse_version(text: str) -> tuple[int, ...] | None:
    """Return (0, 4, 1) for "v0.4.1" or "0.4.1", or None for anything else (a pre-release tag, for one)."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(n) for n in match.groups()) if match else None


def _paths() -> tuple[Path, Path, Path]:
    """Return the running exe, the download beside it, and the old exe set aside by an update."""
    exe = Path(sys.executable)
    return exe, exe.with_name(exe.name + ".download"), exe.with_name(exe.name + ".old")


class Updater:
    """Finds a newer release and installs it, in background threads; the UI follows status()."""

    def __init__(self, on_ready: Callable[[], None] = lambda: None) -> None:
        self._on_ready = on_ready  # Called once the new exe is in place: the app quits and starts it.
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._latest: dict | None = None
        self._phase = "idle"  # idle | downloading | installing | restarting
        self._progress = 0.0
        self._error: str | None = None  # Told to the UI once, by the next status()

    def supported(self) -> bool:
        """Whether this is the exe (from source, people update with git)."""
        return bool(getattr(sys, "frozen", False))

    def start(self) -> None:
        """At startup: clear what the last update left, then look for a newer release, in the background.

        One after the other, so a download offered by the check is never one the cleanup removes.
        """
        if not self.supported():
            return
        threading.Thread(target=lambda: (self.cleanup(), self.check()), name="update-check", daemon=True).start()

    def cleanup(self, tries: int = 8, interval: float = 0.5) -> None:
        """Remove the old exe and a partial download that the last update left.

        The old exe stays locked until its process has exited, so try a few times; what is left is tried
        again at the next start.
        """
        _, part, old = _paths()
        for _ in range(tries):
            left = [p for p in (part, old) if p.exists()]
            for path in left:
                try:
                    path.unlink()
                except OSError:
                    pass
            if not any(p.exists() for p in left):
                return
            time.sleep(interval)
        log.info("left for the next start: %s", ", ".join(p.name for p in (part, old) if p.exists()))

    def check(self) -> None:
        """Ask GitHub for the latest release and remember it if it is newer. A failure is only logged."""
        req = urllib.request.Request(LATEST_URL, headers={**HEADERS, "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                release = json.loads(resp.read().decode("utf-8"))
        except (OSError, http.client.HTTPException) as exc:  # Offline, rate-limited, or GitHub is down
            log.info("cannot check for an update: %s", exc)
            return
        except ValueError:
            log.warning("the latest release is not JSON")
            return
        latest = self._newer(release)
        log.info("latest release: %s", latest["version"] if latest else "none newer")
        with self._lock:
            self._latest = latest

    @staticmethod
    def _newer(release: object) -> dict | None:
        """Return the release in the shape the updater keeps, or None if it is not newer or cannot be installed."""
        if not isinstance(release, dict):
            return None
        tag = str(release.get("tag_name") or "")
        version = parse_version(tag)
        if not version or version <= parse_version(VERSION):
            return None
        asset = next((a for a in release.get("assets") or [] if isinstance(a, dict) and a.get("name") == ASSET), None)
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str((asset or {}).get("digest") or "").lower())
        if not asset or not digest or not isinstance(asset.get("size"), int) or not asset.get("browser_download_url"):
            log.warning("release %s has no %s with a SHA-256 digest", tag, ASSET)
            return None
        # A release is named "v0.4.1 — what it brings"; the title is what follows the version.
        name = str(release.get("name") or "")
        title = re.sub(rf"^{re.escape(tag)}\s*(?:[—–:\-]\s*)?", "", name).strip() if name.startswith(tag) else ""
        url = str(release.get("html_url") or f"https://github.com/{REPO}/releases/tag/{tag}")
        return {"version": ".".join(map(str, version)), "title": title, "url": url,
                "asset": asset["browser_download_url"], "sha256": digest.group(1), "size": asset["size"]}

    def status(self) -> dict:
        """Return the newer release (if any) and how its install goes. A failure is in it once."""
        with self._lock:
            latest = self._latest and {k: self._latest[k] for k in ("version", "title", "url")}
            error, self._error = self._error, None
            return {"latest": latest, "phase": self._phase, "progress": round(self._progress, 3), "error": error}

    def busy(self) -> bool:
        """Whether an install is under way."""
        with self._lock:
            return self._phase != "idle"

    def install(self, recording: bool) -> dict:
        """Start installing the newer release in the background, and return the status."""
        if recording:
            raise UserError("録音中は更新できません。録音を停止してから更新してください")
        with self._lock:
            if self._latest is None:
                raise UserError(NONE_NEWER)
            if self._phase != "idle":
                raise UserError("更新はすでに始まっています")
            latest, self._phase, self._progress, self._error = dict(self._latest), "downloading", 0.0, None
            self._cancel.clear()
        threading.Thread(target=self._install, args=(latest,), name="update", daemon=True).start()
        return self.status()

    def cancel(self) -> dict:
        """Stop a download under way (the swap that follows it is too short to stop), and return the status."""
        with self._lock:
            if self._phase == "downloading":
                self._cancel.set()
        return self.status()

    def _set(self, **values) -> None:
        with self._lock:
            for key, value in values.items():
                setattr(self, "_" + key, value)

    def _install(self, latest: dict) -> None:
        exe, part, old = _paths()
        try:
            self._download(latest, part)
            with self._lock:  # A cancel that came after the last chunk still counts: from here on there is none.
                if self._cancel.is_set():
                    raise _Cancelled
                self._phase, self._progress = "installing", 1.0
            self._swap(exe, part, old)
        except _Cancelled:
            log.info("update cancelled")
            self._remove(part)
            self._set(phase="idle", progress=0.0)
            return
        except Exception as exc:  # noqa: BLE001  Whatever went wrong, the UI is told and the app goes on.
            log.exception("cannot update to %s", latest["version"])
            self._remove(part)
            self._set(phase="idle", progress=0.0, error=str(exc) if isinstance(exc, UserError) else UNKNOWN)
            return
        log.info("updated to %s: restarting", latest["version"])
        self._set(phase="restarting")
        self._on_ready()

    def _download(self, latest: dict, part: Path) -> None:
        """Download the exe to part, checking its size and digest."""
        size, digest, done = latest["size"], hashlib.sha256(), 0
        try:
            resp = urllib.request.urlopen(urllib.request.Request(latest["asset"], headers=HEADERS), timeout=30)
        except urllib.error.HTTPError as exc:  # GitHub answered, but not with the file
            raise UserError(REFUSED) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise UserError(OFFLINE) from exc
        with resp:
            try:
                f = open(part, "wb")
            except OSError as exc:
                raise UserError(UNWRITABLE) from exc
            with f:
                while done <= size:  # Reading past the size ends the loop: the file is then too long, and broken.
                    if self._cancel.is_set():
                        raise _Cancelled
                    try:
                        chunk = resp.read(CHUNK)
                    except (OSError, http.client.HTTPException) as exc:
                        raise UserError(OFFLINE) from exc
                    if not chunk:
                        break
                    try:
                        f.write(chunk)
                    except OSError as exc:
                        raise UserError(UNWRITABLE) from exc
                    digest.update(chunk)
                    done += len(chunk)
                    self._set(progress=min(1.0, done / size) if size else 1.0)
        if done != size or digest.hexdigest() != latest["sha256"]:
            raise UserError(BROKEN)

    @staticmethod
    def _swap(exe: Path, part: Path, old: Path) -> None:
        """Put the download in place of the running exe, which is set aside as .old (removed at the next start)."""
        try:
            os.replace(exe, old)
        except OSError as exc:
            raise UserError(UNWRITABLE) from exc
        try:
            os.replace(part, exe)
        except OSError as exc:
            try:
                os.replace(old, exe)
            except OSError:
                log.exception("cannot put %s back", exe.name)
            raise UserError(UNWRITABLE) from exc

    @staticmethod
    def _remove(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("cannot remove %s", path.name)
