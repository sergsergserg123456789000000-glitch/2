"""Desktop UI for Wham! The Music Box.

The desk is laid out on a fixed logical canvas (W x H) and rendered by gfx.Canvas straight at the
window's real resolution: text, icons and shapes are anti-aliased and never bitmap-stretched.
"""

import argparse
import copy
import ctypes
import json
import math
import os
import re
import sys
import time
import uuid
from functools import lru_cache
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
if sys.platform == "win32":
    # Ask Windows for real pixels instead of a blurry bitmap-stretched window on 125%/150% displays.
    os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass

import numpy as np  # noqa: E402
import pygame as pg  # noqa: E402
from pygame import gfxdraw  # noqa: E402

import backdrops  # noqa: E402
import icons  # noqa: E402
from arrangement import (DEMOS, GROUPS, MAX_TIME, RATE, TRACKS, Asset, Player, blank_project, clamp,  # noqa: E402
                         demo_project, export_mix, factory_bank, import_sample, load_project, new_clip,
                         project_end, save_project)
from gfx import Canvas, make_fonts  # noqa: E402
import i18n  # noqa: E402
from i18n import Languages, available  # noqa: E402
from media import AUDIO_EXTS, classify_sample, native_picker, write_wave  # noqa: E402
import samplelib  # noqa: E402
from samplelib import Downloader, Importer, catalog as sample_catalog, human_size, needed as samples_needed  # noqa: E402

THEMES = json.loads((Path(__file__).with_name("themes.json")).read_text(encoding="utf-8"))["themes"]
THEME_IDS = [t["id"] for t in THEMES]


def theme_colors(theme_id):
    """RGB tuples of a theme; the desk keeps all its colours in these names."""
    theme = next((t for t in THEMES if t["id"] == theme_id), THEMES[0])
    def rgb(hex_value):
        return tuple(int(hex_value[i:i + 2], 16) for i in (1, 3, 5))
    return {"BG": rgb(theme["bg"]), "PANEL": rgb(theme["panel"]), "PANEL2": rgb(theme["panel2"]),
            "PANEL3": rgb(theme["panel3"]), "EDGE": rgb(theme["edge"]), "TEXT": rgb(theme["text"]),
            "MUTED": rgb(theme["muted"]), "YELLOW": rgb(theme["accent"]), "ACCENT_INK": rgb(theme["accent_ink"]),
            "LANE": rgb(theme["lane"]), "LANE_ALT": rgb(theme["lane_alt"]), "LANE_SIDE": rgb(theme["lane_side"]),
            "RULER": rgb(theme["ruler"]), "SHADOW": rgb(theme["shadow"]), "DANGER": rgb(theme["danger"]),
            "RECORD": rgb(theme["record"]), "RADIUS": theme["radius"], "BACKGROUND": theme["background"],
            "WAVE": theme["wave"], "ID": theme_id, "META": theme}


W, H = 1380, 860
PAD, GUTTER, ROW = 24, 176, 22
TOP, RULER_Y, LANES_Y = 82, 124, 153
LANES_END = LANES_Y + ROW * 16
DOCK_Y, PLAYER_Y = 537, 771
GRID_X, GRID_W = PAD + GUTTER, W - 2 * PAD - GUTTER
LIB_W, MASTER_W = 185, 244
MIDDLE_X, MASTER_X = PAD + LIB_W, W - PAD - MASTER_W
BG, PANEL, PANEL2 = (17, 18, 22), (25, 26, 31), (31, 32, 39)
EDGE, TEXT, MUTED = (54, 56, 66), (237, 237, 240), (157, 160, 174)
YELLOW = (244, 225, 94)  # defaults; the desk replaces these from the active theme
TRACK_COUNT = len(TRACKS)


def rgb(color):
    return tuple(bytes.fromhex(color[1:]))


def blend(a, b, ratio):
    return tuple(round(x * (1 - ratio) + y * ratio) for x, y in zip(a, b))


def time_label(seconds):
    ms = round(max(0, seconds) * 1000)
    return f"{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def name_for_file(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name).strip(" .") or "wham-mix"


def wrap_text(text, width):
    """Greedy word wrap so long translated sentences fit the dialog."""
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = word if not line else line + " " + word
    if line:
        lines.append(line)
    return lines


def clip_end(clip):
    return clip["start"] + clip["length"]


@lru_cache(maxsize=192)
def peak_bands(asset, offset, duration, bands):
    start = round(offset * RATE)
    end = min(len(asset.data), max(start + 1, round((offset + duration) * RATE)))
    data = asset.data[start:end]
    if not len(data):
        return np.zeros((bands, 2))
    cuts = np.minimum(len(data) - 1, np.linspace(0, len(data), bands, endpoint=False).astype(np.int64))
    high = np.maximum.reduceat(data, cuts, axis=0).max(axis=1)
    low = np.minimum.reduceat(data, cuts, axis=0).min(axis=1)
    return np.sqrt(np.column_stack([np.maximum(0, high), np.maximum(0, -low)]))


