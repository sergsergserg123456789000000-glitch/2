"""MIDI, PCM and sample-library helpers for the arrangement desk."""

import io
import json
import os
import re
import struct
import subprocess
import sys
import wave
from bisect import bisect_right

import numpy as np

try:
    import soundfile as sf
except (ImportError, OSError):
    sf = None

MIDI_EXTS = (".mid", ".midi", ".kar", ".rmi")
AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".aif", ".aiff") + MIDI_EXTS


CATEGORIES = [
    ("kick", "KICK", ("kick", "kik", "bd", "bassdrum", "bass drum", "808", "909 kick",
                      "бочка", "бас бочка", "кик")),
    ("snare", "SNARE", ("snare", "snr", "rimshot", "rim shot", "rim", "sd", "brush",
                        "снейр", "снэр", "малый барабан", "рабочий")),
    ("clap", "CLAP", ("clap", "clp", "snap", "hand", "хлоп", "клэп", "ладош")),
    ("hat", "HATS", ("hihat", "hi hat", "hi-hat", "hat", "hh", "ride", "shaker", "tambourine",
                     "тарелк", "хэт", "хет", "шейкер", "бубен")),
    ("perc", "PERC", ("perc", "percussion", "tom", "conga", "bongo", "cowbell", "cow bell",
                      "woodblock", "crash", "clave", "triangle", "перкус", "том", "конга",
                      "бонго", "колокол", "крэш", "краш", "треугольник")),
    ("bass", "BASS", ("bass", "sub", "bas", "bassline", "bass line", "бас", "саб", "басовая")),
    ("chord", "CHORDS", ("chord", "stab", "keys", "piano", "organ", "rhodes", "wurli", "skank",
                         "аккорд", "стейб", "пиано", "пиан", "орган", "родес")),
    ("lead", "LEADS", ("lead", "synth", "saw", "square", "melody", "hook", "лид", "синт",
                       "мелоди", "солиру")),
    ("pad", "PADS", ("pad", "ambient", "ambien", "atmos", "string", "choir", "chorus", "drone",
                     "пэд", "пед", "эмби", "струн", "хор", "дрон", "подложк")),
    ("pluck", "PLUCKS", ("pluck", "pluk", "arp", "arpeggio", "arpegg", "pizz", "pizzicato",
                         "плек", "арп", "пицц", "щипк")),
    ("fx", "FX", ("fx", "sfx", "effect", "sweep", "riser", "downlift", "uplifter", "impact",
                  "noise", "zap", "laser", "transition", "reverse", "foley", "эффект", "свип",
                  "райз", "райзер", "шум", "переход", "удар")),
    ("vox", "VOX", ("vocal", "voice", "vox", "acapella", "acappella", "chopped", "chop",
                    "adlib", "вокал", "голос", "чоп", "акапелл")),
]


def _normalize(text):
    return re.sub(r"[^a-z0-9а-я]+", " ", str(text).lower().replace("ё", "е")).strip()


def classify_sample(path):
    """Return an instrument id for a sample path, using both its folder chain and file name."""
    if os.path.splitext(path)[1].lower() in MIDI_EXTS:
        return "midi"
    parts = os.path.normpath(path).split(os.sep)
    folder = _normalize(" ".join(parts[-3:-1]))
    file_name = _normalize(os.path.splitext(parts[-1])[0])
    folder_words, file_words = set(folder.split()), set(file_name.split())
    best, best_score = "other", 0
    for cid, _label, keywords in CATEGORIES:
        score = 0
        for kw in keywords:
            k = _normalize(kw)
            if not k:
                continue
            bonus = 1 if len(k) >= 5 else 0
            # The file name is authoritative; the folder chain only breaks ties / fills gaps.
            if " " in k or len(k) > 2:
                if k in folder:
                    score += 2 + bonus
                if k in file_name:
                    score += 5 + bonus
            else:
                if k in folder_words:
                    score += 2
                if k in file_words:
                    score += 4
        if score > best_score:
            best, best_score = cid, score
    return best


def _vlq(buf, i):
    """Read a variable-length quantity; returns (value, index after it)."""
    n = 0
    for _ in range(4):
        if i >= len(buf):
            break
        b = buf[i]
        i += 1
        n = (n << 7) | (b & 0x7F)
        if not b & 0x80:
            return n, i
    raise ValueError("Invalid MIDI event length.")


