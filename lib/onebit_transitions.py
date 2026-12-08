"""Transitions a 1-bit display could afford.

No opacity, no blur, no easing curves: on an 8 MHz machine with a 1-bit frame
buffer, a transition was a sequence of masks -- each pixel is either still the
old slide or already the new one -- chosen so the CPU could flip bits fast
enough. Every effect here is that: a mask per frame, drawn on the dot grid
(so its edges are as hard as the slides'), used to copy the new slide over the
old one. Scroll/push is the one that moves pixels instead, and it moves them
in whole dots.

    iris_open     a rectangle grows from the centre, the new slide inside it
    iris_close    the old slide shrinks to a point, the new one outside it
                  (both can draw the Finder's zoom rectangles as they go)
    dissolve      ordered 4x4 Bayer passes: 1/16, 2/16 ... a 50% checkerboard
                  ... until the new slide has every pixel
    blinds        equal strips, each wiping shut top to bottom (or left to
                  right) at once, like slats turning
    barn_open     a split at the centre slides out to both edges
    barn_close    two edges close in to the centre
    wipe          a hard edge sweeps across, overwriting in place
    push          the old slide scrolls off while the new one follows it in
    cut           no transition

`flash` (on any transition) is the XOR toggle: the incoming slide is shown
inverted for that many frames before it settles -- tactile feedback that
costs a pass over memory and nothing else.

Motion is stepped, not smooth: `step` output frames per update (2 at 30 fps
gives the 15 updates a second the hardware managed), and geometry moves in
whole dots.
"""
from __future__ import annotations

from PIL import Image, ImageChops, ImageDraw

BAYER4 = [[0, 8, 2, 10],
          [12, 4, 14, 6],
          [3, 11, 1, 9],
          [15, 7, 13, 5]]

KINDS = ("cut", "iris_open", "iris_close", "dissolve", "blinds", "barn_open",
         "barn_close", "wipe", "push")


def invert(im: Image.Image, box=None) -> Image.Image:
    """XOR every pixel (or those in `box`) against white."""
    out = im.copy()
    if box is None:
        return ImageChops.invert(out.convert("RGB"))
    box = tuple(int(v) for v in box)
    out.paste(ImageChops.invert(out.crop(box).convert("RGB")), box[:2])
    return out


def _dots(size, dot):
    return size[0] // dot, size[1] // dot


def _bayer_tile(level: int) -> Image.Image:
    t = Image.new("L", (4, 4), 0)
    t.putdata([255 if BAYER4[y][x] < level else 0 for y in range(4) for x in range(4)])
    return t


def mask(kind: str, t: float, size, dot=2, direction=None, strips=12) -> Image.Image:
    """The mask at progress t (0..1): 255 where the new slide shows."""
    w, h = _dots(size, dot)
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    t = max(0.0, min(1.0, t))
    if kind == "cut":
        if t >= 1:
            d.rectangle([0, 0, w, h], fill=255)
    elif kind in ("iris_open", "iris_close"):
        k = t if kind == "iris_open" else 1 - t
        hw, hh = round(w / 2 * k), round(h / 2 * k)
        cx, cy = w // 2, h // 2
        if kind == "iris_open":
            if hw > 0 and hh > 0:
                d.rectangle([cx - hw, cy - hh, cx + hw - 1, cy + hh - 1], fill=255)
        else:
            d.rectangle([0, 0, w, h], fill=255)
            if hw > 0 and hh > 0:
                d.rectangle([cx - hw, cy - hh, cx + hw - 1, cy + hh - 1], fill=0)
    elif kind == "dissolve":
        level = int(round(t * 16))
        tile = _bayer_tile(level)
        for y in range(0, h, 4):
            for x in range(0, w, 4):
                m.paste(tile, (x, y))
    elif kind == "blinds":
        vertical = direction in ("left", "right")
        n = strips
        span = (w if vertical else h) / n
        for i in range(n):
            a = round(i * span)
            b = round((i + 1) * span)
            cut = a + round((b - a) * t)
            if cut > a:
                if vertical:
                    d.rectangle([a, 0, cut - 1, h], fill=255)
                else:
                    d.rectangle([0, a, w, cut - 1], fill=255)
    elif kind in ("barn_open", "barn_close"):
        half = round(w / 2 * t)
        cx = w // 2
        if kind == "barn_open":
            if half > 0:
                d.rectangle([cx - half, 0, cx + half - 1, h], fill=255)
        else:
            if half > 0:
                d.rectangle([0, 0, half - 1, h], fill=255)
                d.rectangle([w - half, 0, w, h], fill=255)
    elif kind == "wipe":
        direction = direction or "right"
        if direction == "right":
            e = round(w * t)
            e and d.rectangle([0, 0, e - 1, h], fill=255)
        elif direction == "left":
            e = round(w * t)
            e and d.rectangle([w - e, 0, w, h], fill=255)
        elif direction == "down":
            e = round(h * t)
            e and d.rectangle([0, 0, w, e - 1], fill=255)
        elif direction == "up":
            e = round(h * t)
            e and d.rectangle([0, h - e, w, h], fill=255)
        else:
            raise ValueError(f"wipe direction {direction!r}")
    else:
        raise ValueError(f"unknown transition {kind!r}; one of {', '.join(KINDS)}")
    return m.resize(size, Image.NEAREST)


