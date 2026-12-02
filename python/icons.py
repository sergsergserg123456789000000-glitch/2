"""Vector interface icons for the desk.

Every icon is painted with primitives at four times its final size and scaled down with
smoothscale, which gives clean anti-aliased edges at any window scale. Results are cached.
Coordinates below are in units of the icon's half-size: (-1, -1) is the top-left corner.
"""

import math
from functools import lru_cache

import pygame as pg

SUPERSAMPLE = 4

NAMES = ("play", "pause", "stop", "to_start", "to_end", "back", "forward", "loop", "exit", "folder", "save",
         "load", "trash", "import", "export", "help", "rec", "plus", "close", "search", "snap", "fit",
         "zoom_in", "zoom_out", "chevron", "disc", "select", "globe", "theme", "check", "new_file", "download")


def _paint(s, name, c, color):
    """Draw icon `name` on surface `s` centred at `c`; `u` is the half-size in pixels."""
    cx, cy, u = c
    w = max(2, round(u * 0.17))  # stroke width

    def P(x, y):
        return round(cx + x * u), round(cy + y * u)

    def poly(points):
        pg.draw.polygon(s, color, [P(x, y) for x, y in points])

    def line(a, b, width=w):
        pg.draw.line(s, color, P(*a), P(*b), width)
        for end in (a, b):  # round caps
            pg.draw.circle(s, color, P(*end), width // 2)

    def lines(points, closed=False, width=w):
        for a, b in zip(points, points[1:] + (points[:1] if closed else [])):
            line(a, b, width)

    def rect(x, y, rw, rh, radius=0.12, width=0):
        r = pg.Rect(*P(x, y), round(rw * u), round(rh * u))
        pg.draw.rect(s, color, r, width, border_radius=round(radius * u))

    def circle(x, y, radius, width=0):
        pg.draw.circle(s, color, P(x, y), round(radius * u), width)

    def arc(radius, start, end, width=w):
        box = pg.Rect(0, 0, round(2 * radius * u), round(2 * radius * u))
        box.center = (round(cx), round(cy))
        pg.draw.arc(s, color, box, math.radians(start), math.radians(end), width)

    if name == "play":
        poly([(-0.42, -0.62), (-0.42, 0.62), (0.62, 0)])
    elif name == "pause":
        rect(-0.5, -0.6, 0.34, 1.2, 0.1)
        rect(0.16, -0.6, 0.34, 1.2, 0.1)
    elif name == "stop":
        rect(-0.52, -0.52, 1.04, 1.04, 0.16)
    elif name in ("to_start", "to_end"):
        k = -1 if name == "to_start" else 1
        poly([(-0.42 * k, -0.56), (-0.42 * k, 0.56), (0.4 * k, 0)])
        rect(0.42 if k > 0 else -0.62, -0.56, 0.2, 1.12, 0.06)
    elif name in ("back", "forward"):
        k = -1 if name == "back" else 1
        poly([(-0.66 * k, -0.52), (-0.66 * k, 0.52), (0.0, 0)])
        poly([(0.0, -0.52), (0.0, 0.52), (0.66 * k, 0)])
    elif name == "loop":
        arc(0.56, 35, 325)
        a = math.radians(35)
        tip = (0.56 * math.cos(a), -0.56 * math.sin(a))
        poly([(tip[0] - 0.3, tip[1] - 0.08), (tip[0] + 0.24, tip[1] - 0.12), (tip[0] - 0.02, tip[1] + 0.34)])
    elif name == "exit":
        lines([(0.1, -0.62), (-0.6, -0.62), (-0.6, 0.62), (0.1, 0.62)])
        line((-0.18, 0), (0.62, 0))
        lines([(0.34, -0.3), (0.64, 0), (0.34, 0.3)])
    elif name in ("folder", "load"):
        poly([(-0.7, -0.5), (-0.18, -0.5), (-0.04, -0.34), (0.7, -0.34), (0.7, 0.56), (-0.7, 0.56)])
        if name == "load":
            pg.draw.polygon(s, (*color[:3], 0), [P(-0.54, -0.12), P(0.54, -0.12), P(0.54, 0.4), P(-0.54, 0.4)])
    elif name == "save":
        lines([(-0.6, -0.62), (0.34, -0.62), (0.62, -0.34), (0.62, 0.62), (-0.6, 0.62)], closed=True)
        rect(-0.34, -0.62, 0.6, 0.38, 0.04)
        rect(-0.32, 0.12, 0.64, 0.5, 0.06, width=w)
    elif name == "trash":
        line((-0.66, -0.42), (0.66, -0.42))
        lines([(-0.2, -0.42), (-0.2, -0.62), (0.2, -0.62), (0.2, -0.42)])
        lines([(-0.48, -0.42), (-0.4, 0.64), (0.4, 0.64), (0.48, -0.42)])
        line((-0.12, -0.16), (-0.12, 0.38), max(2, w - 1))
        line((0.12, -0.16), (0.12, 0.38), max(2, w - 1))
    elif name in ("import", "export"):
        lines([(-0.66, 0.14), (-0.66, 0.64), (0.66, 0.64), (0.66, 0.14)])
        line((0, -0.66), (0, 0.24))
        if name == "import":
            lines([(-0.32, -0.06), (0, 0.26), (0.32, -0.06)])
        else:
            lines([(-0.32, -0.36), (0, -0.68), (0.32, -0.36)])
    elif name == "help":
        circle(0, 0, 0.68, w)
        arc(0.24, -40, 180)
        a = math.radians(-40)
        line((0.24 * math.cos(a), -0.24 * math.sin(a)), (0.0, 0.16))
        circle(0, 0.38, 0.1)
    elif name == "rec":
        circle(0, 0, 0.5)
    elif name == "plus":
        line((-0.56, 0), (0.56, 0))
        line((0, -0.56), (0, 0.56))
    elif name == "close":
        line((-0.48, -0.48), (0.48, 0.48))
        line((-0.48, 0.48), (0.48, -0.48))
    elif name == "search":
        circle(-0.12, -0.12, 0.44, w)
        line((0.22, 0.22), (0.62, 0.62))
    elif name == "snap":
        arc(0.5, 0, 180, round(w * 1.6))
        rect(-0.5, -0.02, 0.27, 0.36, 0.0)
        rect(0.23, -0.02, 0.27, 0.36, 0.0)
        rect(-0.5, 0.42, 0.27, 0.2, 0.04)
        rect(0.23, 0.42, 0.27, 0.2, 0.04)
    elif name == "fit":
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            lines([(sx * 0.62, sy * 0.2), (sx * 0.62, sy * 0.62), (sx * 0.2, sy * 0.62)])
    elif name in ("zoom_in", "zoom_out"):
        circle(-0.1, -0.1, 0.46, w)
        line((0.24, 0.24), (0.62, 0.62))
        line((-0.32, -0.1), (0.12, -0.1), max(2, w - 1))
        if name == "zoom_in":
            line((-0.1, -0.32), (-0.1, 0.12), max(2, w - 1))
    elif name == "chevron":
        lines([(-0.44, -0.18), (0, 0.24), (0.44, -0.18)])
    elif name == "disc":
        circle(0, 0, 0.64, w)
        circle(0, 0, 0.18)
    elif name == "globe":
        circle(0, 0, 0.68, w)
        line((-0.68, 0), (0.68, 0), max(2, w - 1))
        lines([(-0.3, -0.62), (-0.36, 0), (-0.3, 0.62)], width=max(2, w - 1))
        lines([(0.3, -0.62), (0.36, 0), (0.3, 0.62)], width=max(2, w - 1))
        pg.draw.arc(s, color, pg.Rect(round(cx - 0.34 * u), round(cy - 0.68 * u), round(0.68 * u), round(1.36 * u)),
                    0, math.pi, max(2, w - 1))
    elif name == "new_file":
        w = max(2, round(u * 0.14))
        pg.draw.rect(s, color, (cx - u * 0.52, cy - u * 0.62, u * 0.74, u * 1.2), w, border_radius=max(1, round(u * 0.08)))
        line((cx + u * 0.28, cy + u * 0.16), (cx + u * 0.28, cy + u * 0.72), w + 1)
        line((cx + u * 0.0, cy + u * 0.44), (cx + u * 0.56, cy + u * 0.44), w + 1)
    elif name == "download":
        line((cx, cy - u * 0.55), (cx, cy + u * 0.2))
        lines([(-u * 0.32, -u * 0.1), (0, u * 0.24), (u * 0.32, -u * 0.1)])
        lines([(-u * 0.55, u * 0.42), (-u * 0.55, u * 0.62), (u * 0.55, u * 0.62), (u * 0.55, u * 0.42)])
    elif name == "check":
        lines([(-0.5, 0.02), (-0.16, 0.36), (0.52, -0.34)], width=max(3, round(u * 0.2)))
    elif name == "theme":
        circle(0, 0, 0.66, w)
        for fx, fy in ((0.0, -0.34), (-0.3, 0.16), (0.3, 0.16)):
            circle(fx, fy, 0.15)
    elif name == "select":
        dash = 0.22
        for x in (-0.62, -0.18, 0.26):
            line((x, -0.56), (x + dash, -0.56))
            line((x, 0.56), (x + dash, 0.56))
        for y in (-0.36, 0.06):
            line((-0.62, y), (-0.62, y + dash))
            line((0.62, y), (0.62, y + dash))


@lru_cache(maxsize=256)
def sprite(name, size, color):
    """Anti-aliased icon image of `size` x `size` physical pixels."""
    size = max(6, int(size))
    big = size * SUPERSAMPLE
    canvas = pg.Surface((big, big), pg.SRCALPHA)
    canvas.fill((*color[:3], 0))  # transparent pixels keep the icon colour: no dark fringes
    _paint(canvas, name, (big / 2, big / 2, big / 2), color[:3])
    return pg.transform.smoothscale(canvas, (size, size))


def draw(canvas, name, center, size, color):
    """Draw icon `name` centred on logical point `center`; `size` is in logical pixels."""
    image = sprite(name, max(6, int(round(size * canvas.k))), tuple(color[:3]))
    canvas.blit(image, center, "center")
