"""An example 1-bit deck: three slides about a made-up app, one per idea.

Run through `tui-slides examples/onebit-deck/deck.json`, which calls this
with an output directory. Draw your own the same way: one Canvas per slide,
coordinates in output pixels, colour raised slide by slide.

4px dots make diagram text 64px tall, which is what still reads once a
phone shrinks a vertical video into its feed. That leaves room for about 30
characters across the frame, so keep labels short ("LSP", not "language
servers") and plan few, large boxes.
"""
import os
import sys

from onebit import BLUE, GREEN, ORANGE, RED, Canvas

OUT = sys.argv[1]
DOT = 4
SIDES = [(32, 532), (548, 1048)]


# 1. Black and white: two windows, one tangle of parts in each.
c = Canvas(dot=DOT, color=0.0)
c.window(24, 120, 1056, 860, "app")
for (x0, x1), name in zip(SIDES, ("A", "B")):
    c.window(x0, 220, x1, 840, f"screen {name}")
    for k, (s, kind) in enumerate([("drawing", "ui"), ("storage", "data"),
                                   ("input", "ui"), ("network", "data")]):
        cx, cy = (x0 + x1) / 2, 370 + k * 120
        (c.button if kind == "ui" else c.panel)(cx, cy, 420, 92, s)
for (x0, x1) in SIDES:
    c.arrow((x0 + x1) / 2, 860, (x0 + x1) / 2, 980)
    c.window(x0, 980, x1, 1080)
    c.icon_label((x0 + x1) / 2, 1030, "computer", "disk")
c.save(os.path.join(OUT, "s1.png"))

# 2. Some colour: the same parts, split by a typed boundary.
c = Canvas(dot=DOT, color=0.5)
c.ants(12, 72, 1068, 1240)
c.tag(32, 72, "one process")
c.window(24, 128, 1056, 500, "Client", BLUE)
c.window(24, 860, 1056, 1220, "Server", GREEN)
for (x0, x1) in SIDES:
    cx = (x0 + x1) / 2
    c.button(cx, 290, 420, 84, "drawing", BLUE)
    c.button(cx, 400, 420, 84, "input", BLUE)
    c.panel(cx, 1020, 420, 84, "storage", GREEN)
    c.panel(cx, 1130, 420, 84, "network", GREEN)
for x in (100, 980):
    c.arrow(x, 500, x, 860, ORANGE, both=True)
c.label(540, 600, "storage.write()", outline=RED, strike=RED)
c.headline(540, 740, "typed messages", ORANGE, px=6)
c.save(os.path.join(OUT, "s2.png"))

# 3. Full colour: the closing card.
c = Canvas(dot=DOT, color=1.0)
c.window(24, 400, 1056, 1360, "app")
c.wordmark(540, 720, "app", scale=6)
c.rule(940, 100, 980)
c.headline(540, 1080, "Same app.", px=6)
c.headline(540, 1220, "Clear layers.", px=6)
c.save(os.path.join(OUT, "s3.png"))