def _zoomrects(frame, t, kind, dot, trail=3):
    """The Finder's zoom rectangles: hollow 1-dot outlines at the iris edge
    and a few steps behind it, inverted against whatever is under them."""
    w, h = _dots(frame.size, dot)
    out = frame
    for j in range(trail):
        k = t - j * 0.06
        if kind == "iris_close":
            k = 1 - k
        if not 0 < k < 1:
            continue
        hw, hh = round(w / 2 * k), round(h / 2 * k)
        cx, cy = w // 2, h // 2
        x0, y0, x1, y1 = (cx - hw) * dot, (cy - hh) * dot, (cx + hw) * dot, (cy + hh) * dot
        for box in ((x0, y0, x1, y0 + dot), (x0, y1 - dot, x1, y1),
                    (x0, y0, x0 + dot, y1), (x1 - dot, y0, x1, y1)):
            out = invert(out, box)
    return out


def _push(a, b, t, dot, direction):
    w, h = a.size
    direction = direction or "up"
    out = Image.new("RGB", a.size)
    if direction in ("up", "down"):
        off = round(h / dot * t) * dot
        s = -1 if direction == "up" else 1
        out.paste(a, (0, s * off))
        out.paste(b, (0, s * off - s * h))
    else:
        off = round(w / dot * t) * dot
        s = -1 if direction == "left" else 1
        out.paste(a, (s * off, 0))
        out.paste(b, (s * off - s * w, 0))
    return out


def frames(kind: str, a: Image.Image, b: Image.Image, n: int, dot=2, step=2,
           direction=None, strips=12, zoomrects=True, flash=0):
    """The `n` output frames that take slide `a` to slide `b`.

    The last frame is `b` exactly (or its inverse, while a flash runs), so a
    hold on `b` can follow with no seam. Updates happen every `step` frames.
    """
    a, b = a.convert("RGB"), b.convert("RGB")
    if a.size != b.size:
        raise ValueError(f"slides differ in size: {a.size} vs {b.size}")
    out = []
    n = max(1, int(n))
    updates = max(1, (n + step - 1) // step)
    for i in range(n):
        u = min(updates, i // step + 1)
        t = u / updates
        if kind == "push":
            f = _push(a, b, t, dot, direction)
        else:
            f = Image.composite(b, a, mask(kind, t, a.size, dot, direction, strips))
            if zoomrects and kind in ("iris_open", "iris_close") and t < 1:
                f = _zoomrects(f, t, kind, dot)
        out.append(f)
    out[-1] = b
    for j in range(flash):
        out.append(invert(b))
    return out
