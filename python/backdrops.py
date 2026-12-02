"""Background painters for the desk themes (bubbles, lines and the 2000-style grid)."""

import math
import random

import pygame as pg

BUBBLES = [(0.08, 0.15, 210, (139, 92, 246)), (0.72, 0.10, 260, (59, 130, 246)),
           (0.30, 0.62, 300, (236, 72, 153)), (0.86, 0.55, 190, (16, 185, 129)),
           (0.52, 0.28, 150, (251, 191, 36)), (0.15, 0.82, 240, (6, 182, 212)),
           (0.64, 0.80, 170, (244, 114, 182)), (0.42, 0.05, 120, (99, 102, 241))]
LINES = [((0.02, 0.22), (0.36, 0.06), (0.58, 0.30), (0.97, 0.12), (139, 92, 246)),
         ((0.00, 0.62), (0.26, 0.78), (0.52, 0.55), (0.78, 0.72), (0.99, 0.58), (236, 72, 153)),
         ((0.06, 0.95), (0.30, 0.70), (0.47, 0.92), (0.70, 0.66), (0.95, 0.90), (20, 184, 166)),
         ((0.00, 0.40), (0.40, 0.34), (0.60, 0.46), (1.0, 0.30), (59, 130, 246))]


def paint(kind, size, accent):
    """A background surface for the theme; painted once and cached by the desk."""
    w, h = size
    if kind == "classic":
        surface = pg.Surface(size)
        for y in range(h):
            t = y / max(1, h - 1)
            surface.fill((int(26 + 22 * t), int(10 + 8 * t), int(90 + 30 * t)), (0, y, w, 1))
        # checkerboard of dark squares, like the old dance machine
        for y in range(0, h, 48):
            for x in range(0, w, 48):
                if (x // 48 + y // 48) % 2 == 0:
                    surface.fill((40, 24, 120), (x, y, 48, 48))
        # orange frame and blue inset, plus the yellow top strip of the classic look
        surface.fill((242, 138, 30), (0, 0, w, 18))
        surface.fill((30, 30, 150), (14, 14, w - 28, h - 28), 2)
        return surface
    surface = pg.Surface(size, pg.SRCALPHA)
    if kind == "bubbles":
        layer = pg.Surface(size, pg.SRCALPHA)
        for fx, fy, radius, color in BUBBLES:
            layer.fill((0, 0, 0, 0))
            pg.draw.circle(layer, (*color, 58), (round(fx * w), round(fy * h)), radius)
            pg.draw.circle(layer, (*color, 96), (round(fx * w), round(fy * h)), radius, 3)
            surface.blit(layer, (0, 0))
    elif kind == "lines":
        for *points, color in LINES:
            pg.draw.lines(surface, (*color, 74), False,
                          [(round(x * w), round(y * h)) for x, y in points], 10)
            pg.draw.lines(surface, (*color, 130), False,
                          [(round(x * w), round(y * h)) for x, y in points], 2)
    return surface
