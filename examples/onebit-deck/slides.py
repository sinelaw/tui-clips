"""An example 1-bit deck: three slides about a made-up app, one per idea.

Run through `tui-slides examples/onebit-deck/deck.json`, which calls this
with an output directory. Draw your own the same way: one Canvas per slide,
coordinates in output pixels, colour raised slide by slide.
"""
import os
import sys

from onebit import BLUE, GREEN, ORANGE, Canvas

DOT = 3  # 3px dots: 48px text, legible at phone size

OUT = sys.argv[1]
SIDES = [(100, 530), (550, 980)]


# 1. Black and white: two boxes, one tangle of parts in each.
c = Canvas(dot=DOT, color=0.0)
c.window(70, 140, 1010, 900, "app")
for (x0, x1), name in zip(SIDES, ("screen A", "screen B")):
    c.window(x0, 230, x1, 860, name)
    for k, (s, kind) in enumerate([("drawing", "ui"), ("storage", "data"),
                                   ("input", "ui"), ("network", "data")]):
        cx, cy = (x0 + x1) / 2, 360 + k * 128
        if kind == "ui":
            c.button(cx, cy, 340, 88, s)
        else:
            c.panel(cx, cy, 340, 88, s)
for (x0, x1) in SIDES:
    c.arrow((x0 + x1) / 2, 900, (x0 + x1) / 2, 1030)
    c.window(x0, 1030, x1, 1126)
    c.icon_label((x0 + x1) / 2, 1078, "computer", "disk")
c.save(os.path.join(OUT, "s1.png"))

# 2. Some colour: the same parts, split by a typed boundary.
c = Canvas(dot=DOT, color=0.5)
c.ants(30, 90, 1050, 1180)
c.tag(60, 90, "one process")
c.window(70, 140, 1010, 460, "Client", BLUE)
c.window(70, 760, 1010, 1140, "Server", GREEN)
for (x0, x1) in SIDES:
    cx = (x0 + x1) / 2
    c.button(cx - 108, 300, 204, 72, "drawing", BLUE)
    c.button(cx + 108, 300, 204, 72, "input", BLUE)
    c.panel(cx - 108, 950, 204, 72, "storage", GREEN)
    c.panel(cx + 108, 950, 204, 72, "network", GREEN)
    c.arrow(cx, 460, cx, 760, ORANGE, both=True)
c.label(540, 560, "storage.write()", outline=(221, 8, 6), strike=(221, 8, 6))
c.label(540, 650, "↓ save {doc}", ORANGE)
c.save(os.path.join(OUT, "s2.png"))

# 3. Full colour: the closing card.
c = Canvas(dot=DOT, color=1.0)
c.window(60, 420, 1020, 1320, "app")
c.wordmark(540, 760, "app", scale=6)
c.rule(930, 140, 940)
c.headline(540, 1040, "Same app.", px=5)
c.headline(540, 1170, "Clear layers.", px=5)
c.save(os.path.join(OUT, "s3.png"))
