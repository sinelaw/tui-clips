"""A 1-bit drawing kit: diagrams in the style of a 1984 system manual.

Crisp black-and-white window chrome (a striped title bar with a close box, a
1-pixel frame, a solid drop shadow), MacPaint-style stipple fills, pixel push
buttons, blocky arrowheads, marching-ants boundaries, and a bitmap font with
no anti-aliasing anywhere.

Everything is drawn on a grid of *dots* -- by default one dot is 2x2 output
pixels -- and the finished canvas is scaled up with nearest neighbour, so every
edge lands on the grid and stays hard. Coordinates passed to the API are in
output pixels (a 1080x1920 frame, say) and are snapped to dots internally, so a
layout reads in the same units as the video it ends up in.

Colour is a dial, not a theme: a canvas has a `color` amount from 0 to 1, and
every coloured ink is mixed from black toward its hue by that amount. At 0 the
whole picture is black and white; raise it slide by slide and colour fades in
without changing a single shape.

    from onebit import Canvas, BLUE, GREEN
    c = Canvas(1080, 1920, color=0.5)
    c.window(70, 110, 1010, 500, "Editor", ink=BLUE)
    c.button(300, 320, 190, 66, "keys", ink=BLUE)
    c.panel(300, 1032, 190, 66, "files", ink=GREEN)
    c.arrow(200, 500, 200, 900, ink=ORANGE, both=True)
    c.save("slide.png")

Captions are not drawn here but by `tui-slides`, from the deck spec, so a
slide's words can change without redrawing it. `caption()` is exposed for
scripts that want a still with its caption baked in.

The bitmap face is GNU Unifont, whose glyphs are 8x16 (16x16 wide) pixel
cells; text is only ever set at whole multiples of that cell, so a font pixel
is always a whole number of dots.
"""
from __future__ import annotations

import glob
import os

from PIL import Image, ImageDraw, ImageFont

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
# An 8-colour system palette: flat, fully saturated, the kind of inks a
# colour QuickDraw port had to choose from.
BLUE = (0, 0, 212)
GREEN = (0, 120, 20)
ORANGE = (240, 90, 0)
CYAN = (0, 150, 210)
RED = (221, 8, 6)
MAGENTA = (242, 8, 132)
YELLOW = (252, 243, 5)

# Tiled fills, 1 = ink (8x8, or 16x16 for the sparsest). The names say what
# they look like.
PATTERNS = {
    # Grounds, sparsest first. A dense ground reads as flat grey (and
    # shimmers) once a phone shrinks the video to a thumbnail; `sparse`
    # stays a scatter of points at any size.
    "sparse": ["1" + "0" * 15] + ["0" * 16] * 7 + ["0" * 8 + "1" + "0" * 7] + ["0" * 16] * 7,
    "dots6": ["10000000", "00000000", "00000000", "00000000",
              "00001000", "00000000", "00000000", "00000000"],
    "dots12": ["10000000", "00000000", "00001000", "00000000"] * 2,
    "dots25": ["10001000", "00000000", "00100010", "00000000"] * 2,
    "gray50": ["10101010", "01010101"] * 4,
    "dense75": ["01110111", "11111111", "11011101", "11111111"] * 2,
    "diag": ["10000000", "01000000", "00100000", "00010000",
             "00001000", "00000100", "00000010", "00000001"],
    "hlines": ["11111111", "00000000"] * 4,
    "vlines": ["10101010"] * 8,
    "bricks": ["11111111", "10000000", "10000000", "10000000",
               "11111111", "00001000", "00001000", "00001000"],
}


def _find_font() -> str | None:
    for pat in ("/usr/share/fonts/**/unifont.otf", "/usr/share/fonts/**/unifont.ttf",
                "/usr/share/fonts/**/unifont*.otf", "/usr/share/fonts/**/unifont*.ttf",
                os.path.expanduser("~/.local/share/fonts/**/unifont*.[ot]tf"),
                "/Library/Fonts/unifont*.[ot]tf"):
        hits = sorted(glob.glob(pat, recursive=True))
        if hits:
            return hits[0]
    return None


FONT_PATH = os.environ.get("ONEBIT_FONT") or _find_font()
CELL = 16  # Unifont's glyph cell height, in font pixels


