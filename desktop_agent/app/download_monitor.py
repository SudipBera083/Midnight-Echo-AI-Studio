from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import shutil
import subprocess
import threading
import time
from typing import Any
import uuid
from PIL import Image, UnidentifiedImageError
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

logger = logging.getLogger("midnight_echo_desktop_agent.downloads")

SUPPORTED_DOWNLOAD_EXTS: frozenset[str] = frozenset({".mp3", ".wav", ".mp4", ".png", ".jpg", ".jpeg", ".webp"})
INCOMPLETE_SUFFIXES: frozenset[str] = frozenset({".crdownload", ".part", ".tmp", ".partial", ".download"})
IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
AV_EXTS: frozenset[str] = frozenset({".mp3", ".wav", ".mp4"})


def is_incomplete_download(path: Path) -> bool:
    """Return True if path looks like a browser temporary/incomplete download."""
    if path.suffix.lower() in INCOMPLETE_SUFFIXES:
        return True
    name_lower = path.name.lower()
    return any(name_lower.endswith(ext) for ext in INCOMPLETE_SUFFIXES)


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def non_overwriting_path(directory: Path, filename: str) -> Path:
    """Return a destination path inside `directory` that never overwrites an existing file."""
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename or "download.bin").name
    candidate = directory / safe_name
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    return directory / f"{stem}_{uuid.uuid4().hex[:8]}{suffix}"


class DuplicateDownloadTracker:
    """Tracks SHA-256 hashes of downloaded files to detect duplicate downloads."""

    def __init__(self) -> None:
        self._seen: dict[str, str] = {}

    def register(self, file_path: Path) -> dict[str, Any]:
        digest = compute_file_sha256(file_path)
        prev = self._seen.get(digest)
        is_dup = prev is not None
        if not is_dup:
            self._seen[digest] = str(file_path.resolve())
        return {"sha256": digest, "is_duplicate": is_dup, "original_path": prev}


def wait_until_stable(
    file_path: Path,
    *,
    stability_wait_seconds: float = 0.5,
    stability_checks: int = 2,
    timeout_seconds: float = 30.0,
) -> bool:
    """Wait until `file_path` exists, is non-empty, and its size stops changing."""
    deadline = time.monotonic() + timeout_seconds
    last_size = -1
    stable_count = 0

    while time.monotonic() < deadline:
        if is_incomplete_download(file_path) or not file_path.is_file():
            stable_count = 0
            last_size = -1
            time.sleep(stability_wait_seconds)
            continue
        size = file_path.stat().st_size
        if size > 0 and size == last_size:
            stable_count += 1
            if stable_count >= stability_checks:
                return True
        else:
            stable_count = 0
            last_size = size
        time.sleep(stability_wait_seconds)
    return False


def _validate_basic_header(file_path: Path, ext: str) -> None:
    head = file_path.read_bytes()[:32]
    if not head:
        raise ValueError("Downloaded file is empty (0 bytes).")
    if ext == ".wav":
        if not (head[:4] == b"RIFF" and head[8:12] == b"WAVE"):
            raise ValueError("Invalid WAV header (expected RIFF/WAVE).")
    elif ext == ".mp3":
        is_id3 = head[:3] == b"ID3"
        is_sync = len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0
        if not (is_id3 or is_sync):
            raise ValueError("Invalid MP3 header (expected ID3 tag or MPEG frame sync).")
    elif ext == ".mp4":
        if b"ftyp" not in head[:16]:
            raise ValueError("Invalid MP4 header (expected ftyp box).")


def probe_media_with_ffprobe(file_path: Path) -> dict[str, Any] | None:
    """Run ffprobe when available on PATH; returns None if ffprobe is not installed."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None
    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        raise ValueError(f"ffprobe failed to parse '{file_path.name}'.")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    if not streams:
        raise ValueError(f"ffprobe found no media streams in '{file_path.name}'.")
    return {
        "duration_seconds": float((data.get("format") or {}).get("duration") or 0.0),
        "stream_types": [s.get("codec_type") for s in streams],
    }


def validate_downloaded_file(file_path: Path) -> dict[str, Any]:
    """Validate extension, completeness, basic structure, Pillow (images), and FFprobe (A/V)."""
    if is_incomplete_download(file_path):
        raise ValueError(f"File '{file_path.name}' is an incomplete download.")
    if not file_path.is_file():
        raise ValueError(f"File does not exist: {file_path}")
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_DOWNLOAD_EXTS:
        raise ValueError(f"Unsupported download extension '{ext}'.")
    size_bytes = file_path.stat().st_size
    if size_bytes <= 0:
        raise ValueError("Downloaded file is empty (0 bytes).")

    result: dict[str, Any] = {
        "file_path": str(file_path.resolve()),
        "extension": ext,
        "size_bytes": size_bytes,
    }
    if ext in IMAGE_EXTS:
        try:
            with Image.open(file_path) as img:
                img.verify()
            with Image.open(file_path) as img2:
                result["width"], result["height"] = img2.size
        except (UnidentifiedImageError, OSError) as exc:
            raise ValueError(f"Invalid image file '{file_path.name}': {exc}") from exc
    elif ext in AV_EXTS:
        _validate_basic_header(file_path, ext)
        probed = probe_media_with_ffprobe(file_path)
        if probed is not None:
            result["ffprobe"] = probed

    return result


class _DownloadEventHandler(FileSystemEventHandler):
    def __init__(self, monitor: "DownloadMonitor") -> None:
        self._monitor = monitor

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._monitor._notify_candidate(Path(str(event.src_path)))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._monitor._notify_candidate(Path(str(event.dest_path)))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._monitor._notify_candidate(Path(str(event.src_path)))


class DownloadMonitor:
    """Watchdog-based monitor for completed, validated downloads in a dedicated directory."""

    def __init__(
        self,
        download_dir: Path,
        *,
        stability_wait_seconds: float = 0.5,
        stability_checks: int = 2,
    ) -> None:
        self.download_dir = download_dir
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.stability_wait_seconds = stability_wait_seconds
        self.stability_checks = stability_checks
        self._observer: Observer | None = None
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._candidates: list[Path] = []

    def _notify_candidate(self, path: Path) -> None:
        if is_incomplete_download(path):
            return
        if path.suffix.lower() not in SUPPORTED_DOWNLOAD_EXTS:
            return
        with self._lock:
            if path not in self._candidates:
                self._candidates.append(path)
        self._event.set()

    def start(self) -> None:
        if self._observer is not None:
            return
        handler = _DownloadEventHandler(self)
        obs = Observer()
        obs.schedule(handler, str(self.download_dir), recursive=False)
        obs.start()
        self._observer = obs

    def stop(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=5.0)
            self._observer = None

    def wait_for_download(self, *, timeout_seconds: float = 15.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            with self._lock:
                candidates = list(self._candidates)
                self._candidates.clear()
                self._event.clear()

            for cand in candidates:
                rem = max(0.5, deadline - time.monotonic())
                if wait_until_stable(
                    cand,
                    stability_wait_seconds=self.stability_wait_seconds,
                    stability_checks=self.stability_checks,
                    timeout_seconds=rem,
                ):
                    return validate_downloaded_file(cand)
            self._event.wait(timeout=min(0.5, max(0.1, deadline - time.monotonic())))
        return None