def parse_midi(path):
    """Minimal Standard MIDI File reader (format 0/1, also RIFF-wrapped files).
    Returns a tick-to-seconds function and the note parts."""
    with open(path, "rb") as fh:
        data = fh.read()
    pos = data.find(b"MThd", 12) if data[:4] == b"RIFF" and data[8:12] == b"RMID" else 0
    if pos < 0 or pos + 14 > len(data) or data[pos:pos + 4] != b"MThd":
        raise ValueError("not a Standard MIDI File")
    header, fmt, ntrks, ppq = struct.unpack(">IHHH", data[pos + 4:pos + 14])
    if header < 6 or fmt > 1 or not 0 < ppq <= 0x7fff:
        raise ValueError("Unsupported MIDI timing or format.")
    pos += 8 + header

    parts, tempos = [], [(0, 500000)]
    for _ in range(ntrks):
        if pos + 8 > len(data) or data[pos:pos + 4] != b"MTrk":
            raise ValueError("Missing MIDI track.")
        length = int.from_bytes(data[pos + 4:pos + 8], "big")
        if pos + 8 + length > len(data):
            raise ValueError("Incomplete MIDI track.")
        body = data[pos + 8:pos + 8 + length]
        pos += 8 + length
        i = tick = 0
        status = None
        started, notes = {}, []
        while i < len(body):
            delta, i = _vlq(body, i)
            tick += delta
            b = body[i] if i < len(body) else 0
            if b == 0xFF:  # meta event
                kind = body[i + 1] if i + 1 < len(body) else 0
                ln, i = _vlq(body, i + 2)
                payload = body[i:i + ln]
                i += ln
                if i > len(body):
                    raise ValueError("Truncated MIDI event.")
                if kind == 0x51 and ln == 3:
                    tempo = int.from_bytes(payload, "big")
                    if tempo:
                        tempos.append((tick, tempo))
                elif kind == 0x2F:
                    break
                continue
            if b in (0xF0, 0xF7):  # system exclusive
                ln, i = _vlq(body, i + 1)
                i += ln
                if i > len(body):
                    raise ValueError("Truncated MIDI event.")
                continue
            if b & 0x80:
                status = b
                i += 1
            if status is None or status >= 0xf0:
                raise ValueError("Invalid MIDI command.")
            kind, chan = status & 0xF0, status & 0x0F
            if kind in (0xC0, 0xD0):
                if i >= len(body) or body[i] > 127:
                    raise ValueError("Invalid MIDI data.")
                i += 1
                continue
            if i + 2 > len(body) or body[i] > 127 or body[i + 1] > 127:
                raise ValueError("Invalid MIDI data.")
            d1, d2 = body[i], body[i + 1]
            i += 2
            if kind == 0x90 and d2:
                started.setdefault((chan, d1), []).append(tick)
            elif kind == 0x80 or kind == 0x90:
                starts = started.get((chan, d1))
                if starts:
                    begin = starts.pop()
                    notes.append((begin, d1, max(1, tick - begin), chan))
        for (chan, pitch), starts in started.items():  # notes the file never closes
            for begin in starts:
                notes.append((begin, pitch, max(1, tick - begin), chan))
        notes.sort(key=lambda n: (n[0], n[1]))
        melodic = [(s, p, d) for s, p, d, c in notes if c != 9]
        drums = [(s, p, d) for s, p, d, c in notes if c == 9]
        if melodic:
            parts.append({"drum": False, "notes": melodic})
        if drums:
            parts.append({"drum": True, "notes": drums})
    if not parts:
        raise ValueError("no notes found in the file")
    tempos.sort(key=lambda item: item[0])
    elapsed, ticks, times, speeds = 0, [], [], []
    for tick, micros in tempos:
        if ticks:
            elapsed += (tick - ticks[-1]) * speeds[-1]
        ticks.append(tick)
        times.append(elapsed)
        speeds.append(micros / (ppq * 1e6))

    def seconds(tick):
        i = bisect_right(ticks, tick) - 1
        return times[i] + (tick - ticks[i]) * speeds[i]

    return seconds, parts


def pcm_to_float(raw, sampwidth, channels):
    """Convert raw little-endian PCM bytes to float32 in [-1, 1], shape (frames, channels)."""
    if sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        data = v.astype(np.float32) / 8388608.0
    elif sampwidth == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported sample width: {sampwidth} bytes")
    return data.reshape(-1, channels)