def font(scale: int) -> ImageFont.FreeTypeFont:
    """The bitmap face at `scale` canvas pixels per font pixel."""
    if FONT_PATH is None:
        raise SystemExit("onebit: GNU Unifont not found (apt install fonts-unifont, "
                         "or set ONEBIT_FONT to its .otf)")
    return _font(FONT_PATH, CELL * scale)


_FONTS: dict = {}


def _font(path, size):
    if (path, size) not in _FONTS:
        _FONTS[(path, size)] = ImageFont.truetype(path, size)
    return _FONTS[(path, size)]


def mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def parse_color(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.lstrip("#")
        return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))
    return tuple(v)


_PAT: dict = {}


def pattern_mask(name: str, w: int, h: int) -> Image.Image:
    """An L-mode mask, 255 where the named fill puts ink, tiled from (0, 0).

    Tiled from the canvas origin rather than from each shape, so two shapes
    with the same fill line up like the same paper showing through.
    """
    key = (name, w, h)
    if key not in _PAT:
        rows = PATTERNS[name]
        th, tw = len(rows), len(rows[0])
        tile = Image.new("L", (tw, th), 0)
        tile.putdata([255 if rows[y][x] == "1" else 0 for y in range(th) for x in range(tw)])
        m = Image.new("L", (w, h), 0)
        for y in range(0, h, th):
            for x in range(0, w, tw):
                m.paste(tile, (x, y))
        _PAT[key] = m
    return _PAT[key]


def desktop(width: int, height: int, dot: int = 2, pattern: str = "sparse",
            ink=BLACK, paper=WHITE) -> Image.Image:
    """The bare desktop: paper with a stipple, at output size."""
    w, h = width // dot, height // dot
    im = Image.new("RGB", (w, h), paper)
    im.paste(ink, mask=pattern_mask(pattern, w, h))
    return im.resize((width, height), Image.NEAREST)