@lru_cache(maxsize=900)
def wave_sprite(asset, offset, duration, width, height, color, bars):
    """Anti-aliased waveform image in physical pixels, cached per clip size and colour."""
    surface = pg.Surface((max(1, width), max(1, height)), pg.SRCALPHA)
    if width < 3 or height < 3:
        return surface
    count = max(8, min(width // (5 if bars else 2), 50 if bars else 180))
    peaks = peak_bands(asset, offset, duration, count)
    mid = height / 2
    if bars:
        bar = max(1, round(width / count * 0.45))
        for i in range(count):
            x = round(i * (width - bar) / (count - 1))
            top = round(mid - max(0.6, peaks[i, 0] * height / 2))
            bottom = round(mid + max(0.6, peaks[i, 1] * height / 2))
            surface.fill(color, (x, top, bar, max(1, bottom - top)))
        return surface
    xs = [i * (width - 1) / (count - 1) for i in range(count)]
    hi = [(round(x), round(mid - peaks[i, 0] * mid)) for i, x in enumerate(xs)]
    low = [(round(x), round(mid + peaks[i, 1] * mid)) for i, x in enumerate(xs)]
    outline = hi + low[::-1]
    gfxdraw.filled_polygon(surface, outline, color)
    gfxdraw.aapolygon(surface, outline, color)
    return surface


GROUP_KEYS = {"all": "group.all", "drums": "group.drums", "perc": "group.perc", "bass": "group.bass",
              "synth": "group.synth", "keys": "group.keys", "strings": "group.strings", "brass": "group.brass",
              "fx": "group.fx", "vox": "group.vox", "imports": "group.imports"}
PICKER_KEYS = {"folder": "picker.folder", "import": "picker.import", "load": "picker.load", "save": "picker.save",
               "export": "picker.export", "sample": "picker.sample"}
# Audio engine and library messages carry an English text; show them translated when we recognise it.
ERROR_KEYS = {
    "Invalid MIDI event length.": "error.midi_length", "not a Standard MIDI File": "error.not_midi",
    "Unsupported MIDI timing or format.": "error.midi_format", "Missing MIDI track.": "error.midi_track",
    "Incomplete MIDI track.": "error.midi_incomplete", "Truncated MIDI event.": "error.midi_truncated",
    "Invalid MIDI command.": "error.midi_command", "Invalid MIDI data.": "error.midi_data",
    "no notes found in the file": "error.no_notes", "Sample is longer than 15 minutes.": "error.sample_long",
    "Unsupported or unreadable WAV file.": "error.wav_unreadable", "The sample is empty.": "error.sample_empty",
    "Install miniaudio to decode MP3 in this environment.": "error.mp3_decoder",
    "Could not decode the MP3 file.": "error.mp3_unreadable", "Unsupported or unreadable audio file.": "error.audio_unreadable",
    "This MIDI file is longer than five minutes.": "error.midi_file_long", "Choose WAV, MP3 or MIDI audio.": "error.choose_audio",
    "The sample is larger than 128 MB.": "error.sample_big", "Unsupported sample length.": "error.sample_length",
    "Project file is too large.": "error.project_big", "Choose a Wham! project file (.wham).": "error.project_type",
    "Invalid sample in the project.": "error.project_sample", "Invalid timeline clip in the project.": "error.project_clip",
    "The arrangement is empty.": "error.arrangement_empty", "Enter a valid folder path.": "error.folder_path",
}


def i18n_settings_theme():
    return i18n.load_settings().get("theme")


def initial_window_size():
    """Open at ~90% of the desktop, keeping the desk's proportions (override: WHAM_WINDOW=1600x1000)."""
    forced = os.environ.get("WHAM_WINDOW", "")
    if re.fullmatch(r"\d{3,5}x\d{3,5}", forced):
        return tuple(int(v) for v in forced.split("x"))
    info = pg.display.Info()
    dw, dh = info.current_w, info.current_h
    if dw <= 0 or dh <= 0:
        return W, H
    k = max(0.7, min(dw * 0.92 / W, dh * 0.86 / H))
    return round(W * k), round(H * k)


class DeskApp:
    def __init__(self, project=None, assets=None, start_audio=True, language=None, theme=None):
        self._preferred_lang = language
        self.theme_id = theme if theme in THEME_IDS else None
        pg.display.init()
        pg.font.init()
        self.lang = Languages(getattr(self, "_preferred_lang", None))
        self.tr = self.lang.tr
        pg.display.set_caption(self.tr("app.title"))
        self.window = pg.display.set_mode(initial_window_size(), pg.RESIZABLE)
        self.g = Canvas((W, H))
        self.g.bind(self.window)
        self.font = make_fonts(self.g.k)
        self.clock = pg.time.Clock()
        self.project, self.assets = demo_project() if project is None else (project, assets)
        self.player = Player(self.project, self.assets)
        self.status = self.tr("status.hint")
        self.audio_failed = start_audio and not self.player.open()
        if self.audio_failed:
            detail = self.player.error or "no sound device answered"
            print(f"Wham! audio output unavailable: {detail}", file=sys.stderr)
            self.status = self.tr("status.no_audio")
        self.history, self.future = [], []
        self.running, self.dirty = True, False
        self.take_number = 1
        self.active, self.sample = 0, "stock:kick"
        self.sel, self.anchor, self.clipboard = set(), None, []
        self.group, self.search, self.searching = "drums", "", False
        self.scroll, self.zoom, self.snap, self.lib_scroll = 0, 1.0, False, 0
        self.hits, self.drag = [], None
        self.mouse, self.last_click = (0, 0), (None, 0)
        self.dialog, self.menu = None, None
        self.download = None       # samplelib.Downloader while the library is being fetched
        self.importer = None       # samplelib.Importer while files are being decoded
        self.import_total = 0
        self.offer_shown = False
        self.text_cache, self.fit_cache = {}, {}
        self.redraw, self.last_draw = True, 0.0
        self._backdrop = None
        self.theme_id = self.theme_id or i18n_settings_theme() or "dance"
        self.offer_checked_at_start = True
        self.apply_theme(self.theme_id, remember=False)

    def apply_theme(self, theme_id, remember=True):
        """Switch the palette and background; every colour of the desk is read from self.c."""
        self.theme_id = theme_id if theme_id in THEME_IDS else "dance"
        self.c = theme_colors(self.theme_id)
        self.radius = self.c["RADIUS"]
        self._backdrop = None
        if remember:
            data = i18n.load_settings()
            data["theme"] = self.theme_id
            i18n.save_settings(data)
        self.text_cache.clear()

    def backdrop(self):
        """Background image, cached per theme and window size (painted once, not per frame)."""
        size = self.window.get_size()
        key = (self.theme_id, size)
        cached = getattr(self, "_backdrop_key", None)
        if cached == key and self._backdrop is not None:
            return self._backdrop
        self._backdrop = backdrops.paint(self.c["BACKGROUND"], size, self.c["YELLOW"])
        self._backdrop_key = key
        return self._backdrop

    @property
    def screen(self):
        """The real window surface (screenshots, tests)."""
        return self.window

    # ---- geometry ----

    @property
    def position(self):
        return self.player.frame / RATE

    @property
    def end(self):
        clips = self.project["clips"]
        cached = getattr(self, "_end_cache", None)
        if cached is None or cached[0] is not clips:
            self._end_cache = cached = (clips, project_end(self.project))
        return cached[1]

    @property
    def horizon(self):
        return max(26, math.ceil((self.end + 0.35) / 2) * 2)

    @property
    def scale(self):
        return GRID_W / self.horizon * self.zoom

    def at(self, px):
        return clamp((px - GRID_X + self.scroll) / self.scale, 0, MAX_TIME)

    def lane_at(self, y):
        return int(clamp((y - LANES_Y) // ROW, 0, TRACK_COUNT - 1))

    def in_lanes(self, pos):
        return GRID_X <= pos[0] < W - PAD and LANES_Y <= pos[1] < LANES_END

    def snapped(self, value):
        return round(value, 1 if self.snap else 3)

    # ---- drawing helpers ----

    def tw(self, style, content):
        """Width of `content` in logical pixels."""
        return self.font[style].size(str(content))[0] / self.g.k

    def text(self, content, position, style="ui", color=None, limit=None, align="left"):
        color = self.c["TEXT"] if color is None else color
        font = self.font[style]
        content = str(content)
        if limit is not None:
            key = (style, content, round(limit))
            fitted = self.fit_cache.get(key)
            if fitted is None:
                budget = limit * self.g.k
                fitted = content
                if font.size(fitted)[0] > budget:
                    while fitted and font.size(fitted + "...")[0] > budget:
                        fitted = fitted[:-1]
                    fitted = fitted + "..." if fitted else ""
                if len(self.fit_cache) > 2000:
                    self.fit_cache.clear()
                self.fit_cache[key] = fitted
            content = fitted
        key = (style, content, color)
        view = self.text_cache.get(key)
        if view is None:
            if len(self.text_cache) >= 1500:
                self.text_cache.clear()
            view = self.text_cache[key] = font.render(content, True, color)
        self.g.blit(view, position, {"left": "midleft", "center": "center", "right": "midright"}[align])

    def panel(self, rect, fill=None, border=None, radius=7):
        fill = self.c["PANEL"] if fill is None else fill
        border = self.c["EDGE"] if border is None else border
        self.g.panel(rect, fill, border, radius)

    def hit(self, rect, action, payload=None):
        self.hits.append((pg.Rect(rect), action, payload))

    def button_width(self, key, height, pad=30, floor=84):
        """Width of a labelled icon button so that the label fits without an ellipsis."""
        return max(floor, round(self.tw("strong", self.tr(key)) + height * 0.52 + height * 0.48 * 0.62 + pad))

    def button(self, rect, name, action, payload=None, active=False, color=None, tiny=False, icon=None):
        color = self.c["TEXT"] if color is None else color
        r = pg.Rect(rect)
        hover = r.collidepoint(self.mouse)
        bg = self.c["YELLOW"] if active else blend(self.c["PANEL3"], self.c["TEXT"], 0.08) if hover else self.c["PANEL3"]
        ink = self.c["ACCENT_INK"] if active else color
        radius = min(9, r.height // 3)
        self.g.rect(self.c["SHADOW"], r.move(0, 2), radius)
        self.panel(r, bg, (110, 100, 54) if active else (70, 72, 84) if hover else (60, 62, 73), radius)
        if icon and name:
            glyph = min(19, r.height * 0.48)
            ix = r.x + r.height * 0.52
            icons.draw(self.g, icon, (ix, r.centery), glyph, ink)
            self.text(name, (ix + glyph * 0.62 + 6, r.centery), "small" if tiny else "strong", ink,
                      r.right - (ix + glyph * 0.62 + 6) - 6)
        elif icon:
            icons.draw(self.g, icon, r.center, min(24, r.height * 0.58), ink)
        else:
            self.text(name, r.center, "small" if tiny else "strong", ink, r.width - 6, "center")
        self.hit(r, action, payload)

    # ---- project state ----

    def write(self, project, record=True):
        if record:
            self.history = [*self.history[-69:], self.project]
            self.future = []
        self.project, self.dirty = project, True
        ids = {c["id"] for c in project["clips"]}
        self.sel &= ids
        self.player.update(project, self.assets)

    def reset(self, project, assets):
        self.project, self.assets = project, assets
        self.player.finish_capture()
        self.player.stop()
        self.player.update(project, assets)
        self.history, self.future = [], []
        self.active, self.sample = 0, "stock:kick"
        self.sel, self.anchor = set(), None
        self.search, self.group, self.lib_scroll, self.scroll, self.zoom = "", "drums", 0, 0, 1.0
        self.dirty = False

    def clip_by_id(self, cid):
        return next((c for c in self.project["clips"] if c["id"] == cid), None)

    def selected_clips(self):
        return [c for c in self.project["clips"] if c["id"] in self.sel]

    def set_selection(self, ids, anchor=None):
        clips = {c["id"]: c for c in self.project["clips"]}
        self.sel = {i for i in ids if i in clips}
        if anchor is not None:
            self.anchor = anchor
        if len(self.sel) == 1:
            c = clips[next(iter(self.sel))]
            self.active, self.sample = c["track"], c["sample"]
            self.status = self.tr("status.one_clip", name=self.assets[c["sample"]].name, seconds=f"{c['start']:.2f}")
        elif self.sel:
            self.status = self.tr("status.many_clips", count=len(self.sel))

    def select_clip(self, clip):
        self.set_selection({clip["id"]}, anchor=clip["id"])

    def range_ids(self, a, b):
        low, high = sorted((a["track"], b["track"]))
        t0, t1 = min(a["start"], b["start"]), max(clip_end(a), clip_end(b))
        return {c["id"] for c in self.project["clips"]
                if low <= c["track"] <= high and c["start"] < t1 and clip_end(c) > t0}

    def marquee_rect(self, p0, p1):
        x0, x1 = sorted((p0[0], p1[0]))
        y0, y1 = sorted((p0[1], p1[1]))
        x0, x1 = max(GRID_X, x0), min(W - PAD, x1)
        y0, y1 = max(LANES_Y, y0), min(LANES_END, y1)
        return pg.Rect(round(x0), round(y0), max(0, round(x1 - x0)), max(0, round(y1 - y0)))

    def marquee_ids(self, p0, p1):
        """Clips touched by the frame. A flat frame inside one lane still selects along that lane."""
        r = self.marquee_rect(p0, p1)
        if r.width <= 0:
            return set()
        t0, t1 = self.at(r.left), self.at(r.right)
        first = self.lane_at(min(p0[1], p1[1]))
        last = self.lane_at(max(p0[1], p1[1]))
        return {c["id"] for c in self.project["clips"]
                if first <= c["track"] <= last and c["start"] < t1 and clip_end(c) > t0}

    # A dragged sample never overlaps its neighbour: its start is pulled to the end of the
    # clip it would land on (and to a nearby clip end), like a magnet.
    MAGNET_TOLERANCE = 0.15      # seconds: a start this close to a clip end snaps to it

    def magnet_start(self, track, start, length, ignore=()):
        """First free start on `track`, at or after `start`, keeping `length` seconds free."""
        skip = set(ignore)
        spans = sorted((c["start"], c["start"] + c["length"]) for c in self.project["clips"]
                       if c["track"] == track and c["id"] not in skip)
        start = clamp(start, 0, MAX_TIME - length)
        for edge_start, edge_end in spans:      # magnetic: start near the end of a clip -> glue to it
            if abs(start - edge_end) <= self.MAGNET_TOLERANCE:
                start = edge_end
        for _ in range(len(spans) + 1):         # would overlap -> begin right after that clip
            hit = next(((s0, e0) for s0, e0 in spans if start < e0 - 1e-6 and start + length > s0 + 1e-6), None)
            if hit is None:
                break
            start = hit[1]
            for edge_start, edge_end in spans:
                if abs(start - edge_end) <= 1e-6:
                    start = edge_end
        return clamp(start, 0, MAX_TIME - length)

    def magnet_group(self, drafts):
        """Keep the group spacing, but shift the whole group right when it lands on other clips."""
        keep = set(drafts)
        others = [c for c in self.project["clips"] if c["id"] not in keep]
        spans = [(c["track"], c["start"], c["start"] + c["length"]) for c in others]
        moved = sorted(drafts.values(), key=lambda c: (c["track"], c["start"]))
        shift = 0.0
        for _ in range(len(spans) + 1):
            conflict = 0.0
            for c in moved:
                start, end = c["start"] + shift, c["start"] + c["length"] + shift
                for track, s0, e0 in spans:
                    if c["track"] == track and start < e0 - 1e-6 and end > s0 + 1e-6:
                        conflict = max(conflict, e0 - start)
            if conflict <= 1e-6:
                break
            shift += conflict
        if not shift:
            return drafts
        return {cid: {**c, "start": clamp(c["start"] + shift, 0, MAX_TIME - c["length"])}
                for cid, c in drafts.items()}

    def place(self, asset, track, seconds):
        start = self.magnet_start(track, self.snapped(seconds), min(asset.duration, MAX_TIME))
        clip = new_clip(asset, track, start)
        self.write({**self.project, "clips": [*self.project["clips"], clip]})
        self.select_clip(clip)
        self.status = self.tr("status.placed", name=asset.name, track=track + 1, seconds=f"{clip['start']:.2f}")

    def new_project(self, title):
        """Start an empty arrangement under a new name; the sample library is kept."""
        self.player.stop()
        project = blank_project(title[:96] or self.tr("header.untitled"))
        self.reset(project, self.assets)
        self.status = self.tr("status.new_project", title=project["title"])

    def audition(self, asset, clip=None):
        self.sample = asset.id
        started = self.player.audition(asset, clip["offset"] if clip else 0, clip["length"] if clip else None,
                                       self.project["master"], clip_id=clip["id"] if clip else None)
        if not started:
            self.status = self.tr("status.audition_stopped", name=asset.name)
        else:
            self.status = self.tr("status.audition", name=asset.name)
            if not self.player.backend:
                self.status += self.tr("status.no_audio_output")

    def pg_caption(self):
        pg.display.set_caption(self.tr("app.title"))

    # ---- frame ----

    def draw(self):
        if self.g.bind(pg.display.get_surface() or self.window):
            self.font = make_fonts(self.g.k)
            self.text_cache.clear()
            self.fit_cache.clear()
        self.hits = []
        self.g.fill(self.c["BG"])
        if self.c["BACKGROUND"] != "plain":
            self.g.surface.blit(pg.transform.smoothscale(self.backdrop(), self.g.surface.get_size()), (0, 0))
        self.draw_header()
        self.draw_timeline()
        self.draw_library()
        self.draw_player()
        if self.menu:
            self.draw_menu()
        self.draw_task_overlay()
        if self.dialog:
            self.draw_dialog()

    def draw_header(self):
        g = self.g
        rect = pg.Rect(PAD + 3, 20, 46, 46)
        g.rect((130, 111, 42), rect.move(0, 3), 11)
        self.panel(rect, self.c["YELLOW"], (248, 232, 128), 11)
        for i, h in enumerate((10, 18, 26, 14, 9)):
            g.rect(self.c["BG"], (rect.x + 10 + 5.5 * i, rect.centery - h / 2, 3.4, h), 1.7)
        self.text("WHAM!", (84, 37), "logo", self.c["YELLOW"])
        self.text("T H E   M U S I C   B O X", (87, 62), "mono", self.c["TEXT"])
        g.line(self.c["EDGE"], (268, 22), (268, 64))
        self.text(self.tr("header.current_project"), (288, 27), "mono", self.c["MUTED"])
        self.text(self.project["title"] or self.tr("header.untitled"), (288, 50), "title", self.c["TEXT"], 240)
        self.hit((287, 37, 245, 28), "rename")
        self.button((545, 33, 104, 32), self.tr("menu.demos"), "menu", "demos", tiny=True, icon="disc")
        lang_x = 545 + 104 + 8
        self.button((lang_x, 33, 124, 32), self.tr("menu.languages"), "menu", "languages", tiny=True, icon="globe")
        theme_x = lang_x + 124 + 8
        theme_w = max(104, round(self.tw("small", self.tr("menu.themes")) + 58))
        self.button((theme_x, 33, theme_w, 32), self.tr("menu.themes"), "menu", "themes", tiny=True, icon="theme")
        new_x = theme_x + theme_w + 8
        # icon-only, like the web build: a page with a plus
        self.button((new_x, 33, 32, 32), "", "new_project", icon="new_file")
        live = bool(self.player.backend)
        g.circle((238, 138, 145) if not live else (168, 212, 113), (W - 300, 44), 4)
        engine = (self.tr("header.audio_engine", backend=self.player.backend.upper()
                          + (" · " + self.player.device if self.player.device and self.player.device != self.player.backend else ""))
                  if live else self.tr("header.no_audio"))
        self.text(engine, (W - 288, 44), "mono", self.c["MUTED"], 254)
        self.button((W - 62, 25, 38, 38), "", "help", icon="help")

    def draw_wave(self, rect, asset, color, offset=0, duration=None, bars=False):
        duration = asset.duration if duration is None else duration
        r = self.g.prect(rect)
        if r.width < 3 or r.height < 3:
            return
        image = wave_sprite(asset, round(offset, 4), round(duration, 4), r.width, r.height, tuple(color), bars)
        self.g.surface.blit(image, r.topleft)

    def draw_timeline(self):
        g = self.g
        self.panel((PAD, TOP, W - 2 * PAD, LANES_END - TOP + 23), self.c["PANEL"], self.c["EDGE"], self.radius)
        g.rect(self.c["PANEL3"], (PAD + 1, TOP + 1, W - 2 * PAD - 2, 41), self.radius)
        self.text(self.tr("arrangement.title"), (PAD + 16, TOP + 21), "head")
        self.text(self.tr("arrangement.tracks"), (PAD + 16 + self.tw("head", self.tr("arrangement.title")) + 14, TOP + 21), "mono", self.c["MUTED"])
        # zoom cluster: [-] 100% [+]   fit, laid out from the right edge with a fixed slot for the readout
        zoom_out_w, zoom_value_w, zoom_in_w, gap = 30, 46, 30, 4
        zoom_in_x = W - 68 - 30
        zoom_value_x = zoom_in_x - gap - zoom_value_w
        zoom_out_x = zoom_value_x - gap - zoom_out_w
        self.button((zoom_out_x, TOP + 6, zoom_out_w, 30), "", "zoom", -1, icon="zoom_out")
        self.text(f"{round(self.zoom * 100)}%", (zoom_value_x + zoom_value_w / 2, TOP + 21), "mono", self.c["TEXT"], align="center")
        self.button((zoom_in_x, TOP + 6, zoom_in_w, 30), "", "zoom", 1, icon="zoom_in")
        snap_w = max(82, round(self.tw("small", self.tr("arrangement.snap")) + 58))
        self.button((zoom_out_x - 6 - snap_w, TOP + 6, snap_w, 30), self.tr("arrangement.snap"), "snap", active=self.snap, tiny=True, icon="snap")
        self.button((W - 106, TOP + 6, 30, 30), "", "zoom", 1, icon="zoom_in")
        self.button((W - 68, TOP + 6, 30, 30), "", "fit", icon="fit")
        g.rect(self.c["RULER"], (PAD + 1, RULER_Y, W - 2 * PAD - 2, 29))
        self.text(self.tr("arrangement.track"), (PAD + 12, RULER_Y + 14), "mono", self.c["MUTED"])
        self.text(self.tr("arrangement.channel"), (GRID_X - 24, RULER_Y + 14), "mono", self.c["MUTED"])
        self.hit((GRID_X, RULER_Y, GRID_W, LANES_Y - RULER_Y), "ruler")

        maximum = max(0, self.scale * self.horizon - GRID_W)
        if self.player.playing and maximum:
            cursor = self.position * self.scale
            if cursor > self.scroll + GRID_W - 25 or cursor < self.scroll:
                self.scroll = max(0, cursor - 20)
        self.scroll = clamp(self.scroll, 0, maximum)
        step = next((step for step in [0.25, 0.5, 1, 2, 5, 10, 20, 30, 60, 120, 240] if step * self.scale >= 60), 300)
        minor = step / 4
        tick = math.floor((self.scroll / self.scale) / minor)
        ticks = []
        while True:
            at = round(GRID_X + tick * minor * self.scale - self.scroll)
            if at >= W - PAD:
                break
            if at >= GRID_X:
                ticks.append((tick, at))
            tick += 1
        clip_base = g.get_clip()
        g.set_clip((GRID_X, RULER_Y, GRID_W, LANES_END - RULER_Y))
        target = self.drag_target()
        for i in range(TRACK_COUNT):
            y = LANES_Y + i * ROW
            tint = self.c["LANE_SIDE"] if i > 13 else self.c["LANE_ALT"] if i % 2 else self.c["LANE"]
            if target == i:
                tint = blend(tint, self.c["YELLOW"], 0.16)
            g.rect(tint, (GRID_X, y, GRID_W, ROW))
            g.line((41, 43, 51), (GRID_X, y + ROW - 1), (W - PAD, y + ROW - 1))
        for index, at in ticks:
            major = index % 4 == 0
            g.line((61, 63, 74) if major else (36, 38, 46), (at, LANES_Y - (9 if major else 4)), (at, LANES_END))
            if major and at < W - PAD - 21:
                self.text(f"{index * minor:g}s", (at + 5, RULER_Y + 11), "mono", self.c["TEXT"])

        drag = self.drag if self.drag and self.drag.get("moving") else None
        drafts = drag.get("drafts", {}) if drag else {}
        copying = bool(drag and drag.get("copy"))
        for clip in self.project["clips"]:
            asset = self.assets.get(clip["sample"])
            if not asset or (clip["id"] in drafts and not copying):
                continue
            self.draw_clip(clip, asset, clip["id"] in self.sel and not copying)
        for draft in drafts.values():
            asset = self.assets.get(draft["sample"])
            if asset:
                self.draw_clip(draft, asset, True, register=False)
        head = GRID_X + self.position * self.scale - self.scroll
        if GRID_X <= head < W - PAD:
            g.line(self.c["YELLOW"], (round(head), RULER_Y + 1), (round(head), LANES_END), 1)
            g.polygon(self.c["YELLOW"], [(head - 5, RULER_Y + 1), (head + 5, RULER_Y + 1), (head + 5, RULER_Y + 6), (head, RULER_Y + 11),
                               (head - 5, RULER_Y + 6)])
        if drag and drag["kind"] == "marquee":
            box = self.marquee_rect(drag["origin"], self.mouse)
            g.translucent((244, 225, 94, 38), box, 2, border=self.c["YELLOW"])
        if drag and target is not None and drag["kind"] == "tile":
            y = LANES_Y + target * ROW
            sample = drag["asset"]
            start = clamp(self.at(self.mouse[0]), 0, MAX_TIME - min(sample.duration, MAX_TIME))
            pos = self.magnet_start(target, self.snapped(start), min(sample.duration, MAX_TIME))
            x = GRID_X + pos * self.scale - self.scroll
            r = pg.Rect(round(x), y + 2, max(12, round(sample.duration * self.scale)), ROW - 4)
            self.panel(r, blend(rgb(sample.color), (66, 63, 37), 0.45), self.c["YELLOW"], 4)
            self.draw_wave(r.inflate(-4, -2), sample, blend(rgb(sample.color), self.c["BG"], 0.5), 0, sample.duration)
            self.text(f"{sample.name} {sample.duration:.2f}s", (x + 5, y + ROW / 2), "clip", self.c["YELLOW"], r.width - 8)
        g.set_clip(clip_base)

        for i, track in enumerate(TRACKS):
            color = rgb(track["color"])
            y = LANES_Y + ROW * i
            r = pg.Rect(PAD + 1, y, GUTTER - 1, ROW)
            g.rect(blend(self.c["PANEL2"], color, 0.13) if self.active == i else self.c["LANE_SIDE"] if i > 13 else self.c["PANEL2"], r)
            g.line((42, 44, 52), r.bottomleft, r.bottomright)
            if self.active == i:
                g.line(color, (r.x + 1, r.y), (r.x + 1, r.bottom - 1), 2)
            self.text(f"{i + 1:02d}", (PAD + 11, r.centery), "mono", color)
            self.text(self.track_name(i, short=True), (PAD + 34, r.centery), "ui", self.c["TEXT"], 74)
            self.hit(r, "track", i)
            for j, (tag, key) in enumerate((("M", "mute"), ("S", "solo"))):
                state = self.project["mix"][i][key]
                q = pg.Rect(GRID_X - 64 + j * 19, y + 3, 16, 16)
                self.panel(q, self.c["YELLOW"] if state else self.c["PANEL3"], self.c["EDGE"], 4)
                self.text(tag, (q.centerx, q.centery), "mono", self.c["ACCENT_INK"] if state else self.c["MUTED"], align="center")
                self.hit(q, "mix", (i, key))
            q = pg.Rect(GRID_X - 25, y + 3, 19, 16)
            if i > 13:
                self.panel(q, (22, 46, 59), (62, 111, 132), 4)
            self.text("L" if i == 14 else "R" if i == 15 else "ST", q.center, "mono", color if i > 13 else self.c["MUTED"], align="center")
        g.line(self.c["EDGE"], (GRID_X - 1, RULER_Y), (GRID_X - 1, LANES_END))
        foot = LANES_END + 11
        self.text(self.tr("arrangement.linear_timeline"), (PAD + 12, foot), "mono", self.c["MUTED"])
        if self.sel:
            delete = self.tr("arrangement.delete")
            duplicate = self.tr("arrangement.duplicate")
            dx = W - 37 - self.tw("mono", self.tr("arrangement.clips", count=len(self.project["clips"]))) - 40
            self.text(duplicate, (dx, foot), "mono", self.c["YELLOW"], align="right")
            self.hit((dx - self.tw("mono", duplicate) - 4, foot - 9, self.tw("mono", duplicate) + 8, 18), "duplicate")
            ex = dx - self.tw("mono", duplicate) - 22
            self.text(delete, (ex, foot), "mono", self.c["YELLOW"], align="right")
            self.hit((ex - self.tw("mono", delete) - 4, foot - 9, self.tw("mono", delete) + 8, 18), "delete")
            self.text(self.tr("arrangement.selected", count=len(self.sel)),
                      (ex - self.tw("mono", delete) - 22, foot), "mono", self.c["TEXT"], align="right")
        self.text(self.tr("arrangement.clips", count=len(self.project["clips"])), (W - 37, foot), "mono", self.c["MUTED"], align="right")
        if maximum:
            w = max(24, GRID_W * GRID_W / (GRID_W + maximum))
            left = GRID_X + (GRID_W - w) * (self.scroll / maximum)
            g.rect((118, 116, 95), (left, LANES_END + 19, w, 3), 1.5)

    def draw_clip(self, c, asset, chosen, register=True):
        track = c["track"]
        color = rgb(TRACKS[track]["color"])
        if self.project["mix"][track]["mute"]:
            color = blend(color, self.c["PANEL"], 0.53)
        x = GRID_X + c["start"] * self.scale - self.scroll
        r = pg.Rect(round(x), LANES_Y + track * ROW + 2, max(4, round(c["length"] * self.scale) - 1), ROW - 4)
        visible = r.clip(self.g.get_clip())
        if visible.width < 1:
            return
        fill = blend(color, (52, 51, 60), 0.15)
        if chosen:
            fill = blend(fill, (255, 255, 255), 0.18)
        self.panel(r, fill, (250, 250, 250) if chosen else blend(color, self.c["TEXT"], 0.28), 4)
        self.draw_wave(r.inflate(-4, -2), asset, blend(color, self.c["BG"], 0.48), c["offset"], c["length"])
        if r.x >= GRID_X and visible.width > 18:
            label = pg.Rect(r.x + 2, r.y + 2, min(visible.width - 4, self.tw("clip", asset.name) + 7), r.height - 4)
            self.g.rect(blend(color, self.c["TEXT"], 0.09), label, 3)
            self.text(asset.name, (label.x + 3.5, r.centery), "clip", (18, 19, 24), label.width - 5)
        if register:
            self.hit(visible, "clip", (c, r))

    def library_assets(self, group):
        return [a for a in self.assets.values() if a.group and
                (group == "all" or (not a.factory if group == "imports" else a.group == group))]

    def draw_library(self):
        g = self.g
        bottom = PLAYER_Y - 12
        self.panel((PAD, DOCK_Y, W - 2 * PAD, bottom - DOCK_Y), self.c["PANEL"], self.c["EDGE"], self.radius)
        g.rect(self.c["PANEL2"], (PAD + 1, DOCK_Y + 1, LIB_W - 1, bottom - DOCK_Y - 2), self.radius)
        g.line(self.c["EDGE"], (MIDDLE_X, DOCK_Y), (MIDDLE_X, bottom))
        self.text(self.tr("library.title"), (PAD + 13, DOCK_Y + 21), "head", LIB_W - 86)
        self.button((MIDDLE_X - 76, DOCK_Y + 8, 32, 28), "", "file", "folder", icon="folder")
        self.button((MIDDLE_X - 42, DOCK_Y + 8, 32, 28), "", "lib_download", icon="download")
        for i, group in enumerate(GROUPS):
            key = group["id"]
            selected = key == self.group
            y = DOCK_Y + 36 + i * 17
            r = pg.Rect(PAD + 8, y, LIB_W - 17, 15)
            if selected:
                self.panel(r, (57, 52, 39), (101, 87, 50), 6)
            elif r.collidepoint(self.mouse):
                g.rect((42, 43, 50), r, 6)
            g.rect(rgb(group["color"]), (r.x + 9, r.centery - 3.5, 7, 7), 2)
            self.text(self.tr(GROUP_KEYS.get(key, "group.all")), (r.x + 24, r.centery), "ui", self.c["YELLOW"] if selected else self.c["TEXT"], LIB_W - 64)
            self.text(f"{len(self.library_assets(key)):02d}", (r.right - 8, r.centery), "mono", self.c["MUTED"], align="right")
            self.hit(r, "category", key)
        shown = [a for a in self.library_assets(self.group) if self.search.casefold() in a.name.casefold()]
        name = self.tr(GROUP_KEYS.get(self.group, "group.all"))
        self.text(self.tr("library.browser"), (MIDDLE_X + 12, DOCK_Y + 18), "mono", self.c["MUTED"])
        self.text(name, (MIDDLE_X + 12, DOCK_Y + 40), "title")
        self.text(self.tr("library.samples", count=f"{len(shown):02d}"),
                  (MIDDLE_X + 22 + self.tw("title", name), DOCK_Y + 42), "mono", self.c["MUTED"])
        search = pg.Rect(MASTER_X - 246, DOCK_Y + 25, 194, 30)
        self.panel(search, self.c["PANEL3"], self.c["YELLOW"] if self.searching else self.c["EDGE"], 8)
        icons.draw(g, "search", (search.x + 15, search.centery), 15, self.c["YELLOW"] if self.searching else self.c["MUTED"])
        self.text(self.search or self.tr("library.find"), (search.x + 28, search.centery), "ui",
                  self.c["TEXT"] if self.search else self.c["MUTED"], search.width - 36)
        self.hit(search, "search")
        self.button((MASTER_X - 46, DOCK_Y + 25, 32, 30), "", "add", icon="plus")

        border = 7
        cell = (MASTER_X - MIDDLE_X - 24 - border * 3) // 4
        self.lib_scroll = int(clamp(self.lib_scroll, 0, max(0, math.ceil(len(shown) / 4) - 2)))
        start = self.lib_scroll * 4
        preview = self.player.preview_asset
        for i, asset in enumerate(shown[start:start + 8]):
            col, row = i % 4, i // 4
            r = pg.Rect(MIDDLE_X + 12 + col * (cell + border), DOCK_Y + 62 + row * 65, cell, 59)
            tint = rgb(asset.color)
            highlighted = self.sample == asset.id or r.collidepoint(self.mouse)
            self.panel(r, blend(self.c["PANEL2"], tint, 0.14 if highlighted else 0.07), tint if highlighted else blend(self.c["EDGE"], tint, 0.29), 8)
            g.rect(tint, (r.x + 1, r.y + 8, 3, r.height - 16), 1.5)
            self.text(asset.name, (r.x + 11, r.y + 15), "strong", self.c["TEXT"], r.width - 36)
            playing = preview is not None and preview.id == asset.id
            icons.draw(g, "stop" if playing else "play", (r.right - 14, r.y + 15), 14, tint)
            self.draw_wave((r.x + 11, r.y + 31, r.width - 54, 19), asset, tint, bars=True)
            self.text(f"{asset.duration:.2f}s", (r.right - 8, r.bottom - 11), "mono", self.c["MUTED"], align="right")
            self.hit(r, "tile", asset)
        if not shown:
            self.text(self.tr("library.no_match") if self.search else self.tr("library.empty"),
                      (MIDDLE_X + 19, DOCK_Y + 90), "ui", self.c["MUTED"])
        self.text(self.tr("library.hint"), (MIDDLE_X + 12, bottom - 15), "mono", self.c["MUTED"], MASTER_X - MIDDLE_X - 30)
        if len(shown) > 8:
            self.text(self.tr("library.scroll"), (MASTER_X - 12, bottom - 15), "mono", self.c["MUTED"], align="right")
        g.rect(self.c["PANEL3"], (MASTER_X, DOCK_Y + 1, MASTER_W - 1, bottom - DOCK_Y - 2), self.radius)
        g.line(self.c["EDGE"], (MASTER_X, DOCK_Y), (MASTER_X, bottom))
        self.draw_master()

    def draw_master(self):
        g = self.g
        rec_w = max(62, round(self.tw("small", self.tr("master.rec")) + 48))
        # the heading gets whatever is left of the row; it is set in a slightly condensed size so
        # that long translations ("MASTER-AUSGANG", "SORTIE MASTER") fit next to the REC button
        self.text(self.tr("master.title"), (MASTER_X + 13, DOCK_Y + 21), "head", MASTER_W - rec_w - 30)
        self.button((W - PAD - 10 - rec_w, DOCK_Y + 8, rec_w, 28), self.tr("master.rec"), "capture",
                    active=self.player.take is not None, color=(240, 157, 176), tiny=True, icon="rec")
        self.panel((MASTER_X + 10, DOCK_Y + 44, MASTER_W - 20, 88), self.c["PANEL3"], self.c["EDGE"], 8)
        for n, mark in enumerate(("-48", "-24", "-12", "0")):
            self.text(mark, (MASTER_X + 30 + n * 42 + (14 if mark == "0" else 0), DOCK_Y + 64), "mono", self.c["MUTED"])
        for c, level in enumerate(self.player.levels):
            y = DOCK_Y + 75 + c * 14
            self.text("LR"[c], (MASTER_X + 17, y + 4), "mono", self.c["MUTED"])
            for i in range(19):
                tint = (156, 199, 85) if i < 12 else (238, 205, 91) if i < 16 else (249, 121, 90)
                g.rect(tint if i < math.sqrt(level) * 19 else blend(self.c["BG"], tint, 0.28), (MASTER_X + 30 + i * 7, y, 5, 8), 1.5)
        self.text(self.tr("master.stereo_level"), (MASTER_X + 29, DOCK_Y + 114), "mono", self.c["MUTED"])
        cx, cy = W - PAD - 44, DOCK_Y + 82
        self.knob(cx, cy, self.project["master"])
        self.text(self.tr("master.gain"), (cx, DOCK_Y + 120), "mono", self.c["MUTED"], align="center")
        self.hit((cx - 26, cy - 26, 52, 52), "slider", ("master", None))
        g.line(self.c["EDGE"], (MASTER_X + 11, DOCK_Y + 143), (W - PAD - 11, DOCK_Y + 143))
        c = rgb(TRACKS[self.active]["color"])
        self.text(self.tr("master.track", number=f"{self.active + 1:02d}"), (MASTER_X + 13, DOCK_Y + 158), "mono", c)
        self.text(self.track_name(self.active), (W - PAD - 12, DOCK_Y + 158), "ui", self.c["TEXT"], 130, align="right")
        self.slider_line(self.tr("master.volume"), DOCK_Y + 181, self.project["mix"][self.active]["gain"] / 1.5, "gain")
        if self.active < 14:
            self.slider_line(self.tr("master.pan"), DOCK_Y + 203, (self.project["mix"][self.active]["pan"] + 1) / 2, "pan")
        else:
            self.text(self.tr("master.left_only" if self.active == 14 else "master.right_only"), (MASTER_X + 14, DOCK_Y + 203), "mono", c)

    def knob(self, x, y, value):
        g = self.g
        g.circle((13, 14, 17), (x, y), 26)
        for i in range(19):
            a = math.radians(135 + 15 * i)
            g.line(self.c["YELLOW"] if i < value * 18 else self.c["EDGE"], (x + math.cos(a) * 20, y + math.sin(a) * 20),
                   (x + math.cos(a) * 23.5, y + math.sin(a) * 23.5), 2)
        for radius, color in ((18, (78, 76, 84)), (16.8, (38, 37, 44)), (13, (47, 46, 52)), (10, (54, 53, 58))):
            g.circle(color, (x, y), radius)
        a = math.radians(135 + 270 * value)
        tip = (x + math.cos(a) * 15.5, y + math.sin(a) * 15.5)
        g.line(self.c["YELLOW"], (x + math.cos(a) * 6, y + math.sin(a) * 6), tip, 2.6)
        g.circle(self.c["YELLOW"], tip, 1.6)

    def slider_line(self, label, y, value, key):
        g = self.g
        start, end = MASTER_X + 44, W - PAD - 18
        self.text(label, (MASTER_X + 14, y), "mono", self.c["MUTED"])
        g.rect((82, 83, 91), (start, y - 1.5, end - start, 3), 1.5)
        g.rect((176, 164, 92), (start, y - 1.5, value * (end - start), 3), 1.5)
        knob = (start + value * (end - start), y)
        g.circle((120, 108, 44), (knob[0], knob[1] + 1), 7)
        g.circle(self.c["YELLOW"], knob, 6.5)
        self.hit((start - 6, y - 9, end - start + 12, 18), "slider", (key, self.active))

    def draw_player(self):
        """Transport bar. The three button groups are sized to their translated labels and the
        player keeps its own fixed block, so long languages compress the gaps instead of overlapping."""
        g = self.g
        self.panel((PAD, PLAYER_Y, W - 2 * PAD, 60), self.c["PANEL3"], self.c["EDGE"], self.radius)
        y, h = PLAYER_Y + 10, 40
        left_keys = ("transport.exit", "transport.load", "transport.save")
        right_keys = ("transport.clear", "transport.import", "transport.export")
        left_w = [self.button_width(k, h) for k in left_keys]
        right_w = [self.button_width(k, h) for k in right_keys]
        icons_w = (44 + 44 + 44 + 60 + 44 + 44 + 48) + 6 * 5            # seven player buttons
        player_w = 150 + 10 + icons_w                                     # clock + buttons
        gap = 8
        # shrink the gaps when a language needs more room, then give up some button padding
        while sum(left_w) + sum(right_w) + player_w + gap * 6 + 20 > W - 2 * PAD and gap > 4:
            gap -= 1
        avail = W - 2 * PAD - 20 - player_w - gap * 6
        if sum(left_w) + sum(right_w) > avail:                            # very long labels: trim the padding
            extra = sum(left_w) + sum(right_w) - avail
            total = sum(left_w) + sum(right_w)
            left_w = [max(70, round(w - extra * w / total)) for w in left_w]
            right_w = [max(70, round(w - extra * w / total)) for w in right_w]
        x = PAD + 10
        for (key, action, payload, glyph), width in zip(
                (("transport.exit", "exit", None, "exit"), ("transport.load", "file", "load", "load"),
                 ("transport.save", "file", "save", "save")), left_w):
            self.button((x, y, width, h), self.tr(key), action, payload,
                        color=(238, 162, 165) if action == "exit" else self.c["TEXT"], icon=glyph)
            x += width + gap
        x = W // 2 - player_w / 2                                         # centred player block
        self.panel((x, y, 150, h), self.c["PANEL3"], self.c["EDGE"], 9)
        self.text(time_label(self.position), (x + 75, y + h / 2), "clock", self.c["YELLOW"], align="center")
        x += 150 + 10
        for glyph, width, action, payload in (("to_start", 44, "seek", "start"), ("back", 44, "seek", -5),
                                              ("stop", 44, "stop", None),
                                              ("pause" if self.player.playing else "play", 60, "play", None),
                                              ("forward", 44, "seek", 5), ("to_end", 44, "seek", "end"),
                                              ("loop", 48, "loop", None)):
            self.button((x, y, width, h), "", action, payload,
                        active=action == "play" or (action == "loop" and self.player.loop), icon=glyph)
            x += width + 5
        x = W - PAD - 10 - (sum(right_w) + gap * 2)
        for (key, action, payload, glyph), width in zip(
                (("transport.clear", "clear", None, "trash"), ("transport.import", "file", "import", "import"),
                 ("transport.export", "menu", "export", "export")), right_w):
            self.button((x, y, width, h), self.tr(key), action, payload,
                        color=self.c["YELLOW"] if action == "menu" else self.c["TEXT"], icon=glyph)
            x += width + gap
        status_y = H - 15
        g.circle(self.c["YELLOW"] if self.player.playing else (160, 193, 96), (PAD + 5, status_y), 3.5)
        label = self.tr("transport.playing" if self.player.playing else "transport.ready")
        self.text(label, (PAD + 15, status_y), "mono", self.c["MUTED"], 170)
        self.text(self.status, (PAD + 24 + self.tw("mono", label) + 14, status_y), "mono", self.c["TEXT"], W - 360)
        self.text(self.tr("transport.mix_length", seconds=f"{self.end:.2f}"), (W - PAD, status_y), "mono", self.c["MUTED"], align="right")

    def track_name(self, index, short=False):
        """Label of a track lane: 'Channel N' (translated); the L/R lanes keep their names."""
        if index >= 14:
            return self.tr("track.left_short" if index == 14 else "track.right_short") if short \
                else self.tr("track.left" if index == 14 else "track.right")
        return self.tr("track.channel", number=index + 1)

    def draw_menu(self):
        if self.menu == "demos":
            x, y, w = 545, 70, 220
            options = [(name, "demo", i) for i, name in enumerate(DEMOS)]
        elif self.menu == "themes":
            x, y = 545 + 104 + 8 + 124 + 8, 70
            labels = [(self.tr(t["name_key"]), "theme", t["id"]) for t in THEMES]
            w = max(220, max(self.tw("strong", label) for label, _a, _c in labels) + 64)
            options = labels
        elif self.menu == "languages":
            x, y = 545 + 104 + 8, 70
            options = [(f"{native}  ·  {name}", "language", code) for code, name, native in available()]
            w = max(190, max(self.tw("strong", label) for label, _a, _c in options) + 58)
        else:
            x, y, w = W - PAD - 220, PLAYER_Y - 78, 220
            options = [(self.tr("menu.export.composition"), "file", "export"),
                       (self.tr("menu.export.sample"), "file", "sample")]
        self.g.rect(self.c["SHADOW"], (x, y + 3, w, 10 + 32 * len(options)), 10)
        self.panel((x, y, w, 10 + 32 * len(options)), self.c["PANEL2"], (82, 84, 98), 10)
        for i, (label, action, payload) in enumerate(options):
            r = pg.Rect(x + 5, y + 5 + i * 32, w - 10, 30)
            if r.collidepoint(self.mouse):
                self.g.rect((62, 57, 38), r, 7)
            if action == "theme" and payload == self.theme_id:
                self.g.rect(self.c["YELLOW"], (r.x + 9, r.centery - 4, 8, 8), 4)
            if action == "language" and payload == self.lang.code:
                self.g.rect(self.c["YELLOW"], (r.x + 9, r.centery - 4, 8, 8), 4)
            self.text(label, (r.x + (26 if action in ("language", "theme") else 10), r.centery), "strong")
            self.hit(r, action, payload)

    # ---- sample library: offer, download progress, import progress ----

    def offer_library(self, force=False):
        """Suggest downloading the full CC0 library (user may decline). `force` reopens it."""
        settings = i18n.load_settings()
        saved = settings.get("offer_samples")
        if saved is True and settings.get("offer_version") != 2:
            # older builds stored "true" even when the user only pressed CANCEL, so it is not a
            # deliberate choice: forget it once and offer the library again
            settings.update(offer_samples=False, offer_version=2)
            i18n.save_settings(settings)
            saved = False
        if not force and (self.offer_shown or saved is True):
            return
        self.offer_shown = True
        entries = samples_needed()
        if not entries:
            return
        size = human_size(samplelib.total_bytes(entries))
        self.dialog = {"kind": "offer", "title": self.tr("offer.title"),
                       "lines": wrap_text(self.tr("offer.body", count=len(entries), size=size), 74),
                       "action": self.tr("offer.download"), "checked": False}

    def start_download(self):
        entries = samples_needed()
        if not entries:
            self.status = self.tr("status.library_complete")
            return
        self.dialog = None
        self.download = Downloader(entries).start()
        self.status = self.tr("status.downloading", count=len(entries))

    def poll_background(self):
        """Move the download/import forward between frames; called from the main loop."""
        if self.download is not None:
            st = self.download.state
            if st["finished"]:
                self.download = None
                if st["ok"]:
                    data = i18n.load_settings()
                    data.update(offer_samples=False, offer_version=2)
                    i18n.save_settings(data)
                    self.status = self.tr("status.library_complete")
                    self.start_import(samplelib.scan_library_files(samplelib.library_dir()))
                else:
                    self.status = self.tr("status.download_failed", error=st["error"])
        if self.importer is not None:
            st = self.importer.state
            if st["finished"]:
                self.importer = None
                self.status = self.tr("status.import_progress", done=st["done"], total=st["total"])

    def start_import(self, paths):
        """Decode files in the background (never blocks the UI) and add them to the library."""
        if not paths:
            return
        self.import_total = len(paths)
        self.importer = Importer(paths, batch_cb=self.take_imported, finished_cb=self.import_finished,
                                 classify=self.classify_path).start()
        self.status = self.tr("status.import_started", count=len(paths))

    def classify_path(self, path):
        cat = classify_sample(path)
        return ("drums" if cat in {"kick", "snare", "clap", "hat", "perc"} else "bass" if cat == "bass" else
                "keys" if cat == "chord" else "synth" if cat in {"lead", "pad", "pluck"} else
                "fx" if cat == "fx" else "vox" if cat == "vox" else "imports")

    def take_imported(self, items):
        for _path, asset in items:
            self.assets[asset.id] = asset

    def import_finished(self, ok, message):
        self.dirty = True
        if not ok and message != "stopped":
            self.status = self.tr("status.failed", error=message)

    def draw_progress(self, rect, fraction, label, detail):
        g = self.g
        x, y, w, h = rect
        self.panel((x, y, w, h), self.c["PANEL3"], self.c["EDGE"], 7)
        fill = max(2, round((w - 4) * clamp(fraction, 0, 1)))
        g.rect(self.c["YELLOW"], (x + 2, y + 2, fill, h - 4), 5)
        self.text(label, (x, y - 20), "strong")
        self.text(detail, (x + w, y - 20), "mono", self.c["MUTED"], align="right")

    def draw_task_overlay(self):
        """Small floating progress window while downloading or importing."""
        if self.download is None and self.importer is None:
            return
        g = self.g
        st = self.download.state if self.download is not None else self.importer.state
        total = max(1, st["total"])
        if self.download is not None:
            fraction = st["bytes"] / max(1, st["bytes_total"])
            label = self.tr("status.downloading", count=total)
            detail = f"{st['done']}/{total}  ·  {human_size(st['bytes'])} / {human_size(st['bytes_total'])}"
        else:
            fraction = st["done"] / total
            label = self.tr("status.import_started", count=total)
            detail = f"{st['done']}/{total}" + (f"  ·  {st['current'][:28]}" if st["current"] else "")
        w = 420
        x, y = W // 2 - w // 2, TOP + 20
        self.draw_progress((x, y, w, 18), fraction, label, detail)

    def draw_dialog(self):
        self.hits = []
        self.g.shade((9, 9, 14, 193))
        d = self.dialog
        r = pg.Rect(W // 2 - 300, H // 2 - 140, 600, 280)
        self.g.rect(self.c["SHADOW"], r.move(0, 6), 16)
        self.panel(r, self.c["PANEL2"], (78, 80, 94), 16)
        self.text(d["title"], (r.x + 24, r.y + 32), "title", self.c["YELLOW"], r.width - 56)
        y = r.y + 70
        for line in d.get("lines", []):
            self.text(line, (r.x + 24, y), "ui", self.c["TEXT"], r.width - 48)
            y += 26
        if "input" in d:
            ir = pg.Rect(r.x + 22, y + 9, r.width - 44, 36)
            self.panel(ir, (16, 17, 22), self.c["YELLOW"], 9)
            self.text(d["input"] or self.tr("dialog.type_path"), (ir.x + 12, ir.centery), "body", self.c["TEXT"], ir.width - 24)
        if d.get("kind") == "offer":
            # checkbox "do not offer again"
            box = pg.Rect(r.x + 24, r.bottom - 78, 16, 16)
            self.panel(box, self.c["YELLOW"] if d["checked"] else self.c["PANEL3"], self.c["EDGE"], 4)
            if d["checked"]:
                icons.draw(self.g, "check", box.center, 11, self.c["ACCENT_INK"])
            self.text(self.tr("offer.again"), (box.right + 10, box.centery), "ui", self.c["TEXT"])
            self.hit((box.x - 6, box.y - 8, 300, 32), "offer_toggle")
        self.button((r.right - 214, r.bottom - 54, 88, 36), self.tr("dialog.cancel"), "cancel", tiny=True)
        self.button((r.right - 118, r.bottom - 54, 96, 36), d.get("action", self.tr("dialog.ok")), "confirm", active=True, tiny=True)

    # ---- interaction ----

    def drag_target(self):
        if not self.drag or not self.drag.get("moving") or self.drag["kind"] != "tile":
            return None
        return self.lane_at(self.mouse[1]) if self.in_lanes(self.mouse) else None

    def commit_clips(self, clips, message):
        self.write({**self.project, "clips": clips})
        self.status = message

    def duplicate(self):
        group = self.selected_clips()
        if not group:
            return
        first, last = min(c["start"] for c in group), max(clip_end(c) for c in group)
        shift = min(last - first, MAX_TIME - last)
        copies = [{**c, "id": uuid.uuid4().hex, "start": c["start"] + shift} for c in group]
        self.commit_clips([*self.project["clips"], *copies], self.tr("status.duplicated", count=len(copies)))
        self.set_selection({c["id"] for c in copies}, anchor=copies[0]["id"])

    def delete(self):
        if not self.sel:
            return
        count = len(self.sel)
        gone = set(self.sel)
        self.commit_clips([c for c in self.project["clips"] if c["id"] not in gone],
                          self.tr("status.removed", count=count))
        self.sel = set()

    def copy_selection(self, cut=False):
        group = self.selected_clips()
        if not group:
            return
        self.clipboard = [dict(c) for c in group]
        if cut:
            self.delete()
            self.status = self.tr("status.cut", count=len(group))
        else:
            self.status = self.tr("status.copied", count=len(group))

    def paste(self):
        if not self.clipboard:
            self.status = self.tr("status.nothing_to_paste")
            return
        first = min(c["start"] for c in self.clipboard)
        last = max(clip_end(c) for c in self.clipboard)
        low = min(c["track"] for c in self.clipboard)
        high = max(c["track"] for c in self.clipboard)
        dt = clamp(self.position - first, -first, MAX_TIME - last)
        dtrack = clamp(self.active - low, -low, TRACK_COUNT - 1 - high)
        copies = [{**c, "id": uuid.uuid4().hex, "start": c["start"] + dt, "track": c["track"] + dtrack}
                  for c in self.clipboard if c["sample"] in self.assets]
        self.commit_clips([*self.project["clips"], *copies], self.tr("status.pasted", count=len(copies), seconds=f"{self.position:.2f}"))
        self.set_selection({c["id"] for c in copies}, anchor=copies[0]["id"] if copies else None)

    def group_drafts(self, pos):
        """Where the selected clips land for the current pointer position (time and track deltas)."""
        d = self.drag
        group = [c for c in self.project["clips"] if c["id"] in self.sel]
        if not group:
            return {}
        lead = self.clip_by_id(d["id"]) or group[0]
        dt = (pos[0] - d["origin"][0]) / self.scale
        dt = self.snapped(lead["start"] + dt) - lead["start"]
        dt = clamp(dt, -min(c["start"] for c in group), MAX_TIME - max(clip_end(c) for c in group))
        dtrack = self.lane_at(pos[1]) - self.lane_at(d["origin"][1])
        dtrack = clamp(dtrack, -min(c["track"] for c in group), TRACK_COUNT - 1 - max(c["track"] for c in group))
        d["delta"] = (dt, dtrack)
        return {c["id"]: {**c, "start": c["start"] + dt, "track": c["track"] + dtrack} for c in group}

    def on_mouse_down(self, pos):
        self.mouse = pos
        hit = next(((r, action, arg) for r, action, arg in reversed(self.hits) if r.collidepoint(pos)), None)
        if self.searching and (not hit or hit[1] != "search"):
            self.searching = False
            pg.key.stop_text_input()
        if self.menu and (not hit or hit[1] not in {"demo", "language", "theme", "file", "menu"}):
            self.menu = None
            return
        mods = pg.key.get_mods()
        ctrl, shift = bool(mods & (pg.KMOD_CTRL | pg.KMOD_META)), bool(mods & pg.KMOD_SHIFT)
        if not hit:
            if not self.dialog and self.in_lanes(pos):
                # empty space in the timeline: start a frame selection (Ctrl / Shift keep the current one)
                self.active = self.lane_at(pos[1])
                keep = ctrl or shift
                self.drag = {"kind": "marquee", "origin": pos, "moving": False, "base": set(self.sel) if keep else set()}
                if not keep:
                    self.sel = set()
            return
        _, action, arg = hit
        if action == "tile":
            asset = arg
            self.sample = asset.id
            token, now = ("tile", asset.id), time.monotonic()
            if self.last_click[0] == token and now - self.last_click[1] < 0.42:
                self.audition(asset)
                self.last_click = (None, 0)
                return
            self.last_click = (token, now)
            self.drag = {"kind": "tile", "origin": pos, "asset": asset, "moving": False}
            return
        if action == "clip":
            clip, rect = arg
            cid, asset = clip["id"], self.assets[clip["sample"]]
            already = cid in self.sel
            token, now = ("clip", cid), time.monotonic()
            if not ctrl and not shift and self.last_click[0] == token and now - self.last_click[1] < 0.42:
                self.select_clip(clip)
                self.audition(asset, clip)
                self.last_click = (None, 0)
                return
            self.last_click = (token, now)
            if shift and self.anchor and (anchor := self.clip_by_id(self.anchor)):
                ids = self.range_ids(anchor, clip)
                self.set_selection(self.sel | ids if ctrl else ids)
            elif ctrl:
                self.anchor = cid  # Explorer rule: the last clicked clip is the anchor for Shift
                if not already:
                    self.set_selection(self.sel | {cid}, anchor=cid)
            elif not already:
                self.select_clip(clip)
            else:
                self.anchor = cid
            self.active = clip["track"]
            self.drag = {"kind": "clip", "origin": pos, "id": cid, "clip": clip, "asset": asset, "moving": False,
                         "toggle_off": ctrl and already, "collapse": not ctrl and not shift and already and len(self.sel) > 1}
            edge = min(abs(pos[0] - rect.x), abs(pos[0] - rect.right))
            if already and not ctrl and not shift and rect.width > 12 and edge <= 5:
                self.drag.update(kind="trim", side="left" if abs(pos[0] - rect.x) <= 5 else "right")
            return
        if action == "slider":
            key, track = arg
            self.drag = {"kind": "slider", "key": key, "track": track, "origin": pos, "before": self.project, "moving": False}
            if key != "master":
                self.on_motion(pos)
            return
        self.dispatch(action, arg)

    def on_motion(self, pos):
        self.mouse = pos
        d = self.drag
        if not d:
            return
        if d["kind"] == "slider":
            new = copy.deepcopy(self.project)
            if d["key"] == "master":
                value = clamp(d["before"]["master"] + (d["origin"][1] - pos[1]) / 130, 0, 1)
                if value == new["master"]:
                    return
                new["master"] = value
            else:
                ratio = clamp((pos[0] - MASTER_X - 44) / (W - PAD - 18 - MASTER_X - 44), 0, 1)
                new["mix"][d["track"]][d["key"]] = ratio * 1.5 if d["key"] == "gain" else ratio * 2 - 1
            self.write(new, record=False)
            d["moving"] = True
            return
        if math.dist(pos, d["origin"]) >= 4:
            d["moving"] = True
            self.last_click = (None, 0)
        if not d["moving"]:
            return
        if d["kind"] == "marquee":
            ids = self.marquee_ids(d["origin"], pos)
            self.sel = d["base"] | ids
        elif d["kind"] == "clip":
            d["copy"] = bool(pg.key.get_mods() & (pg.KMOD_CTRL | pg.KMOD_META))
            # preview the magnetic position: the clip never shows on top of a neighbour
            d["drafts"] = self.magnet_group(self.group_drafts(pos))
        elif d["kind"] == "trim":
            c = dict(d["clip"])
            shift = self.snapped((pos[0] - d["origin"][0]) / self.scale)
            least = min(c["length"], 0.035)
            if d["side"] == "left":
                delta = clamp(shift, -min(c["offset"], c["start"]), c["length"] - least)
                c.update(start=c["start"] + delta, offset=c["offset"] + delta, length=c["length"] - delta)
            else:
                c["length"] = clamp(c["length"] + shift, least, min(d["asset"].duration - c["offset"], MAX_TIME - c["start"]))
            d["drafts"] = {c["id"]: c}

    def on_mouse_up(self, pos):
        self.on_motion(pos)
        d = self.drag
        self.drag = None
        if not d:
            return
        if not d["moving"]:
            if d["kind"] in ("clip", "trim"):
                if d.get("toggle_off"):
                    self.set_selection(self.sel - {d["id"]})
                    if not self.sel:
                        self.status = self.tr("status.selection_cleared")
                elif d.get("collapse"):
                    self.select_clip(d["clip"])
            return
        if d["kind"] == "slider":
            self.history = [*self.history[-69:], d["before"]]
            self.future = []
        elif d["kind"] == "marquee":
            self.set_selection(self.sel)
            if not self.sel:
                self.status = self.tr("status.nothing_in_frame")
        elif d["kind"] == "trim" and d.get("drafts"):
            trimmed = next(iter(d["drafts"].values()))
            self.commit_clips([trimmed if c["id"] == trimmed["id"] else c for c in self.project["clips"]],
                              self.tr("status.trimmed", seconds=f"{trimmed['length']:.2f}"))
        elif d["kind"] == "tile":
            if self.in_lanes(pos):
                # the sample starts where the pointer is, never before the lane start
                start = clamp(self.at(pos[0]), 0, MAX_TIME - min(d["asset"].duration, MAX_TIME))
                self.place(d["asset"], self.lane_at(pos[1]), start)
        elif d["kind"] == "clip":
            drafts = d.get("drafts") or {}
            dt, dtrack = d.get("delta", (0, 0))
            if not drafts or not self.in_lanes(pos) or (not d.get("copy") and dt == 0 and dtrack == 0):
                return
            drafts = self.magnet_group(drafts)
            if d.get("copy"):
                copies = [{**c, "id": uuid.uuid4().hex} for c in drafts.values()]
                self.commit_clips([*self.project["clips"], *copies], self.tr("status.copied_group", count=len(copies)))
                self.set_selection({c["id"] for c in copies}, anchor=copies[0]["id"])
            else:
                self.commit_clips([drafts.get(c["id"], c) for c in self.project["clips"]],
                                  self.tr("status.moved", count=len(drafts), dt=f"{dt:+.2f}",
                                          tracks=self.tr("status.moved_tracks", dtrack=dtrack) if dtrack else "."))
                self.set_selection(set(drafts))

    def on_mouse_wheel(self, event):
        if self.dialog or self.menu:
            return
        x, y = self.mouse
        if MIDDLE_X <= x < MASTER_X and DOCK_Y <= y < PLAYER_Y:
            self.lib_scroll = max(0, self.lib_scroll - event.y)
        elif GRID_X <= x and RULER_Y <= y < LANES_END:
            if pg.key.get_mods() & pg.KMOD_CTRL:
                self.zoom = clamp(self.zoom * 1.25 ** event.y, 0.5, 4)
            else:
                self.scroll -= (event.x or event.y) * 92

    def ask(self, title, lines, action, run, value=None):
        self.menu = None
        self.dialog = {"title": title, "lines": lines, "action": action, "run": run}
        if value is not None:
            self.dialog["input"] = value
            pg.key.start_text_input()

    def choose_file(self, mode):
        if mode == "sample" and self.sample not in self.assets:
            self.status = self.tr("status.select_sample_first")
            return
        suffix = ".wham" if mode == "save" else ".wav"
        label = self.assets[self.sample].name if mode == "sample" else self.project["title"]
        default = name_for_file(label) + suffix if mode in {"save", "export", "sample"} else ""
        title = self.tr(PICKER_KEYS[mode])
        paths = native_picker(mode, title, default)
        if paths is None:
            self.ask(title, [self.tr("picker.unavailable")], self.tr("dialog.ok"),
                     lambda path: self.use_files(mode, [path]), default)
        elif paths:
            self.use_files(mode, paths)

    def describe_error(self, exc):
        """Translate known audio/project errors; anything else is shown as is."""
        key = ERROR_KEYS.get(str(exc))
        if key == "error.sample_width":
            return self.tr(key, count=str(exc).split(":")[1].split()[0])
        return self.tr(key) if key else str(exc)

    def use_files(self, mode, paths):
        try:
            path = Path(paths[0]).expanduser()
            if mode == "folder":
                if not path.is_dir():
                    raise ValueError("Enter a valid folder path.")
                self.import_files(sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS))
            elif mode == "import":
                self.import_files(paths)
            elif mode == "load":
                self.reset(*load_project(path))
                self.status = self.tr("status.opened", title=self.project["title"])
            elif mode == "save":
                save_project(path if path.suffix else path.with_suffix(".wham"), self.project, self.assets)
                self.dirty = False
                self.status = self.tr("status.saved")
            elif mode == "export":
                export_mix(path if path.suffix else path.with_suffix(".wav"), self.project, self.assets)
                self.status = self.tr("status.exported")
            else:
                write_wave(os.fspath(path if path.suffix else path.with_suffix(".wav")), RATE, [self.assets[self.sample].data])
                self.status = self.tr("status.exported_sample")
        except (ValueError, TypeError, OSError, KeyError, RuntimeError, EOFError) as exc:
            self.status = self.tr("status.failed", error=self.describe_error(exc))

    def import_files(self, files, target=None):
        """Import files through the background importer: the desk stays responsive and shows progress."""
        files = [Path(f).expanduser() for f in files]
        if target is not None and len(files) == 1:
            # a single dropped file: place it where it was dropped (fast path, one decode)
            try:
                asset = import_sample(files[0])
                self.assets[asset.id] = asset
                self.dirty = True
                self.place(asset, *target)
                return
            except (ValueError, OSError, RuntimeError, EOFError) as exc:
                self.status = self.tr("status.failed", error=self.describe_error(exc))
                return
        paths = [f for f in files if f.is_file()]
        if not paths:
            self.status = self.tr("status.no_files")
            return
        self.start_import(paths)

    def finish_capture(self):
        data = self.player.finish_capture()
        if data is None:
            self.status = self.tr("status.no_capture")
            return
        name = self.tr("take.name", number=f"{self.take_number:02d}")
        self.take_number += 1
        sample = Asset(uuid.uuid4().hex, name, "imports", "WAV", "#ed839b", data)
        self.assets[sample.id] = sample
        self.group, self.search, self.lib_scroll, self.sample = "imports", "", 0, sample.id
        self.dirty = True
        self.status = self.tr("status.take_added", name=name)

    def dispatch(self, action, arg=None):
        if action == "cancel":
            d = self.dialog
            self.dialog = None
            pg.key.stop_text_input()
            if d and d.get("kind") == "offer":
                data = i18n.load_settings()
                data["offer_samples"] = bool(d.get("checked", False))   # ticked = do not offer again
                data["offer_version"] = 2
                i18n.save_settings(data)
        elif action == "offer_toggle":
            if self.dialog and self.dialog.get("kind") == "offer":
                self.dialog["checked"] = not self.dialog["checked"]
        elif action == "confirm":
            d = self.dialog
            self.dialog = None
            pg.key.stop_text_input()
            if d and d.get("kind") == "offer":
                data = i18n.load_settings()
                data["offer_samples"] = bool(d.get("checked", False))   # ticked = do not offer again
                data["offer_version"] = 2
                i18n.save_settings(data)
                self.start_download()
            elif "input" in d:
                if d["input"].strip():
                    d["run"](d["input"].strip())
            else:
                d["run"]()
        elif action == "menu":
            self.menu = None if self.menu == arg else arg
        elif action == "new_project":
            self.ask(self.tr("dialog.new.title"), [self.tr("dialog.new.body")], self.tr("dialog.new.action"),
                     self.new_project, self.tr("header.untitled"))
            if self.dialog:
                self.dialog["fresh"] = True
        elif action == "demo":
            self.menu = None

            def use_demo():
                self.reset(*demo_project(arg))
                self.status = self.tr("status.loaded_demo", title=self.project["title"])
            if self.dirty:
                self.ask(self.tr("dialog.load_demo.title"), [self.tr("dialog.load_demo.body")], self.tr("dialog.load_demo.action"), use_demo)
            else:
                use_demo()
        elif action == "theme":
            self.menu = None
            self.apply_theme(arg)
            self.status = self.tr("status.theme_set", theme=self.tr(next(t["name_key"] for t in THEMES if t["id"] == arg)))
        elif action == "language":
            self.menu = None
            if self.lang.select(arg):
                self.text_cache.clear()
                self.fit_cache.clear()
                self.lang.remember()
                self.pg_caption()
                self.status = (self.tr("status.no_audio") if self.audio_failed else self.tr("status.hint"))
        elif action == "rename":
            self.ask(self.tr("dialog.rename.title"), [self.tr("dialog.rename.body")], self.tr("dialog.rename.action"),
                     lambda name: self.write({**self.project, "title": name[:96]}), self.project["title"])
        elif action == "help":
            self.ask(self.tr("dialog.help.title"), [self.tr(f"dialog.help.{n}") for n in range(1, 7)]
                     + [self.tr("dialog.help.samples")],
                     self.tr("dialog.ok"), lambda: None)
        elif action == "lib_download":
            self.offer_library(force=True)
        elif action == "file":
            self.menu = None
            if arg == "load" and self.dirty:
                self.ask(self.tr("dialog.load.title"), [self.tr("dialog.load.body")], self.tr("dialog.load.action"), lambda: self.choose_file(arg))
            else:
                self.choose_file(arg)
        elif action == "exit":
            self.ask(self.tr("dialog.exit.title"), [self.tr("dialog.exit.body")], self.tr("dialog.exit.action"), lambda: setattr(self, "running", False))
        elif action == "clear":
            def clear():
                if self.player.take is not None:
                    self.finish_capture()
                self.player.stop()
                self.write({**self.project, "clips": []})
                self.sel = set()
                self.scroll = 0
                self.status = self.tr("status.cleared")
            self.ask(self.tr("dialog.clear.title"), [self.tr("dialog.clear.body")], self.tr("dialog.clear.action"), clear)
        elif action == "category":
            self.group, self.search, self.lib_scroll = arg, "", 0
        elif action == "search":
            self.searching = True
            pg.key.start_text_input()
        elif action == "snap":
            self.snap = not self.snap
        elif action == "zoom":
            self.zoom = clamp(self.zoom * 1.25 ** arg, 0.5, 4)
        elif action == "fit":
            self.zoom, self.scroll = 1, 0
        elif action == "track":
            self.active = arg
            if not pg.key.get_mods() & (pg.KMOD_CTRL | pg.KMOD_SHIFT):
                self.sel = set()
        elif action == "mix":
            i, key = arg
            project = copy.deepcopy(self.project)
            project["mix"][i][key] = not project["mix"][i][key]
            self.write(project)
            self.active = i
        elif action == "ruler":
            self.player.seek(self.at(self.mouse[0]))
        elif action == "seek":
            self.player.seek(0 if arg == "start" else project_end(self.project) if arg == "end"
                             else clamp(self.position + arg, 0, project_end(self.project)))
        elif action == "play":
            if not self.project["clips"]:
                self.status = self.tr("status.empty_arrangement")
            else:
                self.player.toggle()
        elif action == "stop":
            if self.player.take is not None:
                self.finish_capture()
            self.player.stop()
        elif action == "capture":
            if self.player.take is not None:
                self.finish_capture()
            elif not self.player.backend:
                self.status = self.tr("status.need_audio_to_record")
            elif self.project["clips"] or self.player.preview:
                self.player.start_capture()
                if not self.player.playing and not self.player.preview:
                    self.player.toggle()
                self.status = self.tr("status.recording")
            else:
                self.status = self.tr("status.nothing_to_record")
        elif action == "loop":
            self.player.loop = not self.player.loop
        elif action == "add" and self.sample in self.assets:
            self.place(self.assets[self.sample], self.active, self.position)
        elif action == "delete":
            self.delete()
        elif action == "duplicate":
            self.duplicate()

    def on_key(self, event):
        key = event.key
        if self.dialog:
            if key == pg.K_ESCAPE:
                self.dispatch("cancel")
            elif key in (pg.K_RETURN, pg.K_KP_ENTER):
                self.dispatch("confirm")
            elif key == pg.K_BACKSPACE and "input" in self.dialog:
                if self.dialog.get("fresh"):
                    self.dialog["input"], self.dialog["fresh"] = "", False
                else:
                    self.dialog["input"] = self.dialog["input"][:-1]
            return
        if self.searching:
            if key == pg.K_BACKSPACE:
                self.search = self.search[:-1]
            elif key in (pg.K_ESCAPE, pg.K_RETURN, pg.K_KP_ENTER):
                self.searching = False
                pg.key.stop_text_input()
            return
        ctrl = event.mod & (pg.KMOD_CTRL | pg.KMOD_META)
        if ctrl:
            if key == pg.K_s:
                self.dispatch("file", "save")
            elif key == pg.K_o:
                self.dispatch("file", "load")
            elif key == pg.K_a:
                self.set_selection({c["id"] for c in self.project["clips"]})
                if not self.sel:
                    self.status = self.tr("status.arrangement_is_empty")
            elif key == pg.K_d:
                self.duplicate()
            elif key == pg.K_c:
                self.copy_selection()
            elif key == pg.K_x:
                self.copy_selection(cut=True)
            elif key == pg.K_v:
                self.paste()
            elif key == pg.K_z:
                redo = bool(event.mod & pg.KMOD_SHIFT)
                src, other = (self.future, self.history) if redo else (self.history, self.future)
                if src:
                    other.append(self.project)
                    self.write(src.pop(), record=False)
                    self.status = self.tr("status.redone" if redo else "status.undone")
            elif key == pg.K_y:
                if self.future:
                    self.history.append(self.project)
                    self.write(self.future.pop(), record=False)
                    self.status = self.tr("status.redone")
            return
        if key == pg.K_ESCAPE:
            self.menu, self.sel = None, set()
        elif key == pg.K_SPACE:
            self.dispatch("play")
        elif key == pg.K_HOME:
            self.player.seek(0)
        elif key in (pg.K_LEFT, pg.K_RIGHT):
            self.player.seek(clamp(self.position + (-1 if key == pg.K_LEFT else 1), 0, project_end(self.project)))
        elif key in (pg.K_DELETE, pg.K_BACKSPACE):
            self.delete()
        elif key == pg.K_h:
            self.dispatch("help")
        elif key == pg.K_i:
            self.dispatch("file", "import")

    def handle(self, event):
        if event.type == pg.QUIT:
            self.dispatch("exit") if self.dirty else setattr(self, "running", False)
        elif event.type == pg.KEYDOWN:
            self.on_key(event)
        elif event.type == pg.TEXTINPUT:
            if self.dialog and "input" in self.dialog:
                if self.dialog.get("fresh") and event.text:
                    self.dialog["input"] = event.text          # first keystroke replaces the prefilled name
                    self.dialog["fresh"] = False
                else:
                    self.dialog["input"] = (self.dialog["input"] + event.text)[:512]
            elif self.searching:
                self.search = (self.search + event.text)[:96]
                self.lib_scroll = 0
        elif event.type == pg.MOUSEBUTTONDOWN and event.button == 1:
            self.on_mouse_down(self.g.logical(event.pos))
        elif event.type == pg.MOUSEBUTTONUP and event.button == 1:
            self.on_mouse_up(self.g.logical(event.pos))
        elif event.type == pg.MOUSEMOTION:
            self.on_motion(self.g.logical(event.pos))
        elif event.type == pg.MOUSEWHEEL:
            self.on_mouse_wheel(event)
        elif event.type == pg.DROPFILE and not self.dialog:
            x, y = self.mouse
            if str(event.file).lower().endswith((".wham", ".json")):
                if self.dirty:
                    self.ask(self.tr("dialog.load.title"), [self.tr("dialog.load.body")], self.tr("dialog.load_drop.action"),
                             lambda: self.use_files("load", [event.file]))
                else:
                    self.use_files("load", [event.file])
            else:
                target = (self.lane_at(y), self.at(x)) if self.in_lanes((x, y)) else None
                self.import_files([event.file], target)

    first_frame = True

    def needs_frame(self, events):
        p = self.player
        busy = (events or p.playing or p.preview_asset is not None or p.take is not None or self.drag is not None
                or max(p.levels) > 0.002)
        return busy or time.monotonic() - self.last_draw > 0.5

    def run(self):
        try:
            while self.running:
                events = pg.event.get()
                for event in events:
                    self.handle(event)
                self.player.tick()
                self.poll_background()
                if self.download is not None or self.importer is not None:
                    self.needs_frame_flag = True
                if self.first_frame or self.needs_frame(events) or self.download is not None or self.importer is not None:
                    self.draw()
                    pg.display.flip()
                    self.last_draw = time.monotonic()
                    self.first_frame = False
                self.clock.tick(60)
        finally:
            self.player.close()
            pg.quit()


def main():
    languages = Languages()  # picks up WHAM_LANG / saved settings / system locale for the help text too
    parser = argparse.ArgumentParser(description=languages.tr("cli.description"))
    parser.add_argument("--project", type=Path, help=languages.tr("cli.project"))
    parser.add_argument("--library", type=Path, help=languages.tr("cli.library"))
    parser.add_argument("--midi", type=Path, help=languages.tr("cli.midi"))
    parser.add_argument("--empty", action="store_true", help=languages.tr("cli.empty"))
    parser.add_argument("--demo", type=int, choices=range(1, len(DEMOS) + 1), default=1, help=languages.tr("cli.demo"))
    parser.add_argument("--lang", "--language", dest="lang", help=languages.tr("cli.lang"))
    args = parser.parse_args()
    if args.project:
        project, assets = load_project(args.project)
    elif args.empty or args.midi:
        project, assets = blank_project(), dict(factory_bank())
    else:
        project, assets = demo_project(args.demo - 1)
    app = DeskApp(project, assets, language=args.lang)
    app.offer_library()
    if args.library:
        app.use_files("folder", [args.library])
    if args.midi:
        app.import_files([args.midi], (0, 0))
    app.run()