def pcm_wave(source):
    try:
        with wave.open(source, "rb") as reader:
            count, width, rate = reader.getnchannels(), reader.getsampwidth(), reader.getframerate()
            if reader.getnframes() > rate * 900:
                raise ValueError("Sample is longer than 15 minutes.")
            return pcm_to_float(reader.readframes(reader.getnframes()), width, count), rate
    except wave.Error as exc:
        raise ValueError("Unsupported or unreadable WAV file.") from exc


def stereo_at(data, source_rate, target_rate):
    if len(data) == 0:
        raise ValueError("The sample is empty.")
    data = np.asarray(data, dtype=np.float32).reshape(len(data), -1)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    else:
        data = data[:, :2]
    if source_rate != target_rate:
        size = max(1, round(len(data) * target_rate / source_rate))
        points = np.arange(size, dtype=np.float64) * source_rate / target_rate
        samples = np.arange(len(data))
        data = np.stack([np.interp(points, samples, data[:, c]) for c in range(2)], axis=1)
    return np.ascontiguousarray(data, dtype=np.float32)


def read_audio(path, target_rate):
    path = os.fspath(path)
    extension = os.path.splitext(path)[1].lower()
    if sf is not None:
        try:
            info = sf.info(path)
            if info.duration > 900:
                raise ValueError("Sample is longer than 15 minutes.")
            data, rate = sf.read(path, dtype="float32", always_2d=True)
            return stereo_at(data, rate, target_rate)
        except (OSError, RuntimeError):
            pass
    if extension == ".wav":
        data, rate = pcm_wave(path)
        return stereo_at(data, rate, target_rate)
    if extension == ".mp3":
        try:
            import miniaudio
        except ImportError as exc:
            raise ValueError("Install miniaudio to decode MP3 in this environment.") from exc
        try:
            info = miniaudio.get_file_info(path)
            if info.duration > 900:
                raise ValueError("Sample is longer than 15 minutes.")
            decoded = miniaudio.decode_file(path, output_format=miniaudio.SampleFormat.FLOAT32,
                                             nchannels=2, sample_rate=target_rate)
            return np.frombuffer(decoded.samples, dtype=np.float32).reshape(-1, 2).copy()
        except miniaudio.MiniaudioError as exc:
            raise ValueError("Could not decode the MP3 file.") from exc
    raise ValueError("Unsupported or unreadable audio file.")


def pcm_bytes(data):
    return np.clip(np.rint(data * 32768.0), -32768, 32767).astype("<i2").tobytes()


def write_wave(file, rate, blocks):
    with wave.open(file, "wb") as writer:
        writer.setnchannels(2)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        for block in blocks:
            writer.writeframes(pcm_bytes(block))


def wave_bytes(data, rate):
    target = io.BytesIO()
    write_wave(target, rate, [data])
    return target.getvalue()


def native_picker(mode, title, default=""):
    """Use Tk in a subprocess, leaving SDL in charge of the studio window."""
    code = """
import json, sys, tkinter as tk
from tkinter import filedialog
mode, title, default = sys.argv[1:]
root = tk.Tk()
root.withdraw()
try:
    root.attributes('-topmost', True)
except tk.TclError:
    pass
args = {'title': title, 'parent': root}
if mode == 'folder':
    result = filedialog.askdirectory(mustexist=True, **args)
elif mode == 'import':
    args['filetypes'] = [('Samples', '*.wav *.mp3 *.mid *.midi *.kar *.rmi *.flac *.ogg *.aif *.aiff'), ('All files', '*')]
    result = filedialog.askopenfilenames(**args)
elif mode == 'load':
    result = filedialog.askopenfilename(filetypes=[('Wham! projects', '*.wham *.json'), ('All files', '*')], **args)
else:
    suffix = '.wham' if mode == 'save' else '.wav'
    result = filedialog.asksaveasfilename(initialfile=default, defaultextension=suffix,
                                         filetypes=[('Wham! project' if mode == 'save' else 'WAV audio', '*' + suffix)], **args)
print(json.dumps(result))
root.destroy()
"""
    try:
        res = subprocess.run([sys.executable, "-c", code, mode, title, default], check=True,
                             capture_output=True, text=True)
        result = json.loads(res.stdout)
        return list(result) if isinstance(result, list) else [result] if result else []
    except (OSError, ValueError, subprocess.CalledProcessError):
        return None