class Canvas:
    """One slide. Coordinates are output pixels; drawing happens on dots."""

    def __init__(self, width: int = 1080, height: int = 1920, dot: int = 2,
                 color: float = 0.0, ground: str | None = "sparse", paper=WHITE):
        if width % dot or height % dot:
            raise ValueError(f"{width}x{height} is not a whole number of {dot}px dots")
        self.width, self.height, self.dot = width, height, dot
        self.W, self.H = width // dot, height // dot
        self.color = color
        self.im = Image.new("RGB", (self.W, self.H), paper)
        self.d = ImageDraw.Draw(self.im)
        self.d.fontmode = "1"  # no anti-aliasing, ever
        if ground:
            self.im.paste(BLACK, mask=pattern_mask(ground, self.W, self.H))
        self._overlays = []

    # ------------------------------------------------------------- units
    def p(self, v) -> int:
        """Output pixels to dots."""
        return int(round(v / self.dot))

    def ink(self, target=BLACK):
        """A colour as this slide shows it: mixed from black by `color`."""
        return mix(BLACK, parse_color(target), self.color)

    # ------------------------------------------------------------- text
    def text(self, x, y, s, ink=BLACK, scale=1, anchor="mm", bold=True, raw=False):
        """Set `s` at (x, y). Bold is the period's: the same glyphs again, one
        font pixel to the right. `raw` takes x, y already in dots."""
        if not raw:
            x, y = self.p(x), self.p(y)
        f = font(scale)
        col = ink if raw else self.ink(ink)
        self.d.text((x, y), s, font=f, fill=col, anchor=anchor)
        if bold:
            self.d.text((x + scale, y), s, font=f, fill=col, anchor=anchor)

    def text_width(self, s, scale=1) -> float:
        """Width of `s` in dots (bold adds one font pixel)."""
        return self.d.textlength(s, font=font(scale)) + scale

    def label(self, x, y, s, ink=BLACK, scale=1, anchor="mm", plate=True,
              outline=None, strike=None, pad=4):
        """Text on a white plate, so it reads over a pattern or a line.

        `outline` draws a rounded frame around the plate in that ink;
        `strike` draws a line through the text in that ink -- for showing
        what a change took away."""
        X, Y = self.p(x), self.p(y)
        tw = self.text_width(s, scale)
        hh = CELL * scale / 2
        if anchor[0] == "l":
            x0 = X
        elif anchor[0] == "r":
            x0 = X - tw
        else:
            x0 = X - tw / 2
        box = [x0 - pad, Y - hh / 2 - 3, x0 + tw + pad, Y + hh / 2 + 2]
        if outline is not None:
            box = [box[0] - 6, box[1] - 3, box[2] + 6, box[3] + 3]
            self.d.rounded_rectangle(box, 6, fill=WHITE, outline=self.ink(outline))
        elif plate:
            self.d.rectangle(box, fill=WHITE)
        self.d.text((x0 + tw / 2, Y), s, font=font(scale), fill=self.ink(ink), anchor="mm")
        self.d.text((x0 + tw / 2 + scale, Y), s, font=font(scale), fill=self.ink(ink), anchor="mm")
        if strike is not None:
            self.d.line([(x0 - 2, Y), (x0 + tw + 2, Y)], fill=self.ink(strike), width=2)

    # ------------------------------------------------------------- shapes
    def fill(self, box, pattern, ink=BLACK, paper=WHITE, radius=0):
        """Paper, then a stipple in `ink`, clipped to `box` (output pixels)."""
        b = [self.p(v) for v in box]
        self._fill_dots(b, pattern, self.ink(ink), paper, radius)

    def _fill_dots(self, b, pattern, ink, paper=WHITE, radius=0):
        clip = Image.new("L", (self.W, self.H), 0)
        cd = ImageDraw.Draw(clip)
        if radius:
            cd.rounded_rectangle(b, radius, fill=255)
        else:
            cd.rectangle(b, fill=255)
        if paper is not None:
            self.im.paste(paper, mask=clip)
        m = Image.new("L", (self.W, self.H), 0)
        m.paste(pattern_mask(pattern, self.W, self.H), (0, 0), clip)
        self.im.paste(ink, mask=m)

    def window(self, x0, y0, x1, y1, title=None, ink=BLACK, shadow=2, bar=20,
               scale=1, fill=WHITE, dashed=False):
        """A document window. With no title, a plain framed box (still with
        its shadow) -- the period's dialog or icon well. `dashed` draws its
        frame as dots and drops the shadow: a window that does not exist yet,
        a planned or optional part."""
        X0, Y0, X1, Y1 = x0, y0, x1, y1
        x0, y0, x1, y1 = self.p(x0), self.p(y0), self.p(x1), self.p(y1)
        col = self.ink(ink)
        if shadow and not dashed:
            self.d.rectangle([x0 + shadow, y0 + shadow, x1 + shadow, y1 + shadow], fill=BLACK)
        self.d.rectangle([x0, y0, x1, y1], fill=fill, outline=None if dashed else col)
        if dashed:
            self.ants(X0, Y0, X1, Y1, ink)
        if title is None:
            return
        bar = max(bar, CELL * scale + 4)
        self.d.line([(x0, y0 + bar), (x1, y0 + bar)], fill=col)
        for yy in range(y0 + 4, y0 + bar - 2, 2):
            self.d.line([(x0 + 2, yy), (x1 - 2, yy)], fill=col)
        cb = x0 + 8
        self.d.rectangle([cb - 1, y0 + 4, cb + 11, y0 + bar - 4], fill=WHITE)
        self.d.rectangle([cb, y0 + 5, cb + 10, y0 + bar - 5], fill=WHITE, outline=col)
        tw = self.text_width(title, scale)
        mx = (x0 + x1) / 2
        # Centred, unless that would run over the close box.
        mx = max(mx, cb + 14 + tw / 2 + 6)
        self.d.rectangle([mx - tw / 2 - 6, y0 + 2, mx + tw / 2 + 6, y0 + bar - 2], fill=WHITE)
        self.text(mx, y0 + bar / 2, title, col, scale, raw=True)

    def button(self, cx, cy, w, h, s, ink=BLACK, scale=1, border=2):
        """A rounded push button. Reads as 'something you act through'."""
        cx, cy, w, h = self.p(cx), self.p(cy), self.p(w), self.p(h)
        box = [cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2]
        col = self.ink(ink)
        self.d.rounded_rectangle(box, 8, fill=WHITE, outline=col, width=border)
        self.text(cx, cy, s, col, scale, raw=True)

    def panel(self, cx, cy, w, h, s, ink=BLACK, pattern="dots25", scale=1):
        """A square, stipple-filled box with its label on a plate. Reads as
        'something stored' -- the counterpart to a button, by shape and
        texture rather than colour, so the two stay apart in black and white."""
        cx, cy, w, h = self.p(cx), self.p(cy), self.p(w), self.p(h)
        box = [cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2]
        col = self.ink(ink)
        self._fill_dots(box, pattern, col)
        self.d.rectangle(box, outline=col)
        tw = self.text_width(s, scale)
        hh = CELL * scale / 2
        self.d.rectangle([cx - tw / 2 - 4, cy - hh / 2 - 3, cx + tw / 2 + 4, cy + hh / 2 + 2], fill=WHITE)
        self.text(cx, cy, s, col, scale, raw=True)

    def arrow(self, x0, y0, x1, y1, ink=BLACK, both=False, width=2, head=6, dashed=False):
        """A straight arrow, horizontal or vertical, with blocky heads.
        `dashed` for a connection that is planned rather than built.

        Diagonals are refused: a period diagram routes with right angles,
        and so should a slide (use two arrows, or `elbow`)."""
        x0, y0, x1, y1 = self.p(x0), self.p(y0), self.p(x1), self.p(y1)
        if x0 != x1 and y0 != y1:
            raise ValueError("onebit arrows are horizontal or vertical; use elbow()")
        col = self.ink(ink)
        self._arrow_dots(x0, y0, x1, y1, col, both, width, head, dashed)

    def _shaft(self, a, b, col, width, dashed):
        if not dashed:
            self.d.line([a, b], fill=col, width=width)
            return
        (ax, ay), (bx, by) = a, b
        n = max(abs(bx - ax), abs(by - ay))
        sx, sy = (bx - ax) / n if n else 0, (by - ay) / n if n else 0
        for k in range(0, n, 8):
            e = min(k + 4, n)
            self.d.line([(ax + sx * k, ay + sy * k), (ax + sx * e, ay + sy * e)],
                        fill=col, width=width)

    def _arrow_dots(self, x0, y0, x1, y1, col, both, width, head, dashed=False):
        vert = x0 == x1
        s = (1 if (y1 > y0 if vert else x1 > x0) else -1)
        L = int(head * 1.5)
        if vert:
            self._shaft((x0, y0 + (L * s if both else 0)), (x0, y1 - L * s), col, width, dashed)
        else:
            self._shaft((x0 + (L * s if both else 0), y0), (x1 - L * s, y0), col, width, dashed)
        tips = [((x1, y1), s)] + ([((x0, y0), -s)] if both else [])
        for (tx, ty), dn in tips:
            if vert:
                self.d.polygon([(tx, ty), (tx - head, ty - L * dn), (tx + head, ty - L * dn)], fill=col)
            else:
                self.d.polygon([(tx, ty), (tx - L * dn, ty - head), (tx - L * dn, ty + head)], fill=col)

    def elbow(self, x0, y0, x1, y1, ink=BLACK, vertical_first=True, width=2, head=6):
        """A right-angled arrow from (x0, y0) to (x1, y1)."""
        X0, Y0, X1, Y1 = self.p(x0), self.p(y0), self.p(x1), self.p(y1)
        col = self.ink(ink)
        if vertical_first:
            self.d.line([(X0, Y0), (X0, Y1)], fill=col, width=width)
            self._arrow_dots(X0, Y1, X1, Y1, col, False, width, head)
        else:
            self.d.line([(X0, Y0), (X1, Y0)], fill=col, width=width)
            self._arrow_dots(X1, Y0, X1, Y1, col, False, width, head)

    def ants(self, x0, y0, x1, y1, ink=BLACK, phase=0):
        """A marching-ants boundary: 2 dots on, 2 off. `phase` advances it."""
        x0, y0, x1, y1 = self.p(x0), self.p(y0), self.p(x1), self.p(y1)
        col = self.ink(ink)
        for x in range(x0 + phase % 4, x1 + 1, 4):
            self.d.line([(x, y0), (min(x + 1, x1), y0)], fill=col)
            self.d.line([(x, y1), (min(x + 1, x1), y1)], fill=col)
        for y in range(y0 + phase % 4, y1 + 1, 4):
            self.d.line([(x0, y), (x0, min(y + 1, y1))], fill=col)
            self.d.line([(x1, y), (x1, min(y + 1, y1))], fill=col)

    def rule(self, y, x0, x1, ink=BLACK):
        """A dotted horizontal rule, as between sections of a manual page."""
        y, x0, x1 = self.p(y), self.p(x0), self.p(x1)
        for x in range(x0, x1, 4):
            self.d.line([(x, y), (x + 1, y)], fill=self.ink(ink))

    def tag(self, x, y, s, ink=BLACK, scale=1):
        """A small rounded name tag whose left edge is at x, centred on y."""
        X, Y = self.p(x), self.p(y)
        w = self.text_width(s, scale) + 16
        hh = CELL * scale / 2 + 6
        self.d.rounded_rectangle([X, Y - hh, X + w, Y + hh], 6, fill=WHITE, outline=self.ink(ink))
        self.text(X + w / 2, Y, s, self.ink(ink), scale, raw=True, bold=False)

    def icon(self, name, x, y, ink=BLACK):
        """A 16x16-dot icon with its top-left at (x, y) output pixels.

        `computer`, `document`, `folder`, `terminal`."""
        X, Y = self.p(x), self.p(y)
        d, col = self.d, self.ink(ink)
        if name == "computer":
            d.rectangle([X, Y, X + 15, Y + 11], outline=col, fill=WHITE)
            d.rectangle([X + 2, Y + 2, X + 13, Y + 8], fill=col)
            d.rectangle([X + 5, Y + 12, X + 10, Y + 13], fill=col)
            d.rectangle([X + 2, Y + 14, X + 13, Y + 15], fill=col)
        elif name == "document":
            d.polygon([(X + 2, Y), (X + 10, Y), (X + 13, Y + 3), (X + 13, Y + 15), (X + 2, Y + 15)],
                      outline=col, fill=WHITE)
            d.line([(X + 10, Y), (X + 10, Y + 3), (X + 13, Y + 3)], fill=col)
            for yy in (6, 9, 12):
                d.line([(X + 4, Y + yy), (X + 11, Y + yy)], fill=col)
        elif name == "folder":
            d.polygon([(X, Y + 3), (X + 5, Y + 3), (X + 7, Y + 5), (X + 15, Y + 5),
                       (X + 15, Y + 14), (X, Y + 14)], outline=col, fill=WHITE)
            d.line([(X, Y + 7), (X + 15, Y + 7)], fill=col)
        elif name == "terminal":
            d.rectangle([X, Y + 1, X + 15, Y + 14], outline=col, fill=col)
            d.line([(X + 3, Y + 5), (X + 5, Y + 7), (X + 3, Y + 9)], fill=WHITE)
            d.line([(X + 7, Y + 10), (X + 11, Y + 10)], fill=WHITE)
        else:
            raise ValueError(f"unknown icon {name!r}")

    def icon_label(self, cx, cy, icon, s, ink=BLACK, scale=1):
        """An icon and a word beside it, centred together on (cx, cy)."""
        tw = self.text_width(s, scale)
        total = 16 + 8 + tw
        X = self.p(cx) - total / 2
        self.icon(icon, X * self.dot, (self.p(cy) - 8) * self.dot, ink)
        self.text(X + 24 + tw / 2, self.p(cy), s, self.ink(ink), scale, raw=True)

    def wordmark(self, cx, cy, s, colors=(BLUE, CYAN, GREEN), scale=8, shadow=True):
        """Big pixel letters filled in horizontal bands of `colors` (mixed by
        the canvas colour, so it is black at 0), over a 50%-stipple shadow."""
        X, Y = self.p(cx), self.p(cy)
        f = font(scale)
        if shadow:
            sh = Image.new("L", (self.W, self.H), 0)
            sd = ImageDraw.Draw(sh)
            sd.fontmode = "1"
            for dx in (6, 6 + scale):
                sd.text((X + dx, Y + 6), s, font=f, fill=255, anchor="mm")
            m = Image.new("L", (self.W, self.H), 0)
            m.paste(pattern_mask("gray50", self.W, self.H), (0, 0), sh)
            self.im.paste(BLACK, mask=m)
        letters = Image.new("L", (self.W, self.H), 0)
        ld = ImageDraw.Draw(letters)
        ld.fontmode = "1"
        ld.text((X, Y), s, font=f, fill=255, anchor="mm")
        ld.text((X + scale, Y), s, font=f, fill=255, anchor="mm")
        bb = letters.getbbox()
        bands = Image.new("RGB", (self.W, self.H), WHITE)
        bd = ImageDraw.Draw(bands)
        n = len(colors)
        for k, c in enumerate(colors):
            y0 = bb[1] + (bb[3] - bb[1]) * k // n
            y1 = bb[1] + (bb[3] - bb[1]) * (k + 1) // n
            bd.rectangle([0, y0, self.W, y1], fill=self.ink(c))
        self.im.paste(bands, mask=letters)

    def headline(self, x, y, s, ink=BLACK, px=5, anchor="mm", bold=True):
        """Text at its own pixel size, `px` output pixels per font pixel --
        off the dot grid, like a caption, for the few words that must be
        bigger than the grid allows (a closing line, a title)."""
        self._overlays.append((x, y, s, self.ink(ink), px, anchor, bold))

    # ------------------------------------------------------------- output
    def image(self) -> Image.Image:
        im = self.im.resize((self.width, self.height), Image.NEAREST)
        for x, y, s, ink, px, anchor, bold in self._overlays:
            draw_text(im, x, y, s, px, ink, anchor, bold)
        return im

    def save(self, path, caption_lines=None, **caption_opts):
        im = self.image()
        if caption_lines:
            caption(im, caption_lines, **caption_opts)
        im.save(path)
        return path


