"""Open sample library for Wham! The Music Box.

Every file comes from a public repository under CC0 1.0 (public domain): free for any use,
including commercial, no attribution required. Files are downloaded one by one straight from
the repository ("raw" URLs), so the download can be paused, resumed and shows real progress.

    VSCO 2 CE   github.com/sgossner/VSCO-2-CE    orchestra: strings, brass, woodwinds, keys, percussion
    VCSL        github.com/sgossner/VCSL         pianos, harpsichords, harps, guitars, sax, world percussion
    TR-808      github.com/tidalcycles/sounds-tr808-fischer   the classic drum machine
    GHOST SFX   github.com/kurbaitaev/ghost-editor/library/sfx  vocals (ooh, huh, wow...), piano, violin

Sources are described in python/samples_catalog.json so new packs can be added without code.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from media import read_audio
import i18n

RAW = {
    "vsco": "https://raw.githubusercontent.com/sgossner/VSCO-2-CE/master/",
    "vcsl": "https://raw.githubusercontent.com/sgossner/VCSL/master/",
    "tr808": "https://raw.githubusercontent.com/tidalcycles/sounds-tr808-fischer/main/",
    "ghost": "https://raw.githubusercontent.com/kurbaitaev/ghost-editor/main/",
}
CATALOG = Path(__file__).with_name("samples_catalog.json")
USER_AGENT = "Wham-MusicBox/1.0 (open sample library downloader)"


def library_dir():
    return i18n.settings_dir().parent / "Wham! Samples"


def catalog():
    """The list of downloadable files: [{"id", "source", "path", "size", "name", "group", "family"}]."""
    try:
        data = json.loads(CATALOG.read_text(encoding="utf-8"))
        return data.get("files", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []


def file_url(entry):
    return RAW[entry["source"]] + urllib.parse.quote(entry["path"])


def file_path(entry):
    return library_dir() / f"{entry['id']}.wav"


def needed(entries=None):
    """Catalogue entries that are not on disk yet."""
    return [e for e in (entries if entries is not None else catalog()) if not file_path(e).exists()]


def total_bytes(entries):
    return sum(int(e.get("size", 0)) for e in entries)


def human_size(num_bytes):
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


class Downloader:
    """Downloads catalogue files in a background thread.

    progress_cb(done, total, bytes_done, bytes_total, current_name) is called from the worker
    thread; the UI polls it. stop() cancels between files; an interrupted download resumes on
    the next start because finished files stay on disk.
    """

    def __init__(self, entries, progress_cb=None, done_cb=None):
        self.entries = list(entries)
        self.progress_cb = progress_cb or (lambda *a: None)
        self.done_cb = done_cb or (lambda ok, message: None)
        self._stop = threading.Event()
        self.thread = None
        self.lock = threading.Lock()
        self.state = {"done": 0, "total": len(self.entries), "bytes": 0, "bytes_total": total_bytes(self.entries),
                      "current": "", "error": "", "finished": False, "ok": False}

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name="wham-sample-download")
        self.thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _publish(self, **patch):
        with self.lock:
            self.state.update(patch)
        with self.lock:
            snapshot = dict(self.state)
        self.progress_cb(snapshot["done"], snapshot["total"], snapshot["bytes"], snapshot["bytes_total"],
                         snapshot["current"])

    def _download(self, entry, target):
        """Stream one file to disk; partial downloads use a .part file and are never mistaken for done."""
        request = urllib.request.Request(file_url(entry), headers={"User-Agent": USER_AGENT})
        part = target.with_suffix(".part")
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=60) as response, open(part, "wb") as out:
                    while not self._stop.is_set():
                        chunk = response.read(64 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        with self.lock:
                            self.state["bytes"] += len(chunk)
                        self._publish()
                if self._stop.is_set():
                    part.unlink(missing_ok=True)
                    return False
                os.replace(part, target)
                return True
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt == 2 or self._stop.is_set():
                    part.unlink(missing_ok=True)
                    raise RuntimeError(f"{entry['name']}: {exc}") from exc
                time.sleep(1.5 * (attempt + 1))
        return False

    def _run(self):
        ok = True
        message = ""
        try:
            library_dir().mkdir(parents=True, exist_ok=True)
            for index, entry in enumerate(self.entries):
                if self._stop.is_set():
                    ok, message = False, "stopped"
                    break
                target = file_path(entry)
                self._publish(current=entry["name"], done=index)
                if target.exists():
                    with self.lock:
                        self.state["bytes"] += int(entry.get("size", 0))
                    continue
                self._download(entry, target)
            else:
                self._publish(current="", done=len(self.entries))
        except Exception as exc:
            ok, message = False, str(exc)
        if ok and not self._stop.is_set():
            message = "done"
        with self.lock:
            self.state.update(finished=True, ok=ok, error=message, current="")
        self._publish()
        self.done_cb(ok, message)


def scan_library_files(folder):
    """Import every audio file under `folder` (WAV, MP3, MID, MIDI); sorted for a stable order."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in
             (".wav", ".mp3", ".mid", ".midi", ".kar", ".rmi", ".flac", ".ogg", ".aif", ".aiff")]
    return sorted(found, key=lambda p: str(p).lower())


