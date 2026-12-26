"""
colors.py - album-art helpers (Pillow).

  dominant_color(bytes)  -> (r, g, b) of the most "characterful" colour in the art
  pastelize(rgb)         -> a soft version that works as Mochi's accent colour
  art_to_data_url(bytes) -> small JPEG data: URL the web UI can show directly
"""

from __future__ import annotations

import base64
import colorsys
import io

from PIL import Image

DEFAULT_ACCENT = (244, 166, 205)  # Mochi pink, used when there's no art


def _open(image_bytes: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(image_bytes))
    img.load()
    return img.convert("RGB")


def dominant_color(image_bytes: bytes) -> tuple[int, int, int]:
    """
    Shrink the image, reduce it to 8 colours, then pick the colour with the best
    mix of "how much of the image" and "how colourful". Pure grey/black/white
    covers lose to a vivid colour that's only on 15% of the cover.
    """
    try:
        img = _open(image_bytes)
    except Exception:
        return DEFAULT_ACCENT
    img.thumbnail((64, 64))
    pal = img.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    palette = pal.getpalette() or []
    counts = sorted(pal.getcolors() or [], reverse=True)  # [(count, index), ...]

    best, best_score = None, -1.0
    total = sum(c for c, _ in counts) or 1
    for count, idx in counts:
        r, g, b = palette[idx * 3: idx * 3 + 3]
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if l < 0.08 or l > 0.95:          # near-black / near-white: boring accent
            continue
        score = (count / total) * 0.6 + s * 0.4
        if score > best_score:
            best, best_score = (r, g, b), score
    return best or DEFAULT_ACCENT


def pastelize(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Clamp lightness/saturation into a soft pastel range so text stays readable."""
    r, g, b = (c / 255 for c in rgb)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = min(max(l, 0.62), 0.80)
    s = min(max(s, 0.45), 0.85)
    r, g, b = colorsys.hls_to_rgb(h, l, s)
    return round(r * 255), round(g * 255), round(b * 255)


def art_to_data_url(image_bytes: bytes, size: int = 320) -> str | None:
    """Re-encode to a small JPEG so the data: URL stays ~20-40 KB."""
    try:
        img = _open(image_bytes)
    except Exception:
        return None
    img.thumbnail((size, size))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
