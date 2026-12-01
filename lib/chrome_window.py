"""A desktop window chrome: the capture in a titled window on a wallpaper.

Where `chrome_word6` makes a joke of the frame, this one makes the frame
disappear into the expected: a terminal window with a title bar, its three
buttons and rounded corners, standing on a colourful wallpaper with a drop
shadow under it, and the beat's words set below it. It is what a screen
recording of a terminal looks like when someone took care over it, which is
the point -- the viewer reads "this is a real program, in a real terminal"
before they read anything else.

Selected from a spec with `render.chrome`:

    "chrome": {
      "style": "window",
      "title": "xterm",
      "wallpaper": "aurora",
      "shadow": true
    }

Every key but `style` is optional:

    title           the window title (default: the clip's title)
    buttons         "mac" (close, minimise, zoom as coloured dots) or "none"
    wallpaper       "aurora" (generated: a diagonal gradient with crisp
                    translucent ribbons), "#rrggbb" for a flat colour, or a
                    path to an image, which is scaled to cover the frame
    shadow          true, false, or {"blur": 34, "offset": 26, "opacity": 0.85}
    fill            [r, g, b] the window's content colour while the capture
                    is still growing into it (default: a terminal's dark grey)
    margin          space around the window
    caption_height  room under the window for the beat's head and sub
    bar_height, radius, head_size, sub_size

Sizes are in pixels of a 1920-wide frame and scale with `render.size`, so a
draft render keeps the same proportions.
"""
from __future__ import annotations

import glob
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

# The three window buttons, in the order and colours macOS draws them.
BUTTONS = [(255, 95, 87), (254, 188, 46), (40, 200, 64)]
BAR = (44, 44, 47)               # title bar
EDGE = (70, 70, 74)              # window outline
TITLE_INK = (196, 196, 202)
FILL = (30, 30, 30)

# Stops of the generated wallpaper, from top-left to bottom-right, and the
# ribbons laid over it: (points as fractions of the frame, colour, alpha).
# Hard-edged on purpose -- a soft blur behind a terminal reads as out of
# focus; crisp shapes read as a wallpaper someone chose.
AURORA = [(0.0, (12, 16, 52)), (0.35, (28, 70, 200)),
          (0.65, (120, 50, 210)), (1.0, (236, 72, 150))]
RIBBONS = [
    ([(0, .62), (.55, .18), (.78, .0), (.30, .0), (0, .28)], (80, 200, 255), 46),
    ([(.15, 1), (1, .30), (1, .55), (.45, 1)], (255, 120, 200), 52),
    ([(0, .85), (.40, .55), (.62, .62), (.20, 1), (0, 1)], (40, 230, 220), 40),
    ([(.55, 0), (1, 0), (1, .22), (.80, .38)], (255, 190, 90), 44),
    ([(.30, .45), (.70, .20), (.95, .42), (.52, .72)], (160, 120, 255), 30),
]


def _font(*names: str) -> str | None:
    """The first of `names` this machine has (see render._font)."""
    for n in names:
        hit = sorted(glob.glob(f"/usr/share/fonts/**/{n}", recursive=True))
        if hit:
            return hit[0]
    return None


SANS_BOLD = _font("Inter-Bold.otf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf")
SANS_SEMI = _font("Inter-SemiBold.otf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf")