class Importer:
    """Decodes audio files in a background thread so the desk never freezes on big imports.

    work(items) gets [(path, Asset) ...] in small batches through batch_cb; finished_cb(ok, message)
    runs once at the end. The decoded stereo data is produced by media.read_audio (numpy) which
    releases the GIL, so the UI stays responsive.
    """

    def __init__(self, paths, batch_cb=None, finished_cb=None, rate=44100, classify=None):
        self.paths = list(paths)
        self.batch_cb = batch_cb or (lambda items: None)
        self.finished_cb = finished_cb or (lambda ok, message: None)
        self.rate = rate
        self.classify = classify
        self._stop = threading.Event()
        self.thread = None
        self.lock = threading.Lock()
        self.state = {"done": 0, "total": len(self.paths), "current": "", "loaded": 0, "failed": 0,
                      "finished": False, "error": ""}
        self._pending = []

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name="wham-sample-import")
        self.thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _publish(self, **patch):
        with self.lock:
            self.state.update(patch)

    def _run(self):
        from arrangement import Asset  # local import: arrangement imports media, which imports numpy

        ok, message = True, ""
        try:
            batch = []
            for index, path in enumerate(self.paths):
                if self._stop.is_set():
                    ok, message = False, "stopped"
                    break
                name = Path(path).stem
                self._publish(current=name, done=index)
                try:
                    data = read_audio(path, self.rate)
                    if len(data) > 900 * self.rate:
                        raise ValueError("longer than 15 minutes")
                    group = self.classify(str(path)) if self.classify else "imports"
                    batch.append((path, Asset(_stable_id(path), name[:48], group, "WAV", "", data)))
                except Exception as exc:
                    with self.lock:
                        self.state["failed"] += 1
                    message = f"{name}: {exc}"
                if len(batch) >= 8:
                    self.batch_cb(batch)
                    batch = []
            if batch:
                self.batch_cb(batch)
            self._publish(done=len(self.paths), current="")
        except Exception as exc:
            ok, message = False, str(exc)
        with self.lock:
            self.state.update(finished=True, error="" if ok else message)
        self.finished_cb(ok, message)


def _stable_id(path):
    import hashlib

    return "lib:" + hashlib.sha1(str(Path(path).resolve()).encode("utf-8")).hexdigest()[:16]


def classify_group(path):
    """Instrument group of a library file, by its folder/name (same keywords as the browser)."""
    return i18n_classify(path)


def i18n_classify(path):
    try:
        from arrangement import classify_for_group

        return classify_for_group(path)
    except Exception:
        return "imports"
