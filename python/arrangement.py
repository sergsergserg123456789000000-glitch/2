"""Linear arrangement model, stereo playback and portable .wham projects."""

import base64
import io
import json
import math
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from media import AUDIO_EXTS, MIDI_EXTS, classify_sample, parse_midi, pcm_wave, read_audio, stereo_at, wave_bytes, write_wave

try:
    import sounddevice as sd
except (ImportError, OSError):
    sd = None

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "stock-kit"
RATE = 44100
MAX_TIME = 900


def read_json(path):
    with open(path, encoding="utf-8") as source:
        return json.load(source)


STUDIO = read_json(PACK / "studio.json")
KIT = read_json(PACK / "kit.json")
TRACKS, GROUPS = STUDIO["tracks"], STUDIO["groups"]
DEMOS = [STUDIO["featured"]["title"], *(demo["name"] for demo in KIT["demos"])]


@dataclass(eq=False)
class Asset:
    id: str
    name: str
    group: str
    format: str
    color: str
    data: np.ndarray
    factory: bool = False

    @property
    def duration(self):
        return len(self.data) / RATE


def clamp(n, low, high):
    return max(low, min(high, n))


def project_end(project):
    return max((clip["start"] + clip["length"] for clip in project["clips"]), default=0.0)


def blank_project(name="Untitled Mix", demo=False):
    return {"title": name, "clips": [], "master": 0.76,
            "mix": [{"gain": t["gain"] if demo else 1, "pan": 0, "mute": False, "solo": False} for t in TRACKS]}


def new_clip(asset, track, start):
    start = clamp(start, 0, MAX_TIME - 0.05)
    return {"id": uuid.uuid4().hex, "sample": asset.id, "track": track, "start": start,
            "offset": 0, "length": min(asset.duration, MAX_TIME - start)}


GROUP_COLORS = {g["id"]: g["color"] for g in GROUPS}


