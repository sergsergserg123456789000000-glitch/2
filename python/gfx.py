"""Resolution-independent, anti-aliased drawing for the desk.

The interface is laid out on a fixed logical canvas (1380 x 860). A Canvas maps those logical
coordinates to the real pixels of the window, so nothing is ever bitmap-stretched: shapes and text
are rendered directly at the window's resolution. Rounded rectangles, circles, slanted lines and
polygons are drawn with anti-aliased edges (pygame.gfxdraw); straight horizontal and vertical lines
stay pixel-aligned so grids remain crisp.
"""

import base64
import io
import json
import math
from functools import lru_cache
from pathlib import Path

import pygame as pg
from pygame import gfxdraw

FONT_FILE = Path(__file__).with_name("fonts.json")


def _ints(points):
    return [(int(round(x)), int(round(y))) for x, y in points]


def _aa_round_rect(surface, color, rect, radius):
    """Filled rounded rectangle with anti-aliased corners, in physical pixels."""
    r = pg.Rect(rect)
    if r.width <= 0 or r.height <= 0:
        return
    radius = int(min(radius, r.width // 2, r.height // 2))
    if radius < 2:
        surface.fill(color, r)
        return
    surface.fill(color, (r.x + radius, r.y, r.width - 2 * radius, r.height))
    surface.fill(color, (r.x, r.y + radius, r.width, r.height - 2 * radius))
    for cx, cy in ((r.x + radius, r.y + radius), (r.right - radius - 1, r.y + radius),
                   (r.x + radius, r.bottom - radius - 1), (r.right - radius - 1, r.bottom - radius - 1)):
        gfxdraw.aacircle(surface, cx, cy, radius, color)
        gfxdraw.filled_circle(surface, cx, cy, radius, color)


@lru_cache(maxsize=96)
def _ring_sprite(size, width, color):
    """Anti-aliased ring, rendered 4x larger and smoothly scaled down."""
    big = size * 4
    sprite = pg.Surface((big, big), pg.SRCALPHA)
    sprite.fill((*color[:3], 0))
    pg.draw.circle(sprite, color, (big // 2, big // 2), big // 2, max(1, width * 4))
    return pg.transform.smoothscale(sprite, (size, size))


class Canvas:
    """Logical-to-physical drawing surface."""

    def __init__(self, logical_size):
        self.lw, self.lh = logical_size
        self.surface = None
        self.k, self.ox, self.oy = 1.0, 0.0, 0.0
        self._clip = None
        self._shade = {}

    # ---- mapping ----

    def bind(self, surface):
        """Fit the logical canvas into `surface` (letterboxed), return True when the scale changed."""
        self.surface = surface
        w, h = surface.get_size()
        k = min(w / self.lw, h / self.lh) if w and h else 1.0
        changed = abs(k - self.k) > 1e-6
        self.k = k
        self.ox = (w - self.lw * k) / 2
        self.oy = (h - self.lh * k) / 2
        self._clip = None
        surface.set_clip(None)
        return changed

    def px(self, x, y):
        return int(round(self.ox + x * self.k)), int(round(self.oy + y * self.k))

    def length(self, value, minimum=1):
        return max(minimum, int(round(value * self.k))) if value > 0 else 0

    def prect(self, rect):
        """Physical rectangle whose edges land on the same pixels as neighbouring rectangles."""
        x, y, w, h = rect
        x0, y0 = self.px(x, y)
        x1, y1 = self.px(x + w, y + h)
        return pg.Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))

    def logical(self, pos):
        """Window pixel -> logical coordinate (float precision)."""
        return (pos[0] - self.ox) / self.k, (pos[1] - self.oy) / self.k

    # ---- clipping (logical rectangles) ----

    def set_clip(self, rect):
        self._clip = None if rect is None else pg.Rect(rect)
        self.surface.set_clip(None if rect is None else self.prect(rect))

    def get_clip(self):
        return pg.Rect(self._clip) if self._clip is not None else pg.Rect(0, 0, self.lw, self.lh)

    # ---- primitives ----

    def fill(self, color):
        self.surface.fill(color)

    def rect(self, color, rect, radius=0):
        _aa_round_rect(self.surface, color, self.prect(rect), round(radius * self.k))

    def panel(self, rect, fill, border=None, radius=0, width=1):
        """Rounded panel with an optional anti-aliased border (border drawn outside the fill)."""
        r = self.prect(rect)
        rad = round(radius * self.k)
        if border is None:
            _aa_round_rect(self.surface, fill, r, rad)
            return
        b = self.length(width)
        _aa_round_rect(self.surface, border, r, rad)
        if fill is not None:
            _aa_round_rect(self.surface, fill, r.inflate(-2 * b, -2 * b), max(0, rad - b))

    def line(self, color, a, b, width=1):
        (x0, y0), (x1, y1) = self.px(*a), self.px(*b)
        w = self.length(width)
        if x0 == x1 or y0 == y1:  # axis aligned: keep it pixel-sharp
            left, top = min(x0, x1), min(y0, y1)
            if x0 == x1:
                self.surface.fill(color, (left - w // 2, top, w, abs(y1 - y0) or w))
            else:
                self.surface.fill(color, (left, top - w // 2, abs(x1 - x0) or w, w))
            return
        if w <= 1:
            pg.draw.aaline(self.surface, color, (x0, y0), (x1, y1))
            return
        dx, dy = x1 - x0, y1 - y0
        n = math.hypot(dx, dy) or 1.0
        ox, oy = -dy / n * w / 2, dx / n * w / 2
        quad = _ints([(x0 + ox, y0 + oy), (x1 + ox, y1 + oy), (x1 - ox, y1 - oy), (x0 - ox, y0 - oy)])
        gfxdraw.filled_polygon(self.surface, quad, color)
        gfxdraw.aapolygon(self.surface, quad, color)

    def circle(self, color, center, radius):
        cx, cy = self.px(*center)
        r = max(1, int(round(radius * self.k)))
        gfxdraw.aacircle(self.surface, cx, cy, r, color)
        gfxdraw.filled_circle(self.surface, cx, cy, r, color)

    def ring(self, color, center, radius, width=1):
        size = max(3, int(round(radius * 2 * self.k)))
        sprite = _ring_sprite(size, self.length(width), tuple(color))
        cx, cy = self.px(*center)
        self.surface.blit(sprite, sprite.get_rect(center=(cx, cy)))

    def polygon(self, color, points, outline=False):
        pts = _ints(self.px(x, y) for x, y in points)
        if len(pts) < 3:
            return
        if not outline:
            gfxdraw.filled_polygon(self.surface, pts, color)
        gfxdraw.aapolygon(self.surface, pts, color)

    def translucent(self, rgba, rect, radius=0, border=None):
        """Semi-transparent rounded rectangle (selection marquee, overlays)."""
        r = self.prect(rect)
        if r.width <= 0 or r.height <= 0:
            return
        layer = pg.Surface(r.size, pg.SRCALPHA)
        _aa_round_rect(layer, rgba, layer.get_rect(), round(radius * self.k))
        self.surface.blit(layer, r.topleft)
        if border is not None:
            b = self.length(1)
            for edge in ((r.x, r.y, r.width, b), (r.x, r.bottom - b, r.width, b),
                         (r.x, r.y, b, r.height), (r.right - b, r.y, b, r.height)):
                self.surface.fill(border, edge)

    def shade(self, rgba):
        size = self.surface.get_size()
        layer = self._shade.get((size, rgba))
        if layer is None:
            layer = pg.Surface(size, pg.SRCALPHA)
            layer.fill(rgba)
            self._shade = {(size, rgba): layer}
        self.surface.blit(layer, (0, 0))

    def blit(self, image, position, anchor="topleft"):
        """Blit a physical-size image at a logical anchor point."""
        rect = image.get_rect()
        setattr(rect, anchor, self.px(*position))
        self.surface.blit(image, rect)


# ---------------------------------------------------------------------------
# fonts: rounded Nunito + JetBrains Mono, embedded so they travel with the program
# ---------------------------------------------------------------------------

STYLES = {  # name: (embedded face, logical size)
    "logo": ("logo", 40), "title": ("black", 21), "head": ("black", 13.5), "ui": ("ui", 13),
    "strong": ("bold", 13), "small": ("bold", 12), "clip": ("bold", 11.5), "body": ("ui", 15),
    "mono": ("mono", 10.5), "clock": ("mono_bold", 19),
}
SYSTEM_FALLBACK = {
    "logo": "Segoe UI Black,Arial Black,Arial", "title": "Segoe UI,Arial", "head": "Segoe UI,Arial",
    "ui": "Segoe UI,Arial", "strong": "Segoe UI,Arial", "small": "Segoe UI,Arial",
    "clip": "Segoe UI,Arial", "body": "Segoe UI,Arial", "mono": "Consolas,Menlo,Courier New",
    "clock": "Consolas,Menlo,Courier New",
}


@lru_cache(maxsize=1)
def _faces():
    try:
        doc = json.loads(FONT_FILE.read_text(encoding="utf-8"))
        return {name: base64.b64decode("".join(parts)) for name, parts in doc["fonts"].items()}
    except (OSError, ValueError, KeyError):
        return {}


def make_fonts(scale):
    """Fonts at the real pixel size of the window, so glyphs are rasterised sharp, not stretched."""
    faces = _faces()
    fonts = {}
    for name, (face, size) in STYLES.items():
        px = max(6, int(round(size * scale)))
        data = faces.get(face)
        if data:
            fonts[name] = pg.font.Font(io.BytesIO(data), px)
        else:
            fonts[name] = pg.font.SysFont(SYSTEM_FALLBACK[name], px, bold=name not in ("ui", "body", "mono"))
    return fonts


def embedded_fonts_available():
    return bool(_faces())