def draw_text(im: Image.Image, x, y, s, px=5, ink=BLACK, anchor="mm", bold=True, weight=None):
    """Bitmap text straight onto an output-size image, `px` pixels per font
    pixel, no anti-aliasing. Returns its width in output pixels.

    `weight` is the period's way of making type heavier -- strike the same
    glyphs again, offset: 1 regular, 2 bold (struck again one font pixel to
    the right), 3 heavy (bold, struck again one font pixel down, which
    thickens every stroke without running letters together). Weights in
    between offset by part of a font pixel -- 1.5 is half a pixel to the
    right -- for a step too small for the font's own grid, such as a
    pulse that should be felt more than seen. `bold` is 2 or 1."""
    w = max(1.0, min(3.0, weight if weight is not None else (2 if bold else 1)))
    d = ImageDraw.Draw(im)
    d.fontmode = "1"
    f = _font(FONT_PATH or font(1).path, CELL * px)
    hx = round(min(w - 1, 1) * px)
    vy = round(max(0.0, min(w - 2, 1)) * px)
    offs = [(0, 0)] + ([(hx, 0)] if hx else []) + ([(0, vy), (hx, vy)] if vy else [])
    for dx, dy in offs:
        d.text((x + dx, y + dy), s, font=f, fill=ink, anchor=anchor)
    return d.textlength(s, font=f) + hx


