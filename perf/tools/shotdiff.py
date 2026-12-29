"""Pixel by pixel comparison of two folders of pictures. usage: shotdiff.py <name> <name>"""
import sys

from PIL import Image, ImageChops

import common as C

a, b = (C.OUT / f"shots-{n}" for n in sys.argv[1:3])
for f in sorted(f for f in a.glob("*.png") if (b / f.name).exists()):
    x, y = Image.open(f).convert("RGB"), Image.open(b / f.name).convert("RGB")
    if x.size != y.size:
        print(f"{f.name:44} size {x.size} -> {y.size}")
        continue
    d = ImageChops.difference(x, y).convert("L").point(lambda v: 255 if v > 12 else 0)
    n = d.histogram()[255]
    print(f"{f.name:44} {n} pixels differ ({100 * n / (x.width * x.height):.3f} %) {d.getbbox() or ''}")
