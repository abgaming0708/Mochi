"""Draws Mochi's icon (a tiny pastel vinyl) with Pillow -> assets/mochi.png + mochi.ico.
Run once:  python scripts/make_icon.py"""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((16, 16, S - 16, S - 16), radius=120, fill=(255, 196, 221, 255))   # pink tile
d.ellipse((76, 76, S - 76, S - 76), fill=(38, 32, 48, 255))                          # record
for r in (150, 130, 110):                                                             # grooves
    d.ellipse((S/2 - r, S/2 - r, S/2 + r, S/2 + r), outline=(62, 54, 76, 255), width=4)
d.ellipse((S/2 - 74, S/2 - 74, S/2 + 74, S/2 + 74), fill=(196, 181, 253, 255))        # label
d.ellipse((S/2 - 14, S/2 - 14, S/2 + 14, S/2 + 14), fill=(38, 32, 48, 255))           # hole
d.ellipse((S/2 - 44, S/2 - 30, S/2 - 30, S/2 - 16), fill=(38, 32, 48, 255))           # cute eyes
d.ellipse((S/2 + 30, S/2 - 30, S/2 + 44, S/2 - 16), fill=(38, 32, 48, 255))
(ROOT / "assets").mkdir(exist_ok=True)
img.save(ROOT / "assets" / "mochi.png")
img.save(ROOT / "assets" / "mochi.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon written")