@lru_cache(maxsize=1)
def builtin_bank():
    """The 150 recorded instrument samples that ship with the program (stock-kit/samples.pcm).

    They are mono 22.05 kHz int16, packed in one file with an index in samples.json; reading them
    needs only the standard library. Source: CC0 libraries (VSCO 2 CE, VCSL, TR-808, Freesound)."""
    pack = read_json(PACK / "samples.json")
    rate = int(pack.get("rate", 22050))
    colour = next((g["color"] for g in GROUPS if g["id"] == "imports"), "#f1cf6d")
    # The pack ships as base64 text (stock-kit/samples.base64.json) so it survives every transfer;
    # a plain samples.pcm is used when present.
    raw = None
    try:
        raw = base64.b64decode("".join(read_json(PACK / "samples.base64.json")))
    except (OSError, ValueError):
        try:
            raw = (PACK / "samples.pcm").read_bytes()
        except OSError:
            return {}
    assets = {}
    for item in pack["samples"]:
        pcm = np.frombuffer(raw, dtype="<i2", count=item["bytes"] // 2, offset=item["offset"])
        mono = pcm.astype(np.float32) / 32768.0
        stereo = np.repeat(mono[:, None], 2, axis=1)
        data = stereo_at(stereo, rate, RATE)
        group = item["group"] if item["group"] in GROUP_COLORS else "imports"
        assets[item["id"]] = Asset(item["id"], item["name"][:40], group, "WAV", GROUP_COLORS.get(group, colour), data, True)
    return assets


@lru_cache(maxsize=1)
def factory_bank():
    encoded = read_json(PACK / "encoded.json")
    assets = {}
    for key, name, group, color in STUDIO["samples"]:
        b64 = "".join(encoded[key + ".wav"])
        data, rate = pcm_wave(io.BytesIO(base64.b64decode(b64)))
        sample = Asset("stock:" + key, name, group, "WAV", color, stereo_at(data, rate, RATE), True)
        assets[sample.id] = sample
    assets.update(builtin_bank())
    return assets


def silence(seconds):
    return np.zeros((max(1, round(RATE * seconds)), 2), dtype=np.float32)


def mix_hit(out, source, time_at, gain, semitones=0, limit=math.inf):
    start = round(time_at * RATE)
    ratio = 2 ** (semitones / 12)
    n = min(len(out) - start, int(len(source) / ratio))
    if math.isfinite(limit):
        n = min(n, round(limit * RATE))
    if n <= 0:
        return
    pos = np.arange(n) * ratio
    frames = pos.astype(np.int64)
    following = np.minimum(frames + 1, len(source) - 1)
    fraction = (pos - frames)[:, None]
    fade = np.minimum(1.0, (n - np.arange(n)) / 96.0)[:, None]
    out[start:start + n] += (source[frames] + (source[following] - source[frames]) * fraction) * gain * fade


def tame(data):
    peak = np.max(np.abs(data))
    if peak > 1:
        data /= peak
    return data


def demo_project(index=0):
    index = int(clamp(index, 0, len(DEMOS) - 1))
    assets = dict(factory_bank())
    project = blank_project(DEMOS[index], True)

    def add(track, part, name, data, times):
        key = f"demo:{index}:{track}:{part}"
        sample = Asset(key, name, "", "WAV", TRACKS[track]["color"], tame(data))
        assets[key] = sample
        for n, start in enumerate(times):
            project["clips"].append({"id": f"{key}:{n}", "track": track, "sample": key, "start": start,
                                     "length": sample.duration, "offset": 0})

    if not index:
        song = STUDIO["featured"]
        step = 15 / song["bpm"]
        for track, lane in enumerate(song["lanes"]):
            for n, part in enumerate(lane):
                data = silence(part["bars"] * 16 * step)
                for key, hits, gain in part["hits"]:
                    for hit in hits.split():
                        pair = hit.split(":")
                        mix_hit(data, assets["stock:" + key].data, int(pair[0]) * step, gain, int(pair[1]) if len(pair) > 1 else 0)
                add(track, n, part["name"], data, [b * 16 * step for b in part["at"]])
    else:
        song = KIT["demos"][index - 1]
        step = 15 / song["bpm"]
        for track, spec in enumerate(song["tracks"][:14]):
            asset = assets["stock:" + spec["id"]]
            project["mix"][track].update(gain=spec["volume"], pan=spec["pan"])
            for s in range(0, len(spec["steps"]), 32):
                hits = spec["steps"][s:s + 32]
                if "x" not in hits:
                    continue
                data = silence(len(hits) * step)
                for i, hit in enumerate(hits):
                    if hit == "x":
                        ch = spec["notes"][s + i]
                        pitch = ord(ch) - 64 if "A" <= ch <= "X" else 96 - ord(ch) if "a" <= ch <= "x" else 0
                        mix_hit(data, asset.data, i * step, 0.9, pitch + spec["pitch"])
                add(track, s, asset.name, data, [s * step])
        for track, side in [(14, "L"), (15, "R")]:
            add(track, 0, "Stereo Wash " + side, assets["stock:pad_fifth"].data, [0, 64 * step, 128 * step, 192 * step])
        project["master"] = song["master"]
    return project, assets


def drum_sample(note):
    if note <= 36:
        return "kick"
    if note in (37, 38, 40):
        return "snare"
    if note == 39:
        return "clap"
    if note in (42, 44):
        return "hat_closed"
    if note == 46:
        return "hat_open"
    if note in (49, 51, 52, 55, 57, 59):
        return "crash"
    return "tom"


def render_midi(path):
    seconds, parts = parse_midi(path)
    end = max(seconds(tick + length) for p in parts for tick, _, length in p["notes"])
    if end > 300:
        raise ValueError("This MIDI file is longer than five minutes.")
    out = silence(max(0.2, end + 0.15))
    assets = factory_bank()
    for part in parts:
        for tick, note, length in part["notes"]:
            drum = part["drum"]
            key = drum_sample(note) if drum else "bass" if note < 50 else "lead"
            pitch = 0 if drum else note - (45 if key == "bass" else 69)
            start = seconds(tick)
            mix_hit(out, assets["stock:" + key].data, start, 0.52 if drum else 0.34,
                    pitch, math.inf if drum else max(0.045, seconds(tick + length) - start))
    return tame(out)


def import_sample(path):
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in AUDIO_EXTS:
        raise ValueError("Choose WAV, MP3 or MIDI audio.")
    if path.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("The sample is larger than 128 MB.")
    midi = ext in MIDI_EXTS
    data = render_midi(path) if midi else read_audio(path, RATE)
    if not len(data) or len(data) > MAX_TIME * RATE:
        raise ValueError("Unsupported sample length.")
    cat = classify_sample(os.fspath(path))
    group = ("drums" if cat in {"kick", "snare", "clap", "hat", "perc"} else "bass" if cat == "bass" else
             "keys" if cat == "chord" else "synth" if cat in {"lead", "pad", "pluck"} else
             "fx" if cat in {"fx", "vox"} else "imports")
    color = next(g["color"] for g in GROUPS if g["id"] == group)
    return Asset(uuid.uuid4().hex, path.stem, group, "MIDI" if midi else ext[1:].upper(), color, data)


def channel_gains(track, mix, solo):
    gain = 0.0 if mix["mute"] or (solo and not mix["solo"]) else mix["gain"]
    if track == 14:
        return [gain, 0.0]
    if track == 15:
        return [0.0, gain]
    return [gain * (1 - max(0.0, mix["pan"])), gain * (1 + min(0.0, mix["pan"]))]


class MixPlan:
    def __init__(self, project, assets):
        self.parts = []
        self.end = math.ceil(project_end(project) * RATE)
        self.master = project["master"]
        solo = any(track["solo"] for track in project["mix"])
        for clip in sorted(project["clips"], key=lambda c: c["start"]):
            asset = assets.get(clip["sample"])
            if asset is None:
                continue
            gain = channel_gains(clip["track"], project["mix"][clip["track"]], solo)
            if not any(gain):
                continue
            start, offset = round(clip["start"] * RATE), round(clip["offset"] * RATE)
            count = min(len(asset.data) - offset, round(clip["length"] * RATE))
            if count > 0:
                self.parts.append((start, start + count, offset, asset.data, np.asarray(gain, dtype=np.float32)))

    def block(self, first, frames):
        result = np.zeros((frames, 2), dtype=np.float32)
        until = first + frames
        for start, end, offset, data, gain in self.parts:
            if start >= until:
                break
            if end <= first:
                continue
            left, right = max(start, first), min(end, until)
            result[left - first:right - first] += data[offset + left - start:offset + right - start] * gain
        result *= self.master
        np.clip(result, -1, 1, out=result)
        mask = np.abs(result) > 0.83
        values = result[mask]
        result[mask] = np.sign(values) * (0.83 + 0.17 * np.tanh((np.abs(values) - 0.83) / 0.17))
        return result


class Player:
    """Playback of the arrangement. Three backends are tried in order:
    sounddevice (PortAudio), miniaudio, and SDL through pygame.mixer."""

    CHUNK = 0.25  # seconds rendered ahead by the SDL fallback

    def __init__(self, project, assets):
        self.lock = threading.RLock()
        self.plan = MixPlan(project, assets)
        self.frame = 0
        self.playing = False
        self.loop = False
        self.preview = None
        self._preview_clip_id = None
        self.take = None
        self.take_frames = 0
        self.levels = (0.0, 0.0)
        self.silent_clock = time.monotonic()
        self.backend = ""
        self.device = ""
        self.error = ""
        self.stream = None
        self._ma_device = None
        self._sdl = None

    # ---- backends ----

    def open(self, device=None):
        for name, opener in (("PortAudio", self._open_portaudio), ("SDL", self._open_sdl),
                             ("miniaudio", self._open_miniaudio)):
            try:
                opener(device)
                self.backend = name
                return True
            except Exception as exc:
                self.error = (self.error + " | " if self.error else "") + f"{name}: {exc}"
        return False

    def _await_audio(self, calls, minimum=2, timeout=1.2):
        """A device that never asks for samples is not a device: reject it and try the next backend."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and calls["n"] < minimum:
            time.sleep(0.01)
        if calls["n"] < minimum:
            raise RuntimeError("the device opened but produced no audio")

    def _open_portaudio(self, device):
        if sd is None:
            raise RuntimeError("no PortAudio library")
        calls = {"n": 0}

        def cb(outdata, frames, when, status):
            calls["n"] += 1
            self.callback(outdata, frames, when, status)

        self.stream = sd.OutputStream(samplerate=RATE, channels=2, dtype="float32", blocksize=512,
                                      callback=cb, device=device)
        self.stream.start()
        self._await_audio(calls, minimum=1, timeout=1.0)
        self.device = str(sd.query_devices(device, "output").get("name", ""))[:28]

    def _open_miniaudio(self, _device):
        import miniaudio

        calls = {"n": 0}

        def generator():
            frames = 1024
            while True:
                out = np.zeros((frames, 2), dtype=np.float32)
                calls["n"] += 1
                self.callback(out, frames, None, None)
                frames = yield out
                frames = int(frames or 1024)

        stream = generator()
        next(stream)  # miniaudio expects a running generator
        self._ma_device = miniaudio.PlaybackDevice(output_format=miniaudio.SampleFormat.FLOAT32,
                                                   nchannels=2, sample_rate=RATE)
        try:
            self._ma_device.start(stream)
            if "null" in str(getattr(self._ma_device, "backend", "")).lower():
                raise RuntimeError("no output device")
            self._await_audio(calls)
        except Exception:
            self._ma_device.close()
            self._ma_device = None
            raise
        self.device = "miniaudio"

    def _open_sdl(self, _device):
        import pygame as pg
        import pygame.mixer as mixer

        if not mixer.get_init():
            mixer.pre_init(frequency=RATE, size=-16, channels=2, buffer=1024)
            mixer.init(frequency=RATE, size=-16, channels=2)
        rate = mixer.get_init()[0] if mixer.get_init() else 0
        if abs(rate - RATE) > 1:
            raise RuntimeError(f"SDL wants {rate} Hz")
        if mixer.get_num_channels() < 2:
            mixer.set_num_channels(2)
        probe = mixer.Sound(buffer=bytes(8))  # silent probe: a dead device refuses to play
        channel = probe.play()
        if channel is None:
            raise RuntimeError("SDL mixer cannot play")
        channel.stop()
        self._sdl = {"mixer": mixer, "channel": None, "preview_channel": mixer.Channel(1),
                     "preview_asset": None, "next": 0,
                     "start_frame": 0, "start_at": time.monotonic()}
        self.device = "SDL"

    def _mix_block(self, first, frames):
        """Render one chunk of the mix and keep a copy when the master is being recorded."""
        blocks = [self.plan.block(i, min(8192, first + frames - i)) for i in range(first, first + frames, 8192)]
        mix = np.concatenate(blocks) if blocks else np.zeros((0, 2), dtype=np.float32)
        if self.take is not None and self.take_frames < RATE * 120:
            self.take.append(mix[:RATE * 120 - self.take_frames].copy())
            self.take_frames += len(mix)
        return mix

    @staticmethod
    def _to_sound(_mixer, mix):
        import pygame.sndarray

        pcm = np.clip(np.rint(mix * 32768.0), -32768, 32767).astype("<i2")
        return pygame.sndarray.make_sound(np.ascontiguousarray(pcm))

    def _sdl_feed(self):
        s = self._sdl
        if s is None or not self.playing:
            return
        channel = s["channel"]
        idle = channel is None or (not channel.get_busy() and channel.get_queue() is None)
        if idle:
            if self.frame >= self.plan.end:
                return
            s["next"] = self.frame
        while s["next"] < self.plan.end and (s["channel"] is None or s["channel"].get_queue() is None):
            frames = min(int(RATE * self.CHUNK), self.plan.end - s["next"])
            mix = self._mix_block(s["next"], frames)
            sound = self._to_sound(s["mixer"], mix)
            peak = np.max(np.abs(mix), axis=0) if len(mix) else np.zeros(2)
            self.levels = tuple(max(float(peak[c]), self.levels[c] * 0.85) for c in (0, 1))
            if s["channel"] is not None and s["channel"].get_busy():
                s["channel"].queue(sound)
            else:
                # Keep the arrangement and the audition on separate SDL channels.
                s["channel"] = s["mixer"].Channel(0)
                s["channel"].play(sound)
                s["start_frame"] = s["next"]
                s["start_at"] = time.monotonic()
            s["next"] += frames

    # ---- transport ----

    def update(self, project, assets):
        plan = MixPlan(project, assets)
        with self.lock:
            self.plan = plan
            if plan.end == 0:
                self.frame, self.playing = 0, False
            if self.backend == "SDL":
                self._restart_sdl()

    def seek(self, seconds):
        with self.lock:
            self.frame = round(clamp(seconds, 0, MAX_TIME) * RATE)
            if self.frame >= self.plan.end:
                self.playing = False
            self._restart_sdl()

    def toggle(self):
        with self.lock:
            if self.plan.end == 0:
                return
            if not self.playing and self.frame >= self.plan.end:
                self.frame = 0
            self.playing = not self.playing
            self._restart_sdl()

    def stop(self):
        with self.lock:
            self.playing, self.frame = False, 0
            self.stop_preview()
            self._restart_sdl()

    def _restart_sdl(self):
        s = self._sdl
        if s is None:
            return
        if s["channel"] is not None:
            s["channel"].stop()
            s["channel"] = None
        if self.playing:
            s["next"] = self.frame
            s["start_frame"] = self.frame
            s["start_at"] = time.monotonic()
            self._sdl_feed()

    @property
    def preview_asset(self):
        if self._sdl is not None:
            return self._sdl["preview_asset"] if self._sdl["preview_channel"].get_busy() else None
        preview = self.preview
        return preview[0] if preview is not None else None

    def stop_preview(self):
        with self.lock:
            if self._sdl is not None:
                self._sdl["preview_channel"].stop()
                self._sdl["preview_asset"] = None
            self.preview = self._preview_clip_id = None

    def audition(self, asset, offset=0, length=None, gain=0.76, *, clip_id=None):
        """Toggle the same preview or switch to a new one. Return True if one started."""
        length = asset.duration - offset if length is None else length
        with self.lock:
            current = self.preview_asset
            if current is not None and current.id == asset.id and self._preview_clip_id == clip_id:
                self.stop_preview()
                return False
            start = round(offset * RATE)
            end = min(len(asset.data), start + max(1, round(length * RATE)))
            if self._sdl is not None:
                sound = self._to_sound(self._sdl["mixer"], asset.data[start:end] * (0.58 * gain))
                self._sdl["preview_channel"].play(sound)
                self._sdl["preview_asset"] = asset
            else:
                self.preview = (asset, start, end, gain)
            self._preview_clip_id = clip_id
            return True

    # ---- recording the master output ----

    def start_capture(self):
        with self.lock:
            self.take, self.take_frames = [], 0
            if self.backend == "SDL":  # restart the chunk feed so the take starts exactly here
                self._restart_sdl()

    def finish_capture(self):
        with self.lock:
            blocks, self.take = self.take, None
        return np.concatenate(blocks, axis=0) if blocks else None

    def callback(self, outdata, frames, _time, _status):
        with self.lock:
            outdata.fill(0)
            filled = 0
            while self.playing and filled < frames:
                count = min(frames - filled, self.plan.end - self.frame)
                if count > 0:
                    outdata[filled:filled + count] = self.plan.block(self.frame, count)
                    self.frame += count
                    filled += count
                if self.frame >= self.plan.end:
                    if self.loop and self.plan.end > 0:
                        self.frame = 0
                    else:
                        self.playing = False
            if self.preview:
                asset, frame, end, gain = self.preview
                count = min(frames, max(0, end - frame))
                outdata[:count] += asset.data[frame:frame + count] * (0.58 * gain)
                self.preview = None if frame + count >= end else (asset, frame + count, end, gain)
            np.clip(outdata, -1, 1, out=outdata)
            if self.take is not None and self.take_frames < RATE * 120:
                left = min(frames, RATE * 120 - self.take_frames)
                self.take.append(outdata[:left].copy())
                self.take_frames += left
            peak = np.max(np.abs(outdata), axis=0) if frames else (0.0, 0.0)
            self.levels = tuple(max(float(peak[c]), self.levels[c] * 0.85) for c in (0, 1))

    def tick(self):
        if self.backend == "SDL":
            self._sdl_tick()
        elif self.stream is None and self._ma_device is None:
            now = time.monotonic()
            frames = max(1, min(4410, round((now - self.silent_clock) * RATE)))
            self.silent_clock = now
            if self.playing or self.preview:
                self.callback(np.empty((frames, 2), dtype=np.float32), frames, None, None)
            else:
                self.levels = (0.0, 0.0)

    def _sdl_tick(self):
        s = self._sdl
        if s is None:
            return
        if self.playing:
            if self.frame >= self.plan.end:
                if self.loop and self.plan.end:
                    self.frame = 0
                else:
                    self.playing = False
                    self.frame = self.plan.end
                    self.levels = (0.0, 0.0)
                    if s["channel"] is not None:
                        s["channel"].stop()
                    return
            self.frame = min(self.plan.end, s["start_frame"] + round((time.monotonic() - s["start_at"]) * RATE))
            self._sdl_feed()
        else:
            self.levels = tuple(v * 0.9 for v in self.levels)

    def close(self):
        self.stop_preview()
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        if self._ma_device is not None:
            self._ma_device.close()
            self._ma_device = None
        if self._sdl is not None:
            if self._sdl["channel"] is not None:
                self._sdl["channel"].stop()
            self._sdl = None

def save_project(path, project, assets):
    used = {clip["sample"] for clip in project["clips"]}
    items = []
    for asset in assets.values():
        if asset.factory or (asset.id not in used and not asset.group):
            continue
        items.append({"id": asset.id, "name": asset.name, "group": asset.group, "format": asset.format,
                      "color": asset.color, "wav": base64.b64encode(wave_bytes(asset.data, RATE)).decode("ascii")})
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as target:
        tmp = target.name
        try:
            json.dump({"format": "wham-arrangement", "version": 1, "project": project, "samples": items}, target,
                      ensure_ascii=True, separators=(",", ":"), allow_nan=False)
            target.close()
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def load_project(path):
    if Path(path).stat().st_size > 350 * 1024 * 1024:
        raise ValueError("Project file is too large.")
    doc = read_json(path)
    if not isinstance(doc, dict) or doc.get("format") != "wham-arrangement" or doc.get("version") != 1:
        raise ValueError("Choose a Wham! project file (.wham).")
    saved = doc["project"]
    assets = dict(factory_bank())
    for record in doc["samples"]:
        key = record["id"]
        if not isinstance(key, str) or not key or key in assets:
            raise ValueError("Invalid sample in the project.")
        data, rate = pcm_wave(io.BytesIO(base64.b64decode(record["wav"], validate=True)))
        color = record.get("color", "#f1cf6d")
        if not isinstance(color, str) or len(color) != 7 or color[0] != "#" or any(c not in "0123456789abcdefABCDEF" for c in color[1:]):
            color = "#f1cf6d"
        assets[key] = Asset(key, str(record.get("name") or "Sample")[:96], str(record.get("group", ""))[:20],
                            str(record.get("format") or "WAV")[:8], color, stereo_at(data, rate, RATE))
    project = blank_project(str(saved.get("title") or "Untitled Mix")[:96])

    def number(value, default):
        return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else default

    project["master"] = clamp(number(saved.get("master"), 0.76), 0, 1)
    for i, mix in enumerate(saved.get("mix", [])[:16]):
        project["mix"][i] = {"gain": clamp(number(mix.get("gain"), 1), 0, 1.5),
                             "pan": clamp(number(mix.get("pan"), 0), -1, 1),
                             "mute": bool(mix.get("mute")), "solo": bool(mix.get("solo"))}
    ids = set()
    for clip in saved["clips"]:
        key, sample, track = clip["id"], clip["sample"], clip["track"]
        start, offset, length = [number(clip.get(k), -1) for k in ("start", "offset", "length")]
        if (not isinstance(key, str) or not key or key in ids or sample not in assets or type(track) is not int
                or not 0 <= track < 16 or start < 0 or offset < 0 or length <= 0 or start + length > MAX_TIME + 0.01
                or offset >= assets[sample].duration or offset + length > assets[sample].duration + 0.003):
            raise ValueError("Invalid timeline clip in the project.")
        ids.add(key)
        project["clips"].append({"id": key, "sample": sample, "track": track, "start": start, "offset": offset,
                                 "length": min(length, assets[sample].duration - offset, MAX_TIME - start)})
    return project, assets


def export_mix(path, project, assets):
    plan = MixPlan(project, assets)
    if not plan.end:
        raise ValueError("The arrangement is empty.")
    write_wave(os.fspath(path), RATE, (plan.block(i, min(16384, plan.end - i)) for i in range(0, plan.end, 16384)))