def _hex(c: str):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def wallpaper(size, spec="aurora") -> Image.Image:
    """The ground behind the window, `size` = (w, h)."""
    w, h = size
    if isinstance(spec, str) and spec.startswith("#"):
        return Image.new("RGB", size, _hex(spec))
    if isinstance(spec, str) and spec != "aurora":
        path = os.path.expanduser(spec)
        if not os.path.exists(path):
            raise SystemExit(f"chrome wallpaper {spec!r}: no such file")
        im = Image.open(path).convert("RGB")
        k = max(w / im.width, h / im.height)        # cover, then centre-crop
        im = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))),
                       Image.LANCZOS)
        x, y = (im.width - w) // 2, (im.height - h) // 2
        return im.crop((x, y, x + w, y + h))
    # A diagonal gradient through the stops: a horizontal and a vertical ramp,
    # weighted and summed into one position per pixel, then mapped through
    # the stops by a lookup table per channel. Pillow does all of it in C; a
    # per-pixel loop in Python takes seconds at 1920x1080.
    ramp = []
    for i in range(256):
        u = i / 255
        for (a0, c0), (a1, c1) in zip(AURORA, AURORA[1:]):
            if a0 <= u <= a1:
                k = (u - a0) / (a1 - a0)
                ramp.append(tuple(round(c0[j] + (c1[j] - c0[j]) * k) for j in range(3)))
                break
    across = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90).resize(size)
    down = Image.linear_gradient("L").resize(size)
    pos = ImageChops.add(across.point(lambda v: round(v * 0.65)),
                         down.point(lambda v: round(v * 0.35)))
    img = Image.merge("RGB", [pos.point([c[j] for c in ramp]) for j in range(3)])
    img = img.convert("RGBA")
    for pts, col, alpha in RIBBONS:
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).polygon([(x * w, y * h) for x, y in pts],
                                      fill=col + (alpha,))
        img = Image.alpha_composite(img, layer)
    return img.convert("RGB")