def caption_box(width, height, lines, px=5, margin=32, bottom=88, lead=12, pad=36):
    """Where `caption` would draw: (x0, y0, x1, y1) in output pixels."""
    n = len(lines)
    lh = CELL * px + lead
    hh = n * lh - lead + 2 * pad
    y1 = height - bottom
    return (margin, y1 - hh, width - margin, y1)


def caption(im: Image.Image, lines, px=5, margin=32, bottom=88, lead=12, pad=36,
            shadow=None, ink=BLACK, weight=2):
    """An alert-style caption box drawn straight onto an output-size image.

    It is drawn at its own pixel size `px` (output pixels per font pixel)
    rather than on the slide's dot grid, because the caption is the one
    thing that must be big: at 5px a font pixel, a 1080-wide frame holds 24
    characters a line with room to spare. Double border, solid shadow, bold
    bitmap text, centred lines. `weight` as in `draw_text` (tui-slides
    draws a heavy copy for a caption's emphasis). Returns the box drawn.
    """
    d = ImageDraw.Draw(im)
    d.fontmode = "1"
    x0, y0, x1, y1 = caption_box(im.width, im.height, lines, px, margin, bottom, lead, pad)
    sh = shadow if shadow is not None else max(2, px + 1)
    b = max(2, px // 2 + 1)
    d.rectangle([x0 + sh, y0 + sh, x1 + sh, y1 + sh], fill=BLACK)
    d.rectangle([x0, y0, x1, y1], fill=WHITE, outline=BLACK, width=b)
    d.rectangle([x0 + 2 * b + 2, y0 + 2 * b + 2, x1 - 2 * b - 2, y1 - 2 * b - 2],
                outline=BLACK, width=max(1, b // 2))
    f = _font(FONT_PATH or font(1).path, CELL * px)
    lh = CELL * px + lead
    for k, ln in enumerate(lines):
        cy = y0 + pad + lh * k + CELL * px / 2
        cx = (x0 + x1) / 2
        if d.textlength(ln, font=f) + px + 2 * pad > x1 - x0:
            raise ValueError(f"caption line too wide at px={px}: {ln!r}")
        draw_text(im, cx, cy, ln, px, ink, weight=weight)
    return (x0, y0, x1 + sh, y1 + sh)
