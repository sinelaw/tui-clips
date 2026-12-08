#!/usr/bin/env python3
"""Regression tests. Run them with `python3 tests/test_tui_clips.py`.

They cover the things that were found the hard way and would otherwise be
found the hard way again: a cache that returned an image a pixel off, a note
that vanished with the band it was never part of, and a trim that has to land
on the event rather than near it.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
sys.path.insert(0, os.path.join(ROOT, "bin"))

from PIL import Image, ImageChops, ImageDraw, ImageStat  # noqa: E402

import capture as cap  # noqa: E402
import render  # noqa: E402
import xwdfile  # noqa: E402

FAILED: list[str] = []


def _bbox_of(pts):
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


def check(cond, msg):
    if not cond:
        FAILED.append(msg)
        print(f"  FAIL {msg}")
    else:
        print(f"  ok   {msg}")


def screen(path, w=600, h=400, shift=0):
    """a capture-shaped image with something in it to diff"""
    im = Image.new("RGB", (w, h), (12, 12, 16))
    for y in range(0, h, 20):
        for x in range(0, w, 3):
            v = (x + y + shift * 40) % 255
            im.putpixel((x, y), (v, 200 - v // 2, 80))
    im.save(path)
    return path


def spec_for(tmp, **render_over):
    r = {"rows": 20, "cols": 60, "size": [1080, 1080], "fps": 30,
         "title": "t", "timing": {"intro": 0.4, "zoom": 0.3, "hold": 0.5,
                                  "pan": 0.2, "outro": 0.3},
         "annotations": [{"rect": [0, 0, 20, 4], "note": "one"}]}
    r.update(render_over)
    return {"name": "t",
            "capture": {"geometry": "60x20", "font": "x",
                        "panes": {"solo": {"argv": ["x"]}}},
            "render": r}


# ---------------------------------------------------------------------------

def test_scaled_cache_is_keyed_on_the_size_it_produced(tmp):
    """two scales that share a cache key must share a size.

    The old key was `(tag, round(s, 4))` while the size came off the raw `s`,
    so two scales a ten-thousandth apart could collide on the key and hold
    images a pixel apart. It surfaced far from here, as `ValueError: images do
    not match` on a blend, and only for geometries where a scaled height
    happened to land on .5 -- which is why it looked like a terminal-size bug.
    """
    png = screen(os.path.join(tmp, "a.png"), 1000, 1000)
    r = render.make(spec_for(tmp), {"solo": png}, os.path.join(tmp, "f"))
    s1, s2 = 0.33746, 0.33754           # both round to 0.3375
    check(round(s1, 4) == round(s2, 4), "the two scales do share a cache key")
    check(r.size_at(s1) == r.size_at(s2),
          f"same key -> same size ({r.size_at(s1)} == {r.size_at(s2)})")
    # Two *tags*, which is what made this bite: one entry is filled at s1 and
    # another at s2, they are cached independently, and the frame that blends
    # them is where it goes wrong. One tag alone would hit the cache and hide
    # the whole thing.
    a = r.scaled(r.A, s1, "A")
    b = r.scaled(r.A, s2, "shot:x")
    check(a.size == b.size,
          f"two tags a hair apart in scale agree on size ({a.size}, {b.size})")
    try:
        Image.blend(a, b, 0.5)
        check(True, "the two scaled images can be blended")
    except ValueError as e:
        check(False, f"blend raised {e}")

    # The bug itself, spelled out: the old key rounded the scale but sized off
    # the raw one, so these two disagreed by a pixel.
    def old_size(scale):
        return (int(round(r.IW * scale)), int(round(r.IH * scale)))
    check(old_size(s1) != old_size(s2),
          f"the old sizing really did differ here "
          f"({old_size(s1)} vs {old_size(s2)}) -- this test would have failed")

    # a scale whose height lands exactly on .5 must still be stable
    for s in (0.3375, 0.5005, 0.12345):
        check(r.size_at(s) == r.size_at(s + 1e-9),
              f"scale {s} is stable against a rounding wobble")


def test_a_note_survives_band_false(tmp):
    """a beat with `band: false` still says its piece.

    Notes used to be drawn inside the band's own `if`, so a beat that turned
    the band off -- which is what a beat whose point is pure motion does --
    lost its note with it, and the words had to go on the beats either side.
    """
    png = screen(os.path.join(tmp, "a.png"))
    anns = [{"rect": [2, 2, 30, 8], "note": "the words", "band": False},
            {"rect": [2, 2, 30, 8], "band": False}]
    r = render.make(spec_for(tmp, annotations=anns), {"solo": png},
                    os.path.join(tmp, "f"))
    # mid-way through beat 0's hold, well past the zoom
    n = int((r.t["intro"] + r.t["zoom"] + r.hold(0) * 0.5) * r.fps)
    with_note = r.frame(n)

    anns2 = [dict(anns[0]), dict(anns[1])]
    del anns2[0]["note"]
    r2 = render.make(spec_for(tmp, annotations=anns2), {"solo": png},
                     os.path.join(tmp, "f2"))
    without = r2.frame(n)
    d = ImageChops.difference(with_note, without).getbbox()
    check(d is not None, "the note is drawn even though band is false")

    # and the band itself is still off: no dimming outside the rect
    r3 = render.make(spec_for(tmp, annotations=[
        {"rect": [2, 2, 30, 8], "note": "the words", "band": True}]),
        {"solo": png}, os.path.join(tmp, "f3"))
    check(ImageChops.difference(r3.frame(n), with_note).getbbox() is not None,
          "band: true still differs from band: false")


def test_pick_anchor(tmp):
    d = [1, 1, 9, 1, 1, 1, 1]
    check(cap.pick_anchor(d, "max-diff") == 3,
          "max-diff lands on the frame the change arrives at")
    d2 = [1, 8, 1, 1, 9, 1]
    check(cap.pick_anchor(d2, "first-change") == 2, "first-change takes the first")
    check(cap.pick_anchor(d2, "last-change") == 5, "last-change takes the last")
    # a scroll: a run of middling changes should beat a lone spike
    d3 = [9, 0, 0, 4, 4, 4, 4, 4, 0, 0]
    check(cap.pick_anchor(d3, "sustained") > 3,
          "sustained prefers the run over the spike")


def test_trim_keeps_the_event(tmp):
    """the kept window holds the change, a third in"""
    d = os.path.join(tmp, "run")
    os.makedirs(d, exist_ok=True)
    run = cap.Run("r", d, 5, "png")
    for i in range(40):
        # everything is still until frame 25, which is a different screen
        p = os.path.join(d, f"{i:04d}.png")
        screen(p, 240, 120, shift=0 if i < 25 else 7)
        run.frames.append((float(i), p))
    run.keep, run.anchor = 12, "max-diff"
    cap.trim(run, cap.Grabber("0", ":0"))
    kept = [int(os.path.basename(p)[:4]) for _, p in run.frames]
    check(len(kept) == 12, f"kept 12 frames, got {len(kept)}")
    check(25 in kept, f"the event frame (25) is in the window {kept[0]}..{kept[-1]}")
    check(kept.index(25) == 4, f"the event sits a third in (index {kept.index(25)})")
    check(len(os.listdir(d)) == 12, "the discarded frames are gone from disk")


def test_pointer(tmp):
    """the path is eased across a gesture, and parked means gone"""
    pts = [{"t": 0.0, "x": 0, "y": 10, "down": False, "visible": True},
           {"t": 0.1, "x": 0, "y": 10, "down": True, "visible": True},
           {"t": 0.5, "x": 100, "y": 10, "down": True, "visible": True},
           {"t": 0.6, "x": 100, "y": 10, "down": False, "visible": True},
           {"t": 2.0, "x": 999, "y": 999, "down": False, "visible": False}]
    p = render.Pointer(pts)
    check(p.at(-1.0) is None, "no pointer before the first sample")
    check(p.at(2.5) is None, "no pointer once a step has parked it")
    mid = p.at(0.3)
    check(mid is not None and 0 < mid[0] < 100, "the pointer is mid-travel")
    # eased, not linear: at the midpoint of the gesture it is near the middle,
    # but a quarter in it has covered less than a quarter of the distance
    q = p.at(0.1 + 0.5 * 0.25)
    check(q[0] < 25, f"eased in rather than linear (x={q[0]:.1f} at 25%)")
    bump = p.at(0.12)
    check(bump[2] > 0, "the click bump is showing just after the press")
    check(p.at(0.55)[2] == 0, "the bump has settled by the end")


def donut_spec(**over):
    dn = {"unit": "MB", "items": [
        {"label": "Trees", "value": 148, "note": "one per buffer"},
        {"label": "Ropes", "value": 96, "note": "chunked"},
        {"label": "Rest", "value": 6, "note": "small"}]}
    dn.update(over.pop("donut", {}))
    r = {"size": [480, 480], "fps": 20, "title": "t",
         "intro_caption": ["i", "j"], "outro_caption": ["o", "p"],
         "timing": {"grow": .3, "intro": .3, "move": .2, "hold": .3,
                    "regroup": .2, "outro": .3},
         "donut": dn}
    r.update(over)
    return {"name": "d", "render": r}


def test_donut_ranks_and_fills_the_circle(tmp):
    """the reading order is the ranking, and the sections are a whole"""
    sp = donut_spec()
    sp["render"]["donut"]["items"].insert(0, {"label": "Tiny", "value": 2})
    r = render.make(sp, {}, os.path.join(tmp, "f"))
    check([d["label"] for d in r.items] == ["Trees", "Ropes", "Rest", "Tiny"],
          f'sorted by value: {[d["label"] for d in r.items]}')
    check(abs(sum(d["share"] for d in r.items) - 1.0) < 1e-9,
          "the shares sum to one")
    check(abs(r.items[-1]["a1"] - r.items[0]["a0"] - 360.0) < 1e-9,
          "the sections close the circle with no angle left over")
    # `sort: false` is how a breakdown that means something in its own order
    # -- a timeline, a call stack -- keeps it
    r2 = render.make(donut_spec(donut={"sort": False, "items": [
        {"label": "b", "value": 1}, {"label": "a", "value": 9}]}), {},
        os.path.join(tmp, "f2"))
    check([d["label"] for d in r2.items] == ["b", "a"], "sort: false is obeyed")


def test_donut_visits_every_section_once(tmp):
    """one move and one hold each, in rank order, between the establishing
    shots -- and `visit: false` keeps a section out of the walk without
    keeping it out of the ring"""
    sp = donut_spec()
    sp["render"]["donut"]["items"][2]["visit"] = False
    r = render.make(sp, {}, os.path.join(tmp, "f"))
    kinds = [s["kind"] for s in r.timeline]
    check(kinds == ["grow", "intro", "move", "hold", "move", "hold",
                    "regroup", "outro"], f"storyboard is {kinds}")
    check([s["focus"] for s in r.timeline if s["kind"] == "hold"] == [0, 1],
          "the un-visited section gets no beat")
    check(len(r.items) == 3, "... but it is still drawn")
    check(abs(r.total() - (.3 + .3 + 2 * (.2 + .3) + .2 + .3)) < 1e-9,
          f"duration is the sum of the beats ({r.total():.2f}s)")


def test_donut_hold_is_per_item(tmp):
    """a section with more to read gets longer to read it in.

    `timing.hold` is the clip's dwell; an item's own `hold` overrides it, which
    is what a three-line description on one section and two words on the next
    needs. Everything else about the beat is unchanged -- it is the dwell that
    varies, not the framing.
    """
    sp = donut_spec()
    sp["render"]["donut"]["items"][0]["hold"] = 5.0
    sp["render"]["donut"]["items"][2]["hold"] = 0.4
    r = render.make(sp, {}, os.path.join(tmp, "f"))
    holds = [(r.items[s["focus"]]["label"], s["dur"])
             for s in r.timeline if s["kind"] == "hold"]
    check(holds == [("Trees", 5.0), ("Ropes", r.t["hold"]), ("Rest", 0.4)],
          f"each item dwells for its own hold, else the clip's ({holds})")
    base = render.make(donut_spec(), {}, os.path.join(tmp, "f2"))
    check(abs(r.total() - (base.total() - 2 * r.t["hold"] + 5.4)) < 1e-9,
          f"and the clip is that much longer ({r.total():.2f}s vs "
          f"{base.total():.2f}s)")
    # the beat itself is the same beat: same camera, same card
    check(r.section_view[0][0] == base.section_view[0][0],
          "a longer hold does not re-frame the section")


def test_donut_camera_closes_in_and_comes_back(tmp):
    """a section is read closer than the whole, the smaller the closer"""
    r = render.make(donut_spec(), {}, os.path.join(tmp, "f"))
    whole = r.scale
    zooms = []
    for i in r.visit:
        s = r.section_view[i][0][0]
        zooms.append(s / whole)
        check(s >= whole - 1e-6,
              f'{r.items[i]["label"]} is read no further away than the whole '
              f"({s:.1f} vs {whole:.1f})")
        check(s <= whole * r.max_zoom + 1e-6,
              f'{r.items[i]["label"]} is held to max_zoom ({s / whole:.2f}x)')
    check(zooms == sorted(zooms),
          f"the smaller the share the closer the camera goes ({zooms})")
    # the travel lifts away and settles again rather than sliding flat across
    a, b = r.section_view[0][0], r.section_view[1][0]
    mid = r._cam_lerp(a, b, 0.5, render.PULLBACK)[0]
    check(mid < min(a[0], b[0]),
          f"the camera pulls back over the middle of a travel ({mid:.1f})")
    check(abs(r._cam_lerp(a, b, 0.0, render.PULLBACK)[0] - a[0]) < 1e-6
          and abs(r._cam_lerp(a, b, 1.0, render.PULLBACK)[0] - b[0]) < 1e-6,
          "and lands exactly where it was going")


def test_donut_card_is_outside_the_ring_and_in_a_corner(tmp):
    """the framing is chosen to fit the card, not the other way round.

    The card goes beyond the section's rim, on the far side from the middle of
    the ring, and is then slid into the corner of the frame on that side --
    pushing the hole off screen when that is what it takes.
    """
    items = [{"label": "Aye", "value": 148, "note": "the big one"},
             {"label": "Bee", "value": 96, "note": "the next"},
             {"label": "Cee", "value": 40, "note": "smaller"},
             {"label": "Dee", "value": 9, "note": "a sliver"}]
    r = render.make(donut_spec(donut={"items": items}), {},
                    os.path.join(tmp, "f"))
    for i in r.visit:
        cam, (px, py) = r.section_view[i]
        c, item = r.cards[i], r.items[i]
        box = (px - c["w"] / 2, py - c["h"] / 2,
               px + c["w"] / 2, py + c["h"] / 2)
        # clear of the ring: every corner of the card is outside the rim
        ox, oy = r._pt(cam, 0.0, 0.0)
        near = min(math.hypot(qx - ox, qy - oy)
                   for qx in (box[0], box[2]) for qy in (box[1], box[3]))
        check(near > cam[0] * (1.0 + render.POP),
              f'{item["label"]}: the card clears the ring by '
              f"{near - cam[0] * (1.0 + render.POP):.0f}px")
        # on the far side of the section from the middle
        mid = math.radians((item["a0"] + item["a1"]) / 2)
        dot = ((px - ox) * math.cos(mid) + (py - oy) * math.sin(mid))
        check(dot > 0, f'{item["label"]}: the card is away from the centre')
        # and in frame, having been slid as far out as it would go
        check(box[0] >= r.vp[0] - 1 and box[2] <= r.vp[0] + r.vp[2] + 1
              and box[1] >= r.vp[1] - 1 and box[3] <= r.vp[1] + r.vp[3] + 1,
              f'{item["label"]}: the card is inside the frame')
        # the whole section is on screen: that is what the camera is for
        wr = _bbox_of([r._pt(cam, *q) for q in r._wedge(i, pop=render.POP)])
        check(wr[0] >= r.vp[0] - 1 and wr[2] <= r.vp[0] + r.vp[2] + 1
              and wr[1] >= r.vp[1] - 1 and wr[3] <= r.vp[1] + r.vp[3] + 1,
              f'{item["label"]}: the whole section is on screen')
    # and at least one beat did push the hole off the frame
    off = sum(not (r.vp[0] <= r._pt(r.section_view[i][0], 0.0, 0.0)[0]
                   <= r.vp[0] + r.vp[2]
                   and r.vp[1] <= r._pt(r.section_view[i][0], 0.0, 0.0)[1]
                   <= r.vp[1] + r.vp[3]) for i in r.visit)
    check(off > 0, f"{off} of {len(r.visit)} beats push the hole off screen")


def test_donut_labels_do_not_overlap(tmp):
    """ten sections is ten labels down two columns, and a column that has run
    out of room spreads rather than stacks"""
    items = [{"label": f"Item number {i}", "value": 20 - i} for i in range(10)]
    r = render.make(donut_spec(donut={"items": items}), {},
                    os.path.join(tmp, "f"))
    # measured where they are drawn, not where they were asked for: the two
    # lines of a label are set above and below its point, so a column that
    # clears by its own spacing can still have the name of one sitting on the
    # number of the one above
    def block(i):
        y = r.centre[1] + r.labels[i]["text"][1]
        return (y - 15 * r.uk - r.f_lab.size / 2,
                y + 16 * r.uk + r.f_val.size / 2)
    for side in (1, -1):
        col = sorted(block(i) for i, L in r.labels.items() if L["side"] == side)
        worst = min((b[0] - a[1] for a, b in zip(col, col[1:])), default=99)
        check(worst >= 0,
              f"side {side}: no label is drawn over the next "
              f"(closest pair clears by {worst:.1f}px)")
        check(col[0][0] >= r.vp[1] and col[-1][1] <= r.estab_y,
              f"side {side}: the column stays clear of the header and the "
              "establishing caption")
    # and the whole figure came down to make room for the long names
    short = render.make(donut_spec(donut={"items": [
        {"label": "A", "value": 1}, {"label": "B", "value": 1}]}), {},
        os.path.join(tmp, "f2"))
    check(short.scale > r.scale,
          f"short labels buy a bigger ring ({short.scale:.0f} vs "
          f"{r.scale:.0f})")


def test_donut_labels_never_move(tmp):
    """the labels are cut in and out around the camera, never carried by it.

    Laid out in world coordinates they travel with the ring, so a zoom deals
    six of them outwards across the frame and off it -- movement the eye reads
    as the labels doing something, at the one moment the camera is what is
    supposed to be moving. So: they are only ever up while the camera is
    sitting on the whole figure, and while they are up they are in one place.
    """
    r = render.make(donut_spec(), {}, os.path.join(tmp, "f"))
    seen, moving = 0, 0
    for n in range(int(round(r.total() * r.fps))):
        s, u, _ = r.at(n / r.fps)
        a = (r.cut_alpha(s, u, s is r.timeline[-1]) if s["labels"] else 0.0)
        cam = r._cam_lerp(s["cam0"], s["cam1"], render.ease(u), s["arc"])
        off = max(abs(cam[k] - r.cam_whole[k]) for k in range(3)) > 1e-6
        seen += a > 0
        moving += a > 0 and off
    check(seen > 0, f"the labels are up for {seen} frames")
    check(moving == 0,
          f"and for none of them is the camera off the whole figure ({moving})")
    # a label's position is a constant, not a function of the frame
    check(all(isinstance(v, tuple) and len(v) == 2
              for L in r.labels.values()
              for k, v in L.items() if k != "side"),
          "every label point is a fixed canvas offset")


def test_donut_card_carries_the_description(tmp):
    """the note is on the card, beside the section, not in a bar at the bottom.

    The bar is gone: a reader whose eye is in the middle of the frame does not
    read a strip along the bottom of it.
    """
    note = "one per open buffer, kept whole so an edit reparses a subtree"
    sp = donut_spec()
    sp["render"]["donut"]["items"][0]["note"] = note
    r = render.make(sp, {}, os.path.join(tmp, "f"))
    check(not hasattr(r, "cap_y"), "a donut has no caption bar to draw into")
    check(r.vp[1] + r.vp[3] == r.H,
          "and the picture runs to the bottom of the frame")
    wrapped = r._wrap(note, r.f_note, render.CARD_TEXT * r.uk)
    check(len(wrapped) > 1 and " ".join(wrapped) == note,
          f"the note wraps to {len(wrapped)} lines and loses nothing")
    check(all(r.f_note.getlength(ln) <= render.CARD_TEXT * r.uk
              for ln in wrapped), "no wrapped line runs past the card")
    # mid-hold on section 0, the words are on screen
    mid = int((r.t["grow"] + r.t["intro"] + r.t["move"] + r.t["hold"] / 2)
              * r.fps)
    with_note = r.frame(mid)
    sp2 = donut_spec()
    sp2["render"]["donut"]["items"][0]["note"] = ""
    r2 = render.make(sp2, {}, os.path.join(tmp, "f2"))
    check(ImageChops.difference(with_note, r2.frame(mid)).getbbox() is not None,
          "the card is drawn differently for a section that has a note")


def test_donut_renders_every_beat(tmp):
    """every frame of the storyboard draws, and none of them is empty"""
    r = render.make(donut_spec(), {}, os.path.join(tmp, "f"))
    n = int(round(r.total() * r.fps))
    blank = Image.new("RGB", (r.W, r.H), r.th["bg"])
    for k in range(0, n, 2):
        im = r.frame(k)
        if ImageChops.difference(im, blank).getbbox() is None:
            check(False, f"frame {k} is empty")
            return
    check(True, f"all {n} frames draw something")
    # The ring really is a ring. `total: ""` empties the hole first, since the
    # thing that normally stands in it would answer this question the wrong
    # way round.
    r2 = render.make(donut_spec(donut={"total": ""}), {}, os.path.join(tmp, "f2"))
    mid = r2.frame(int((r2.t["grow"] + r2.t["intro"] * 0.5) * r2.fps))
    cx, cy = r2.centre
    band = (1.0 + r2.inner) / 2 * r2.scale
    check(mid.getpixel((int(cx), int(cy))) == r2.th["bg"], "the hole is a hole")
    check(mid.getpixel((int(cx + band), int(cy))) != r2.th["bg"],
          "and the band around it is not")


def test_donut_refuses_a_spec_it_cannot_draw(tmp):
    for bad, why in (
            ({"items": []}, "no items"),
            ({"items": [{"label": "a"}]}, "an item with no value"),
            ({"items": [{"label": "a", "value": -1}]}, "a negative value"),
            ({"items": [{"label": "a", "value": 0}]}, "values summing to zero"),
            ({"thickness": 1.5}, "a thickness outside the ring")):
        try:
            render.make(donut_spec(donut=bad), {}, os.path.join(tmp, "f"))
            check(False, f"{why} was accepted")
        except SystemExit:
            check(True, f"{why} is refused")
    sp = donut_spec()
    sp["capture"] = {"panes": {"solo": {"argv": ["x"]}}}
    try:
        render.mode_of(sp)
        check(False, "a donut spec that also films something was accepted")
    except SystemExit:
        check(True, "a donut spec cannot also name capture.panes")


def test_donut_ansi_style_is_selected_by_the_spec(tmp):
    """`style: "ansi"` prints the clip; anything else is refused"""
    sp = donut_spec()
    check(type(render.make(sp, {}, os.path.join(tmp, "f"))).__name__
          == "DonutRenderer", "the default style draws")
    sp["render"]["donut"]["style"] = "ansi"
    r = render.make(sp, {}, os.path.join(tmp, "f2"))
    check(type(r).__name__ == "AnsiDonutRenderer", "ansi style prints")
    check(r.ramp == render.CHARSETS["unicode"], "and defaults to the full set")
    # a set is only ever a string, so the characters themselves work too
    sp["render"]["donut"]["charset"] = "#@ ."
    check(render.make(sp, {}, os.path.join(tmp, "f3")).ramp == "#@ .",
          "a literal string is a charset")
    for bad, why in (({"style": "crt"}, "an unknown style"),
                     ({"style": "ansi", "charset": "x"}, "a one-character set"),
                     ({"style": "ansi", "focus": [4, 40]}, "focus the wrong way round")):
        try:
            render.make(donut_spec(donut=bad), {}, os.path.join(tmp, "f4"))
            check(False, f"{why} was accepted")
        except SystemExit:
            check(True, f"{why} is refused")


def test_donut_ansi_focus_pulls_only_when_the_camera_rests(tmp):
    """the ring is sharp exactly when it is being looked at.

    A character grid that moves crawls -- cells pop between glyphs as the
    shape slides under them, and the eye reads the popping rather than the
    motion. So nothing is ever both sharp and travelling.
    """
    sp = donut_spec()
    sp["render"]["donut"]["style"] = "ansi"
    r = render.make(sp, {}, os.path.join(tmp, "f"))
    seen = {}
    for n in range(int(round(r.total() * r.fps))):
        s, u, _ = r.at(n / r.fps)
        f = r.focus_at(s, u, s is r.timeline[-1])
        seen.setdefault(s["kind"], []).append(f)
    for kind in ("grow", "move", "regroup"):
        check(max(seen.get(kind, [0])) == 0.0,
              f"{kind} is coarse throughout")
    for kind in ("intro", "hold", "outro"):
        check(max(seen[kind]) > 0.99, f"{kind} reaches full focus")
    check(seen["hold"][0] < 0.2 and seen["hold"][-1] < 0.5,
          "a hold arrives out of focus and lets go before the next travel")
    check(seen["outro"][-1] > 0.99,
          "... but the last beat has nothing to let go for")
    # the grid coarsens monotonically as the focus backs off
    cells = [r.cell_at(f / 10) for f in range(11)]
    check(cells == sorted(cells, reverse=True) and cells[0] == r.coarse
          and cells[-1] == r.fine,
          f"the cell runs {r.coarse}px -> {r.fine}px without reversing ({cells})")


def test_donut_ansi_renders_every_beat(tmp):
    """every frame prints something, and the sharp ones are not a grid"""
    sp = donut_spec()
    sp["render"]["donut"].update({"style": "ansi", "charset": "shades"})
    r = render.make(sp, {}, os.path.join(tmp, "f"))
    blank = Image.new("RGB", (r.W, r.H), r.th["bg"])
    n = int(round(r.total() * r.fps))
    for k in range(0, n, 3):
        if ImageChops.difference(r.frame(k), blank).getbbox() is None:
            check(False, f"frame {k} is empty")
            return
    check(True, f"all {n} frames print something")
    # the characters are measured off the font at the size they are printed,
    # so the set spans a real range of ink rather than a nominal one
    ink = [d for _, _, d in r._masks_for(r.fine)]
    check(ink[0] == 0.0 and ink[-1] > 0.8,
          f"the set runs from blank to nearly solid ({ink[0]:.2f}..{ink[-1]:.2f})")


def _tui_clip():
    import importlib.util
    from importlib.machinery import SourceFileLoader
    ld = SourceFileLoader("tui_clip", os.path.join(ROOT, "bin", "tui-clip"))
    mod = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("tui_clip", ld))
    ld.exec_module(mod)
    return mod


def test_reel_namespaces_each_scene_and_cuts_between_them(tmp):
    """a reel is scenes cut together, each filmed as it would be alone"""
    import json
    mod = _tui_clip()
    out = os.path.join(tmp, "out")
    for key, shift in (("one", 0), ("two", 3)):
        d = os.path.join(out, key)
        os.makedirs(os.path.join(d, "shots"))
        screen(os.path.join(d, "solo.png"), shift=shift)
        screen(os.path.join(d, "shots", "solo-card.png"), shift=shift + 1)
        sc = spec_for(tmp, annotations=[
            {"rect": [0, 0, 20, 4], "shot": "card", "head": key},
            {"rect": [0, 4, 20, 8], "view": "top"}],
            views={"top": {"rows": [0, 10]}})
        sc["name"] = f"app-1.2-{key}"      # a name with dots in it
        sc["capture"]["keys"] = [{"shot": "card"}]
        with open(os.path.join(tmp, f"{key}.json"), "w") as fh:
            json.dump(sc, fh)
    reel_spec = {"name": "r",
                 "reel": ["one.json", {"spec": "two.json",
                                       "transition": "shatter"}],
                 "render": spec_for(tmp)["render"]}
    spec, panes, caps, shots, runs = mod.reel(reel_spec, tmp, out, True)
    a = spec["render"]["annotations"]
    check([x["shot"] for x in a] == ["one.card", "one", "two.card", "two"],
          "each beat names its scene's shot, or the scene's final screen")
    check(a[1]["view"] == "one.top" and "two.top" in spec["render"]["views"],
          "views are the scene's own")
    check(a[2].get("transition") == "shatter" and "transition" not in a[0],
          "the entry's transition is the cut into it, and the first has none")
    check(shots["two"].endswith(os.path.join("two", "solo.png")),
          "a scene's final screen is filmed into its own directory")
    check(render.mode_of(spec) == "solo", "and the whole renders as a solo clip")
    r = render.make(spec, caps, os.path.join(tmp, "frames"), shots, runs)
    check(r.total() > 0 and r.frame(int(r.total() * r.fps) // 2) is not None,
          "which draws")


def test_draft_sizes(tmp):
    """derived, so nobody meets 'width not divisible by 2'"""
    # bin/tui-clip has no .py extension, so it needs its loader naming
    import importlib.util
    from importlib.machinery import SourceFileLoader
    ld = SourceFileLoader("tui_clip", os.path.join(ROOT, "bin", "tui-clip"))
    mod = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("tui_clip", ld))
    ld.exec_module(mod)
    draft = mod.draft
    for size in ([1080, 1080], [1082, 723], [1920, 1080], [7, 9]):
        sp = {"render": {"size": list(size), "fps": 60}}
        draft(sp)
        w, h = sp["render"]["size"]
        check(w % 2 == 0 and h % 2 == 0,
              f"{size} -> {w}x{h}, both even for libx264")
        check(sp["render"]["fps"] == 30, "draft drops to 30fps")
    sp = {"render": {"size": [1080, 1080], "fps": 60,
                     "chrome": {"scale": 3}}}
    draft(sp)
    w, h = sp["render"]["size"]
    cs = sp["render"]["chrome"]["scale"]
    check(w % cs == 0 and h % cs == 0,
          f"chrome draft {w}x{h} still divides by its scale {cs}")
    check(w % 2 == 0 and h % 2 == 0, "and is still even")


def test_window_chrome_frames_the_capture(tmp):
    """a window chrome puts the capture under its title bar, and gives the
    window back its rounded corners after the capture is pasted square"""
    import chrome_window
    check("window" in render.CHROMES, "render knows the window chrome")
    c = chrome_window.make({"style": "window", "title": "xterm"}, (1920, 1080))
    x, y, w, h = c.viewport()
    x0, y0, x1, y1 = c.win
    check(x0 < x and x + w < x1 and y0 + c.bar_h <= y and y + h < y1,
          f"viewport {c.viewport()} inside the window {c.win}, under its bar")
    cv = c.frame("", "")
    check(cv.size == (1920, 1080), "a frame is the whole output")
    cv.paste((255, 0, 0), (x, y, x + w, y + h))      # a capture, pasted square
    cv = c.finish(cv)
    check(cv.getpixel((x + w // 2, y + h // 2)) == (255, 0, 0),
          "the capture shows through the window")
    check(cv.getpixel((x0 + 1, y1 - 1)) != (255, 0, 0),
          "the window's rounded bottom corner is drawn back over it")
    # A draft is the same picture, smaller.
    d = chrome_window.make({"style": "window"}, (960, 540))
    dx, dy, dw, dh = d.viewport()
    check(abs(dx * 2 - x) <= 2 and abs(dw * 2 - w) <= 4 and abs(dh * 2 - h) <= 4,
          f"draft viewport {d.viewport()} is half of {c.viewport()}")
    # A caption fades with its alpha, all the way to nothing.
    check(ImageChops.difference(c.frame("Head", "sub", alpha=0), c.base).getbbox() is None,
          "a caption at alpha 0 leaves the frame untouched")
    check(ImageChops.difference(c.frame("Head", "sub"), c.base).getbbox() is not None,
          "a caption at full alpha is drawn")
    # Wallpapers: a flat colour, and an image scaled to cover the frame.
    flat = chrome_window.wallpaper((64, 36), "#102030")
    check(flat.getcolors() == [(64 * 36, (16, 32, 48))], "a #rrggbb wallpaper is flat")
    src = os.path.join(tmp, "wall.png")
    Image.new("RGB", (10, 10), (1, 2, 3)).save(src)
    check(chrome_window.wallpaper((64, 36), src).size == (64, 36),
          "an image wallpaper covers the frame")


def test_xwd_roundtrip(tmp):
    """our reader agrees with ImageMagick, where both are available"""
    if not shutil.which("xwd") or not shutil.which("Xvfb"):
        print("  skip xwd round-trip (no xwd/Xvfb here)")
        return
    disp = ":95"
    xv = subprocess.Popen(["Xvfb", disp, "-screen", "0", "300x200x24",
                           "-nolisten", "tcp"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
    try:
        import time
        time.sleep(2)
        env = {**os.environ, "DISPLAY": disp}
        raw = os.path.join(tmp, "root.xwd")
        r = subprocess.run(["xwd", "-silent", "-root", "-out", raw], env=env)
        if r.returncode != 0:
            print("  skip xwd round-trip (xwd would not run)")
            return
        im = xwdfile.load(raw)
        check(im.size == (300, 200), f"read the dump at {im.size}")
        if shutil.which("convert"):
            png = os.path.join(tmp, "root.png")
            subprocess.run(["convert", raw, png], check=True)
            ref = Image.open(png).convert("RGB")
            check(ImageChops.difference(im, ref).getbbox() is None,
                  "pixel-identical to ImageMagick's decode")
    finally:
        xv.kill()


def solid(path, rgb, w=600, h=400):
    """a flat screen, so a pixel sample says which of two screens it came from"""
    Image.new("RGB", (w, h), rgb).save(path)
    return path


def test_swipe_replaces_a_row_left_to_right(tmp):
    """the rename wipe shows one name per pixel, and only on the rows named.

    A dissolve between two screens that differ only in the text of some rows
    reads as a blur: both strings are legible at once through the middle of
    it. The wipe has a hard edge, so a pixel is either the old name or the
    new one -- and the rows nobody named must not move at all, which is what
    keeps a folder header from flickering under a cascade.
    """
    a = solid(os.path.join(tmp, "a.png"), (200, 0, 0))
    b = solid(os.path.join(tmp, "b.png"), (0, 0, 200))
    ann = [{"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 1.0,
            "swipe": {"to": "b", "rows": [5], "at": 0.0, "row": 1.0,
                      "stagger": 0.0, "edge": 0}}]
    r = render.make(spec_for(tmp, annotations=ann), {"solo": a},
                    os.path.join(tmp, "f"), {"a": a, "b": b})
    red, blue = (200, 0, 0), (0, 0, 200)
    mid_y = int(5 * r.RH + r.RH / 2)          # a scanline inside row 5
    off_y = int(4 * r.RH + r.RH / 2)          # a row nobody named

    start = r.screen(0, 0.0, 1.0)
    check(start.getpixel((10, mid_y)) == red, "before its turn the row is the old screen")

    half = r.screen(0, 0.5, 1.0)
    w = half.size[0]
    check(half.getpixel((10, mid_y)) == blue, "mid-wipe the left of the row has changed")
    check(half.getpixel((w - 10, mid_y)) == red, "mid-wipe the right of the row has not")
    check(half.getpixel((10, off_y)) == red, "a row the swipe never named is untouched")

    end = r.screen(0, 0.999, 1.0)
    check(end.getpixel((10, mid_y)) == blue, "after its turn the row is the new screen")
    check(end.getpixel((w - 10, mid_y)) == blue, "... all the way across")
    check(end.getpixel((10, off_y)) == red, "and the unnamed row still is not")


def test_a_centered_tag_sits_in_the_middle_of_the_frame(tmp):
    """`at: center` is the middle of the frame, both ways"""
    cap = screen(os.path.join(tmp, "a.png"))
    for at, want in (("center", "mid"), ("center-right", "right")):
        sp = spec_for(tmp, annotations=[
            {"rect": [0, 0, 20, 4], "tag": {"text": "Tokyo Night", "at": at}}])
        r = render.make(sp, {"solo": cap}, os.path.join(tmp, "f"))
        ov = Image.new("RGBA", (1080, 1080), (0, 0, 0, 0))
        r.tag(ov, 0, 255, (1080, 1080))
        x0, y0, x1, y1 = ov.getchannel("A").getbbox()
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        check(abs(cy - 540) < 40, f"{at}: vertically centred ({cy:.0f})")
        if want == "mid":
            check(abs(cx - 540) < 20, f"{at}: horizontally centred ({cx:.0f})")
        else:
            check(cx > 700, f"{at}: still against the right edge ({cx:.0f})")
    sp = spec_for(tmp, annotations=[
        {"rect": [0, 0, 20, 4], "tag": {"text": "Detach", "at": "top-center",
                                        "y": 0.25}}])
    r = render.make(sp, {"solo": cap}, os.path.join(tmp, "f"))
    ov = Image.new("RGBA", (1080, 1080), (0, 0, 0, 0))
    r.tag(ov, 0, 255, (1080, 1080))
    x0, y0, x1, y1 = ov.getchannel("A").getbbox()
    check(abs((y0 + y1) / 2 - 270) < 40, f"y places the words' middle ({(y0 + y1) / 2:.0f})")
    lines = r.wrap_tag("Orchestrator opens\nas a daemon", r.f_note, 10_000)
    check(len(lines) == 2, "a newline breaks the line even with room to spare")


def test_swipe_staggers_the_rows_it_is_given(tmp):
    """rows go one after another, in the order listed, not all at once."""
    a = solid(os.path.join(tmp, "a.png"), (200, 0, 0))
    b = solid(os.path.join(tmp, "b.png"), (0, 0, 200))
    ann = [{"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 2.0,
            "swipe": {"to": "b", "rows": [5, 6], "at": 0.0, "row": 0.4,
                      "stagger": 0.8, "edge": 0}}]
    r = render.make(spec_for(tmp, annotations=ann), {"solo": a},
                    os.path.join(tmp, "f"), {"a": a, "b": b})
    y5 = int(5 * r.RH + r.RH / 2)
    y6 = int(6 * r.RH + r.RH / 2)
    red, blue = (200, 0, 0), (0, 0, 200)
    # t = 0.5s: row 5 finished at 0.4s, row 6 does not start until 0.8s
    im = r.screen(0, 0.25, 1.0)
    check(im.getpixel((10, y5)) == blue, "the first row has gone over")
    check(im.getpixel((10, y6)) == red, "the second has not started")
    # t = 1.2s: row 6 finished at 1.2s
    im2 = r.screen(0, 0.6, 1.0)
    check(im2.getpixel((10, y6)) == blue, "the second row follows it")


def test_at_holds_a_deadline_that_sleeps_would_drift_off(tmp):
    """`at` is absolute; a run of `sleep`s is not.

    The cost of the steps between two sleeps -- a grab per shot, a settle per
    key -- is not in the numbers a spec writes down, so a long sequence of
    sleeps lands progressively late. Over twenty-five shots of the dock clip
    that was more than a whole step, and the last few shots photographed a
    screen whose state had already moved on.
    """
    import time as _t

    def elapsed(steps, work=0.04):
        """walk steps the way tui-capture does, charging `work` per action"""
        t0 = _t.monotonic()
        origin = None
        for kind, value in steps:
            if kind == "sleep":
                _t.sleep(float(value))
            elif kind == "mark":
                origin = _t.monotonic()
            elif kind == "at":
                if origin is None:
                    origin = t0
                late = _t.monotonic() - (origin + float(value))
                if late < 0:
                    _t.sleep(-late)
            else:
                _t.sleep(work)          # a shot costs a grab
        return _t.monotonic() - (origin if origin is not None else t0)

    n, gap = 6, 0.05
    by_sleep = [("mark", None)]
    for _ in range(n):
        by_sleep += [("sleep", gap), ("shot", "x")]
    by_at = [("mark", None)]
    for i in range(n):
        by_at += [("at", round((i + 1) * gap, 3)), ("shot", "x")]

    want = n * gap
    drifted = elapsed(by_sleep) - want
    held = elapsed(by_at) - want
    check(drifted > 0.15,
          f"summed sleeps drift late ({drifted:+.3f}s over {n} shots)")
    check(abs(held) < 0.05,
          f"`at` holds the deadline ({held:+.3f}s over the same {n})")
    check(held < drifted, "and it is the better of the two")


def test_mark_and_at_reach_tui_capture(tmp):
    """the two new steps survive the spec -> tui-capture translation"""
    # bin/tui-clip has no .py suffix, so it needs the loader naming the
    # source type outright; spec_from_file_location alone returns no loader.
    import importlib.util
    from importlib.machinery import SourceFileLoader
    path = os.path.join(ROOT, "bin", "tui-clip")
    sp = importlib.util.spec_from_loader("tui_clip", SourceFileLoader("tui_clip", path))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    check(mod.step_argv({"mark": True}, "solo", tmp, {}) == ["--mark"],
          "a mark step becomes --mark")
    check(mod.step_argv({"at": 12.5}, "solo", tmp, {}) == ["--at", "12.5"],
          "an at step becomes --at")


def test_shatter_breaks_the_old_screen_and_sweeps_the_new_one_in(tmp):
    """the outgoing screen leaves in pieces; the incoming one arrives behind.

    A push and a wipe both say "and then this". A shatter is for the one
    boundary in a clip that is not continuous -- a different part of the same
    window rather than a later state of the same part -- so the test is that
    the two screens are doing *different* things at the same moment: the old
    one is coming apart, on a curve that leaves it readable until it does,
    and the new one is sweeping in behind it.
    """
    a = solid(os.path.join(tmp, "a.png"), (200, 0, 0))
    b = solid(os.path.join(tmp, "b.png"), (0, 0, 200))
    ann = [{"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 0.5},
           {"shot": "b", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 0.5, "transition": "shatter",
            "shatter": {"cols": 6, "rows": 4, "spread": 1.2, "spin": 0}}]
    r = render.make(spec_for(tmp, annotations=ann,
                             timing={"intro": 0, "zoom": 0, "hold": 0.5,
                                     "pan": 0.2, "push": 0.6, "outro": 0.2}),
                    {"solo": a}, os.path.join(tmp, "f"), {"a": a, "b": b})

    check(r.gap(0) == 0.6, "a shatter takes `push`'s travel when it has none of its own")

    w = h = 400

    def at(pan):
        lay = Image.new("RGB", (w, h), (0, 0, 0))
        r.shattered(lay, 0, 1, pan, w, h)
        return lay

    def moved(im):
        """how far the frame has travelled from the whole old screen"""
        d = ImageChops.difference(im, at(0.0))
        return sum(ImageStat.Stat(d).mean) / 3.0

    check(at(0.0).getpixel((w // 2, h // 2)) == (200, 0, 0),
          "at the start of the travel the old screen is still whole")
    # Quadratic: a tenth of the way in, almost nothing has happened yet, which
    # is what keeps the outgoing picture readable up to the moment it breaks.
    early, mid = moved(at(0.12)), moved(at(0.5))
    check(early < 12, f"a tenth of the way in the picture is still itself ({early:.1f})")
    check(mid > 3 * early, f"and half way it has come apart ({mid:.1f})")

    check(at(0.9).getpixel((2, 2)) == (0, 0, 200),
          "by the end the arrival has swept the frame")

def test_shatter_is_the_same_break_every_render(tmp):
    """tile jitter is hashed off the tile index, not drawn from `random`.

    A draft has to be the render it stands in for, and two runs of one spec
    have to agree -- so the scatter is deterministic. It also has to be a
    scatter: if every tile moved by the same vector the effect would be a
    slide with extra steps.
    """
    a = solid(os.path.join(tmp, "a.png"), (200, 0, 0))
    b = solid(os.path.join(tmp, "b.png"), (0, 0, 200))
    ann = [{"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False},
           {"shot": "b", "rows": [0, 20], "cols": [0, 60], "band": False,
            "transition": "shatter",
            "shatter": {"cols": 5, "rows": 5, "spread": 0.8, "spin": 10,
                        "sweep": False}}]
    r = render.make(spec_for(tmp, annotations=ann), {"solo": a},
                    os.path.join(tmp, "f"), {"a": a, "b": b})
    w = h = 300
    one = Image.new("RGB", (w, h), (0, 0, 0))
    two = Image.new("RGB", (w, h), (0, 0, 0))
    r.shattered(one, 0, 1, 0.45, w, h)
    r.shattered(two, 0, 1, 0.45, w, h)
    check(ImageChops.difference(one, two).getbbox() is None,
          "two renders of one moment are identical")

    # Corners travel further than the middle, because a tile is displaced by
    # its own distance from the centre -- which is what makes it a burst
    # rather than a grid coming apart evenly.
    far = Image.new("RGB", (w, h), (0, 0, 0))
    r.shattered(far, 0, 1, 0.6, w, h)
    check(far.getpixel((4, 4)) != (200, 0, 0),
          "the corner tile has left its corner")
    check(far.getpixel((w // 2, h // 2))[0] > 100,
          "the middle tile is still where it was")


def banded(path, ground, band, box, w=600, h=400):
    """a flat screen with one rect in another colour, to track a piece by"""
    im = Image.new("RGB", (w, h), ground)
    ImageDraw.Draw(im).rectangle(box, fill=band)
    im.save(path)
    return path


def test_explode_lifts_a_named_rect_and_leaves_ground(tmp):
    """a piece is drawn at its rect plus its offset; its hole is ground.

    This is the whole of what a beat-level explode means. The hole matters as
    much as the move: a piece that has gone somewhere must not leave a copy of
    itself where it was, or the picture says the control is in two places.
    """
    # rows 1..2, cols 0..9 of a 60x20 capture -> (0, 20)-(90, 40) at 600x400
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (200, 0, 0),
               (0, 20, 89, 39))
    ann = [{"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 1.0,
            "explode": {"dim": 0.0, "at": 0.0, "over": 0.5, "pieces": [
                {"rows": [1, 2], "cols": [0, 9], "offset": [0, 5],
                 "label": "the piece"}]}}]
    r = render.make(spec_for(tmp, annotations=ann), {"solo": a},
                    os.path.join(tmp, "f"), {"a": a})
    red, blue = (200, 0, 0), (0, 0, 200)
    bg = tuple(r.th["bg"])

    start = r.screen(0, 0.0, 1.0)
    check(start.getpixel((10, 30)) == red, "before it starts the piece is where it was")

    end = r.screen(0, 0.999, 1.0)
    check(end.getpixel((10, 30)) == bg, "once open its old place is ground, not a ghost")
    check(end.getpixel((10, 30 + 5 * r.RH)) == red, "and the piece is five rows down")
    check(end.getpixel((10, 300)) == blue, "the rest of the screen is untouched")


def test_an_explode_dive_can_keep_its_zoom(tmp):
    """a fanned list opened with `dive_frame: keep` is not drawn any smaller.

    A dive frames the whole opened group, so a fan that makes it taller pulls
    the camera back and every row in it draws narrower -- full-width rows read
    as rows shrinking as they come apart. `keep` holds the zoom and pans to
    the group's top instead; the rows that do not fit go off the bottom.
    """
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (200, 0, 0),
               (0, 20, 89, 39))
    rows = [{"rows": [i, i + 1], "cols": [0, 30], "label": ""} for i in range(2, 18)]

    def dive_widths(frame):
        pieces = [{"rows": [2, 18], "cols": [0, 30], "label": "", "head": " ",
                   "stagger": [0, 0.8], "pieces": rows, **frame}]
        spec = spec_for(tmp, header_height=0, caption_height=0,
                        explode={"pieces": pieces})
        r = render.make(spec, {"solo": a}, os.path.join(tmp, "f"))
        d = next(s for s in r.timeline if s["kind"] == "dive")
        return d["cam0"][2] - d["cam0"][0], d["cam1"][2] - d["cam1"][0], d, r

    w0, w1, _, _ = dive_widths({})
    check(w1 > w0 * 1.2, f"by default the dive pulls back to fit the fan ({w0:.1f} -> {w1:.1f})")
    w0, w1, d, r = dive_widths({"dive_frame": "keep"})
    check(abs(w1 - w0) < 1e-6, f"kept, the zoom does not change ({w0:.1f} -> {w1:.1f})")
    top = r.group_box((0,), r._levels((0,)))[1]
    check(d["cam1"][1] < top < d["cam1"][3], "and the opened list's top is in view")


def test_an_explode_can_open_close_on_one_piece(tmp):
    """`open_on` starts the clip on a piece, framed by its `view_rows`.

    A tall panel whose content fills only its top is shown close rather than
    whole, and the camera rides with it as the screen comes apart -- so the
    piece's own first beat starts where the camera already is, with no move.
    """
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (200, 0, 0),
               (0, 20, 89, 39))
    pieces = [{"rows": [0, 20], "cols": [0, 15], "label": "", "head": " ",
               "offset": [-6, 0], "view_rows": [0, 8]},
              {"rows": [0, 20], "cols": [15, 60], "label": "", "offset": [8, 0]}]

    def timeline(**ex):
        spec = spec_for(tmp, header_height=0, caption_height=0,
                        explode={"pieces": pieces, **ex})
        return render.make(spec, {"solo": a}, os.path.join(tmp, "f")).timeline

    whole = timeline()
    close = timeline(open_on=[0])
    w = lambda c: c[2] - c[0]
    check(w(close[0]["cam0"]) < w(whole[0]["cam0"]) / 1.5,
          f"it opens closer than the whole screen ({w(close[0]['cam0']):.1f} < {w(whole[0]['cam0']):.1f})")
    check(close[0]["cam0"][1] < 8 * 1.0 and close[0]["cam0"][3] < 20,
          "framed on the view rows, not the piece's whole height")
    kinds = [s["kind"] for s in close]
    check("move" not in kinds[:kinds.index("hold")],
          f"already on the piece, its first beat has no move ({kinds[:3]})")


def test_a_fixed_camera_explode_moves_only_at_the_end(tmp):
    """`camera: fixed` holds the opening framing until the zoom out.

    What the clip opens on keeps its size and place while the rest comes apart
    round it; the only camera move is the outro's, out to the whole screen.
    """
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (200, 0, 0),
               (0, 20, 89, 39))
    kids = [{"rows": [i, i + 1], "cols": [0, 15], "label": "", "offset": [0, i * 0.5]}
            for i in range(2, 8)]
    pieces = [{"rows": [0, 20], "cols": [0, 15], "label": "", "head": " ",
               "view_rows": [0, 10], "pieces": kids},
              {"rows": [0, 20], "cols": [15, 60], "label": "", "offset": [8, 0]}]
    spec = spec_for(tmp, header_height=0, caption_height=0,
                    explode={"pieces": pieces, "open_on": [0], "camera": "fixed"})
    tl = render.make(spec, {"solo": a}, os.path.join(tmp, "f")).timeline
    first = tl[0]["cam0"]
    moving = [s["kind"] for s in tl if s["cam0"] != first or s["cam1"] != first]
    check(moving[:1] == ["outro"], f"only the outro leaves the opening framing ({moving})")
    w = lambda c: c[2] - c[0]
    check(w(tl[-1]["cam1"]) > w(first) * 2, "and it ends on the whole screen")

    # with `zoom_in`, it opens on the whole screen and goes straight in
    spec["render"]["timing"] = {**spec["render"].get("timing", {}), "zoom_in": 0.5}
    tl = render.make(spec, {"solo": a}, os.path.join(tmp, "f")).timeline
    check(w(tl[0]["cam0"]) > w(first) * 2 and tl[0]["cam1"] == first,
          "zoom_in opens on the whole screen and ends on the fixed framing")
    check(all(sg["cam0"] == sg["cam1"] == first for sg in tl[1:-2]),
          "and from there the camera holds until the outro")


def test_an_explode_can_let_siblings_linger(tmp):
    """`aside: 1` keeps a piece's siblings at full strength as it opens.

    By default they fade almost away, which reads as the rest of the screen
    leaving; a clip that keeps one camera wants them to stay and only step
    aside as far as their offsets take them.
    """
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (200, 0, 0),
               (0, 20, 89, 39))
    kids = [{"rows": [i, i + 1], "cols": [0, 15], "label": "", "offset": [0, i * 0.5]}
            for i in range(2, 8)]
    pieces = [{"rows": [0, 20], "cols": [0, 15], "label": "", "head": " ", "pieces": kids},
              {"rows": [0, 20], "cols": [15, 60], "label": "", "offset": [1, 0]}]

    def sibling_at_dive_end(**ex):
        spec = spec_for(tmp, header_height=0, caption_height=0,
                        explode={"pieces": pieces, "open_on": [0], "camera": "fixed", **ex})
        r = render.make(spec, {"solo": a}, os.path.join(tmp, "f"))
        acc = 0.0
        for sg in r.timeline:
            acc += sg["dur"]
            if sg["kind"] == "dive":
                break
        im = r.frame(int(acc * r.fps) - 1)
        # the sibling's blue ground, a little right of the opened piece
        return im.getpixel((int(im.width * 0.97), im.height // 2))

    faded = sibling_at_dive_end()
    kept = sibling_at_dive_end(aside=1.0, dim=0.0)
    check(kept[2] > faded[2] + 60, f"kept, the sibling is still there ({kept} vs {faded})")


def test_an_explode_can_draw_no_outlines(tmp):
    """`outline: false` lifts a piece without the wireframe round it."""
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (0, 0, 200),
               (0, 0, 1, 1))
    pieces = [{"rows": [5, 10], "cols": [10, 30], "label": "", "offset": [0, 4]}]

    def outline_pixels(**ex):
        spec = spec_for(tmp, header_height=0, caption_height=0,
                        explode={"pieces": pieces, "dim": 0.0, **ex})
        r = render.make(spec, {"solo": a}, os.path.join(tmp, "f"))
        acc = 0.0
        for sg in r.timeline:
            acc += sg["dur"]
            if sg["kind"] == "explode":
                break
        return r.frame(int(acc * r.fps) - 1).convert("RGB")

    on, off = outline_pixels(), outline_pixels(outline=False)
    diff = ImageChops.difference(on, off).convert("L").point(lambda v: 255 if v > 30 else 0)
    box = diff.getbbox()
    check(box is not None, "the outline is drawn by default and not with outline off")
    # what differs is a frame round the lifted piece, not the piece itself
    inside = diff.crop((box[0] + 4, box[1] + 4, box[2] - 4, box[3] - 4)).getbbox() if box else None
    check(inside is None, f"and it is only the outline that differs ({box}, {inside})")


def test_explode_dims_what_it_did_not_lift(tmp):
    """the pieces are what the eye lands on, so everything else falls back."""
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (200, 0, 0),
               (0, 20, 89, 39))
    ann = [{"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 1.0,
            "explode": {"dim": 0.8, "at": 0.0, "over": 0.5, "pieces": [
                {"rows": [1, 2], "cols": [0, 9], "offset": [0, 5]}]}}]
    r = render.make(spec_for(tmp, annotations=ann), {"solo": a},
                    os.path.join(tmp, "f"), {"a": a})
    end = r.screen(0, 0.999, 1.0)
    rest = end.getpixel((10, 300))
    check(rest != (0, 0, 200) and rest[2] < 90,
          f"the untouched screen has fallen back ({rest})")
    check(end.getpixel((10, 30 + 5 * r.RH)) == (200, 0, 0),
          "the piece itself has not -- it is what the beat is about")


def test_explode_counts_in_seconds_and_can_start_already_open(tmp):
    """`at` and `over` are seconds into the hold, and `over: 0` is 'open'.

    Shares of the hold would mean retiming a beat retimed the move inside it;
    seconds are what let a following beat hold what this one opened, which is
    what `over: 0` is for.
    """
    a = banded(os.path.join(tmp, "a.png"), (0, 0, 200), (200, 0, 0),
               (0, 20, 89, 39))
    piece = {"rows": [1, 2], "cols": [0, 9], "offset": [0, 5]}
    ann = [{"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 4.0,
            "explode": {"at": 1.0, "over": 1.0, "pieces": [piece]}},
           {"shot": "a", "rows": [0, 20], "cols": [0, 60], "band": False,
            "hold": 1.0,
            "explode": {"at": 0.0, "over": 0, "pieces": [piece]}}]
    r = render.make(spec_for(tmp, annotations=ann), {"solo": a},
                    os.path.join(tmp, "f"), {"a": a})
    check(r.explode_at(0, 0.24) == 0.0, "nothing happens before `at`")
    check(r.explode_at(0, 0.375) > 0.0, "it is moving a quarter of a second in")
    check(r.explode_at(0, 0.5) == 1.0, "and finished after `over` seconds")
    check(r.explode_at(0, 0.9) == 1.0, "... and stays finished for the rest of the hold")
    check(r.explode_at(1, 0.0) == 1.0, "`over: 0` starts open, for a beat that holds one")



def test_kitty_is_set_from_the_spec_alone(tmp):
    """kitty films the spec's geometry and font, with nothing from the
    machine's own kitty.conf, and maps Nerd Font icons only to a font that is
    actually installed"""
    s = cap.Session(geometry="86x28", font="JetBrains Mono 26", term="kitty",
                    workdir=tmp)
    real = cap.has_font
    try:
        cap.has_font = lambda family: True
        argv = s._term_argv(["prog", "arg"])
        cap.has_font = lambda family: False
        bare = s._term_argv(["prog", "arg"])
    finally:
        cap.has_font = real
    check(argv[:3] == ["kitty", "--config", "NONE"], "no kitty.conf is read")
    check(argv[argv.index("--class") + 1] == cap.KITTY_CLASS,
          "its own window class, so the window it finds is its own")
    check(argv[argv.index("--directory") + 1] == tmp, "starts in the workdir")
    opts = [argv[i + 1] for i, a in enumerate(argv) if a == "-o"]
    check("initial_window_width=86c" in opts and "initial_window_height=28c" in opts,
          "the window is the spec's geometry, in cells")
    check("font_family=JetBrains Mono" in opts and "font_size=26" in opts,
          "the spec's font, split into family and size")
    check(any(o.startswith("symbol_map ") and o.endswith(cap.NERD_SYMBOLS) for o in opts),
          "Nerd Font icons go to the symbols font when it is installed")
    check(not any(o.startswith("symbol_map ") for o in
                  [bare[i + 1] for i, a in enumerate(bare) if a == "-o"]),
          "... and are left alone when it is not")
    check(argv[-2:] == ["prog", "arg"], "the program comes last, as given")
    n = cap.Session(geometry="86x28", font="JetBrainsMono Nerd Font Mono 26",
                    term="kitty", workdir=tmp)
    try:
        cap.has_font = lambda family: True
        nerd = n._term_argv(["prog"])
    finally:
        cap.has_font = real
    nopts = [nerd[i + 1] for i, a in enumerate(nerd) if a == "-o"]
    check("font_family=JetBrainsMono Nerd Font Mono" in nopts and
          not any(o.startswith("symbol_map ") for o in nopts),
          "a Nerd Font keeps its own icons")
    check(s._child_env().get("LIBGL_ALWAYS_SOFTWARE") == "1",
          "kitty gets Mesa's software renderer: Xvfb has no GPU")
    x = cap.Session(geometry="86x28", term="xterm", workdir=tmp)
    check("LIBGL_ALWAYS_SOFTWARE" not in x._child_env() or
          os.environ.get("LIBGL_ALWAYS_SOFTWARE") is not None,
          "... and only kitty does")

# --------------------------------------------------------------- 1-bit decks

def _onebit():
    import onebit
    import onebit_transitions
    return onebit, onebit_transitions


def _two_slides(w=120, h=80):
    a = Image.new("RGB", (w, h), (255, 255, 255))
    b = Image.new("RGB", (w, h), (0, 0, 0))
    return a, b


def test_onebit_transitions_end_on_the_new_slide_and_mix_nothing(tmp):
    ob, tr = _onebit()
    a, b = _two_slides()
    for kind in tr.KINDS:
        fr = tr.frames(kind, a, b, 9, dot=2, step=2, direction="down", strips=4,
                       zoomrects=False)
        check(len(fr) == 9, f"{kind}: {len(fr)} frames, wanted 9")
        check(ImageChops.difference(fr[-1], b).getbbox() is None,
              f"{kind}: last frame is not the new slide")
        for i, f in enumerate(fr):
            cols = {c for _, c in f.getcolors(1 << 16)}
            check(cols <= {(0, 0, 0), (255, 255, 255)},
                  f"{kind}: frame {i} has a colour that is neither slide's: {cols}")


def test_onebit_dissolve_never_takes_a_pixel_back(tmp):
    _, tr = _onebit()
    a, b = _two_slides()
    fr = tr.frames("dissolve", a, b, 16, dot=2, step=1)
    prev = 0
    for i, f in enumerate(fr):
        n = sum(1 for p in f.convert("L").getdata() if p == 0)
        check(n >= prev, f"dissolve frame {i} un-revealed pixels ({n} < {prev})")
        prev = n
    mid = fr[7].convert("L")  # 8/16: the 50% checkerboard
    check(abs(sum(1 for p in mid.getdata() if p == 0) / (120 * 80) - 0.5) < 0.01,
          "dissolve halfway is not a 50% stipple")


def test_onebit_masks_move_in_whole_dots(tmp):
    _, tr = _onebit()
    for kind in ("iris_open", "blinds", "barn_open", "wipe", "dissolve"):
        m = tr.mask(kind, 0.37, (120, 80), dot=4, direction="right", strips=3)
        small = m.resize((30, 20), Image.NEAREST).resize((120, 80), Image.NEAREST)
        check(ImageChops.difference(m, small).getbbox() is None,
              f"{kind}: mask edge falls between dots")


def test_onebit_flash_inverts_then_settles(tmp):
    _, tr = _onebit()
    a, b = _two_slides()
    fr = tr.frames("cut", a, b, 1, flash=2)
    check(len(fr) == 3, f"cut + flash 2 gave {len(fr)} frames")
    check(fr[1].getpixel((5, 5)) == (255, 255, 255), "flash frame is not the inverse")


def test_onebit_canvas_snaps_to_dots_and_refuses_diagonals(tmp):
    ob, _ = _onebit()
    if ob.FONT_PATH is None:
        print("  skip: no unifont")
        return
    c = ob.Canvas(200, 120, dot=2, ground=None)
    c.window(10, 10, 190, 110, "t")
    big = c.image()
    check(big.size == (200, 120), f"canvas output {big.size}")
    small = big.resize((100, 60), Image.NEAREST).resize((200, 120), Image.NEAREST)
    check(ImageChops.difference(big, small).getbbox() is None, "canvas has sub-dot detail")
    try:
        c.arrow(0, 0, 50, 50)
        check(False, "a diagonal arrow was drawn")
    except ValueError:
        pass
    c = ob.Canvas(200, 120, dot=2, color=0.0, ground=None)
    check(c.ink(ob.BLUE) == (0, 0, 0), "colour 0 is not black and white")


def test_onebit_caption_refuses_a_line_that_does_not_fit(tmp):
    ob, _ = _onebit()
    if ob.FONT_PATH is None:
        print("  skip: no unifont")
        return
    im = Image.new("RGB", (1080, 1920), (255, 255, 255))
    box = ob.caption(im, ["only by typed messages"], px=5)
    check(box[0] >= 0 and box[2] <= 1080, f"caption box {box} leaves the frame")
    try:
        ob.caption(im, ["a line far too long to fit at this size"], px=5)
        check(False, "an overflowing caption line was drawn")
    except ValueError:
        pass


def test_tui_slides_renders_a_deck(tmp):
    ob, _ = _onebit()
    if ob.FONT_PATH is None or not shutil.which("ffmpeg"):
        print("  skip: no unifont or ffmpeg")
        return
    import json
    for i, shade in enumerate((255, 200), 1):
        Image.new("RGB", (240, 400), (shade,) * 3).save(os.path.join(tmp, f"s{i}.png"))
    spec = {"name": "t", "size": [240, 400], "fps": 10, "dot": 2, "step": 1,
            "caption": {"px": 1, "bottom": 10, "margin": 8, "pad": 6},
            "open": {"transition": "iris_open", "seconds": 0.5},
            "slides": [{"image": "s1.png", "hold": 1, "caption": ["hi"]},
                       {"image": "s2.png", "hold": 1,
                        "in": {"transition": "blinds", "seconds": 0.5, "flash": 1},
                        "blink": {"after": 0.2, "times": 2, "on": 2, "off": 1}}],
            "close": {"transition": "barn_close", "seconds": 0.5, "hold": 0.2}}
    sp = os.path.join(tmp, "deck.json")
    with open(sp, "w") as f:
        json.dump(spec, f)
    out = os.path.join(tmp, "out")
    subprocess.run([sys.executable, os.path.join(ROOT, "bin", "tui-slides"), sp,
                    "--out", out], check=True, capture_output=True)
    mp4 = os.path.join(out, "t.mp4")
    check(os.path.exists(mp4), "no mp4 written")
    n = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", mp4],
                       capture_output=True, text=True).stdout.strip()
    # open 5 + hold 10 + blinds 5 + flash 1 + hold 10 + close 5 + 2: the
    # blink is taken out of its hold, not added to it
    check(n == "38", f"deck has {n} frames, wanted 38")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", mp4, "-vf", "crop=20:20:110:20",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True).stdout
    ys = [sum(raw[k:k + 400]) / 400 for k in range(0, len(raw), 400)]
    # slide 2 is light grey; its blink shows the negative (dark) twice
    neg = [i for i, y in enumerate(ys) if 21 <= i < 31 and y < 128]
    check(len(neg) == 4, f"blink showed {len(neg)} negative frames, wanted 4: {ys[21:31]}")


def test_tui_slides_progress_fills_across_each_hold(tmp):
    ob, _ = _onebit()
    if ob.FONT_PATH is None:
        print("  skip: no unifont")
        return
    ts = _tui_slides()
    im = Image.new("RGB", (240, 400), (255, 255, 255))
    cfg = {"height": 20, "bottom": 4, "margin": 8}
    runs = [(im, 10), (ImageChops.invert(im), 5)]
    out = list(ts._with_progress(runs, cfg, 2))
    check(sum(n for _, n in out) == 15, "progress changed the hold's length")

    def filled(f):  # black pixels along the bar's middle row
        y = 400 - 4 - 10
        return sum(1 for x in range(12, 228) if f.getpixel((x, y)) == (0, 0, 0))
    fills = [filled(f) for f, _ in out[:-1] if f.getpixel((5, 5)) == (255, 255, 255)]
    check(fills == sorted(fills) and fills[0] < fills[-1], f"bar did not fill: {fills}")
    last = out[-1][0]
    check(sum(1 for x in range(12, 228) if last.getpixel((x, 390 - 4)) == (0, 0, 0)) > 200,
          "bar is not full at the end of the hold")


def test_tui_slides_caption_emphasis_pulses_through_the_hold(tmp):
    ob, _ = _onebit()
    if ob.FONT_PATH is None:
        print("  skip: no unifont")
        return
    ts = _tui_slides()
    Image.new("RGB", (240, 400), (255, 255, 255)).save(os.path.join(tmp, "s.png"))
    spec = {"size": [240, 400], "dot": 2,
            "caption": {"px": 2, "bottom": 10, "margin": 8, "pad": 6,
                        "emphasis": {"after": 0.2, "frames": 2, "every": 0.5}},
            "slides": [{"image": "s.png", "hold": 2, "caption": ["hi"]}]}
    with open(os.path.join(tmp, "d.json"), "w") as f:
        json.dump(spec, f)
    slides = ts.build_slides(spec, os.path.join(tmp, "d.json"), tmp)
    frames = []
    for im, n in ts.timeline(spec, slides, Image.new("RGB", (240, 400)), 10, 2, 1):
        frames += [im] * n
    box = ob.caption_box(240, 400, ["hi"], px=2, margin=8, bottom=10, pad=6)
    inner = (box[0] + 8, box[1] + 8, box[2] - 8, box[3] - 8)
    ink = [sum(1 for p in f.crop(inner).convert("L").getdata() if p < 128) for f in frames]
    rest = ink[1]
    heavy = [i for i, n in enumerate(ink) if n > rest * 1.1]
    # hold 20 frames from frame 1 (frame 0 is the cut in): heavy at 2, 7, 12, 17
    want = [i + 1 for a in (2, 7, 12, 17) for i in (a, a + 1)]
    check(heavy == want, f"caption went heavy on frames {heavy}, wanted {want}")
    box_px = frames[1].getpixel((box[0] + 3, box[1] + 3))
    check(all(f.getpixel((box[0] + 3, box[1] + 3)) == box_px for f in frames[1:]),
          "the caption box itself changed during emphasis")


def test_onebit_heavy_type_is_darker_and_no_wider(tmp):
    ob, _ = _onebit()
    if ob.FONT_PATH is None:
        print("  skip: no unifont")
        return
    ims = {}
    for w in (2, 3):
        im = Image.new("L", (600, 200), 255)
        ims[w] = (im, ob.draw_text(im, 300, 100, "web client", px=4, ink=0, weight=w))
    ink = {w: sum(1 for p in im.getdata() if p == 0) for w, (im, _) in ims.items()}
    check(ink[3] > ink[2] * 1.3, f"heavy is not visibly heavier: {ink}")
    check(ims[3][1] == ims[2][1], "heavy type is wider than bold")
    im = Image.new("L", (600, 200), 255)
    ob.draw_text(im, 300, 100, "web client", px=4, ink=0, weight=2.5)
    half = sum(1 for p in im.getdata() if p == 0)
    check(ink[2] < half < ink[3], f"2.5 is not between bold and heavy: {ink}, {half}")


def _tui_slides():
    import importlib.util
    from importlib.machinery import SourceFileLoader
    ld = SourceFileLoader("tui_slides", os.path.join(ROOT, "bin", "tui-slides"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("tui_slides", ld))
    ld.exec_module(mod)
    return mod


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        print(f"{t.__name__}:")
        tmp = tempfile.mkdtemp(prefix="tui-clips-test-")
        try:
            t(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print()
    if FAILED:
        print(f"{len(FAILED)} failed")
        for f in FAILED:
            print(f"  - {f}")
        raise SystemExit(1)
    print("all passed")


if __name__ == "__main__":
    main()