class WindowChrome:
    """A titled window on a wallpaper, hosting a clip.

    The renderer asks for `viewport()` once -- the window's content area, in
    output pixels -- then calls `frame()` per frame with that frame's caption,
    pastes the capture into the viewport, and calls `finish()` on the result.
    The capture is pasted as a rectangle, so `finish()` puts back the two
    rounded bottom corners and the outline it covered.
    """

    def __init__(self, cfg: dict, out_size, title_default="Untitled"):
        self.OW, self.OH = out_size
        u = self.OW / 1920
        px = lambda key, dflt: max(1, round(float(cfg.get(key, dflt)) * u))
        self.title = cfg.get("title", title_default)
        self.buttons = cfg.get("buttons", "mac")
        self.margin = px("margin", 110)
        self.cap_h = px("caption_height", 200)
        self.bar_h = px("bar_height", 52)
        self.radius = px("radius", 16)
        self.head_size = px("head_size", 64)
        self.sub_size = px("sub_size", 50)
        self.fill = tuple(cfg.get("fill", FILL))
        sh = cfg.get("shadow", True)
        self.shadow = (dict(blur=34, offset=26, opacity=0.85, **sh) if isinstance(sh, dict)
                       else dict(blur=34, offset=26, opacity=0.85) if sh else None)
        if self.shadow:
            self.shadow = {k: (v * u if k in ("blur", "offset") else v)
                           for k, v in self.shadow.items()}
        x0, y0 = self.margin, self.margin
        x1 = self.OW - self.margin
        y1 = self.OH - self.cap_h
        if y1 - y0 - self.bar_h < 40 * u:
            raise SystemExit("chrome window: no room for the window; lower "
                             "margin or caption_height, or make render.size taller")
        self.win = (x0, y0, x1, y1)
        self.base = self._build(cfg.get("wallpaper", "aurora"))
        self._corners = self._corner_patch()
        self._caps: dict = {}

    # -- what the renderer needs

    def viewport(self):
        """(x, y, w, h) in output pixels: the window's content area."""
        x0, y0, x1, y1 = self.win
        return (x0 + 1, y0 + self.bar_h + 1, x1 - x0 - 2, y1 - y0 - self.bar_h - 2)

    def frame(self, head: str, sub, alpha: int = 255, page: int = 1,
              total: int = 1, **_ignored) -> Image.Image:
        """The wallpaper, the window and the caption under it, for one frame.

        A beat's `bullet`, `misspell`, typewriter `reveal` and `caret` belong
        to the Word 6 chrome's page and mean nothing here; they are accepted
        and ignored so a spec can switch chromes without editing its beats.
        """
        im = self.base.copy()
        if alpha > 4 and (head or sub):
            cap = self._caption(head or "", sub or "")
            if alpha < 255:
                cap = cap.copy()
                cap.putalpha(cap.getchannel("A").point(lambda v: v * alpha // 255))
            im = im.convert("RGBA")
            im.alpha_composite(cap, (0, self.win[3]))
            im = im.convert("RGB")
        return im

    def finish(self, cv: Image.Image) -> Image.Image:
        """Put the window's rounded bottom corners back over the capture."""
        patch, mask, at = self._corners
        cv.paste(patch, at, mask)
        return cv

    # -- the static frame

    def _build(self, wall) -> Image.Image:
        img = wallpaper((self.OW, self.OH), wall)
        x0, y0, x1, y1 = self.win
        r = self.radius
        if self.shadow:
            off, blur = self.shadow["offset"], self.shadow["blur"]
            m = Image.new("L", img.size, 0)
            ImageDraw.Draw(m).rounded_rectangle(
                [x0 + off / 4, y0 + off, x1 - off / 4, y1 + off], r,
                fill=int(255 * self.shadow["opacity"]))
            m = m.filter(ImageFilter.GaussianBlur(blur))
            img = Image.composite(Image.new("RGB", img.size, (4, 4, 14)), img, m)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle(self.win, r, fill=self.fill, outline=EDGE, width=1)
        d.rounded_rectangle([x0, y0, x1, y0 + self.bar_h + r], r, fill=BAR)
        d.rectangle([x0 + 1, y0 + self.bar_h, x1 - 1, y0 + self.bar_h + r], fill=self.fill)
        d.line([x0 + 1, y0 + self.bar_h, x1 - 1, y0 + self.bar_h], fill=(18, 18, 20))
        cy = y0 + self.bar_h / 2
        if self.buttons == "mac":
            br, gap = self.bar_h * 0.17, self.bar_h * 0.58
            for i, col in enumerate(BUTTONS):
                cx = x0 + self.bar_h * 0.58 + i * gap
                d.ellipse([cx - br, cy - br, cx + br, cy + br], fill=col)
        if self.title:
            f = ImageFont.truetype(SANS_SEMI, max(8, round(self.bar_h * 0.46)))
            d.text(((x0 + x1) / 2, cy), self.title, font=f, fill=TITLE_INK, anchor="mm")
        return img

    def _corner_patch(self):
        """The strip along the window's bottom edge, with a mask that keeps
        only what lies outside the rounded corners and on the outline."""
        x0, y0, x1, y1 = self.win
        r = self.radius + 2
        box = (x0 - 1, y1 - r, x1 + 2, y1 + 2)
        patch = self.base.crop(box)
        inside = Image.new("L", self.base.size, 0)
        ImageDraw.Draw(inside).rounded_rectangle(
            [x0 + 1, y0 + 1, x1 - 1, y1 - 1], self.radius - 1, fill=255)
        mask = Image.eval(inside.crop(box), lambda v: 255 - v)
        return patch, mask, (box[0], box[1])

    def _caption(self, head: str, sub: str) -> Image.Image:
        """Head and sub, centred in the band under the window, white over a
        soft dark glow so they hold on any part of the wallpaper."""
        key = (head, sub)
        if key in self._caps:
            return self._caps[key]
        w, h = self.OW, self.cap_h
        lines = [(t, size, font) for t, size, font in
                 ((head, self.head_size, SANS_BOLD), (sub, self.sub_size, SANS_SEMI)) if t]
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        glow = Image.new("L", (w, h), 0)
        total = sum(s for _, s, _ in lines) + (len(lines) - 1) * h * 0.06
        y = (h - total) / 2 + h * 0.04
        placed = []
        for text, size, face in lines:
            f = ImageFont.truetype(face, size)
            placed.append((text, f, y + size / 2))
            ImageDraw.Draw(glow).text((w / 2, y + size / 2 + 3), text, font=f,
                                      fill=200, anchor="mm")
            y += size + h * 0.06
        glow = glow.filter(ImageFilter.GaussianBlur(max(1, h // 33)))
        layer.paste((8, 6, 24, 255), (0, 0), glow)
        d = ImageDraw.Draw(layer)
        for i, (text, f, cy) in enumerate(placed):
            d.text((w / 2, cy), text, font=f,
                   fill=(255, 255, 255, 255) if i == 0 else (236, 238, 255, 255),
                   anchor="mm")
        self._caps[key] = layer
        return layer


def make(cfg: dict, out_size, title_default="Untitled"):
    return WindowChrome(cfg, out_size, title_default)
