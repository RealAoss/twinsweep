"""Draw the app icon and write twinsweep.ico, twinsweep.icns and twinsweep.png.

Needs Pillow (only to regenerate the icons; the app does not use it):
    pip install pillow && python packaging/make_icon.py
"""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
VIOLET, WHITE, PALE = (91, 69, 201, 255), (255, 255, 255, 255), (196, 186, 245, 255)


def page(d: ImageDraw.ImageDraw, x: float, y: float, s: float, fill) -> None:
    """A sheet of paper with a folded corner, 360 x 460 units, top-left at (x, y)."""
    w, h, fold = 360 * s, 460 * s, 110 * s
    x, y = x * s, y * s
    d.polygon([(x, y), (x + w - fold, y), (x + w, y + fold), (x + w, y + h), (x, y + h)], fill=fill)
    d.polygon([(x + w - fold, y), (x + w - fold, y + fold), (x + w, y + fold)], fill=VIOLET)
    d.polygon([(x + w - fold + 14 * s, y + 14 * s), (x + w - fold + 14 * s, y + fold - 14 * s),
               (x + w - 14 * s, y + fold - 14 * s)], fill=fill)


def draw(size: int = 1024) -> Image.Image:
    s = size / 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([64 * s, 64 * s, 960 * s, 960 * s], radius=220 * s, fill=VIOLET)
    page(d, 200, 210, s, PALE)      # the twin, behind
    page(d, 420, 350, s, WHITE)     # the one you keep
    # an equals sign on the front sheet: same content
    for top in (560, 660):
        d.rounded_rectangle([500 * s, top * s, 700 * s, (top + 44) * s], radius=22 * s, fill=VIOLET)
    return img


if __name__ == "__main__":
    big = draw(1024)
    big.save(os.path.join(HERE, "twinsweep.png"))
    big.save(os.path.join(HERE, "twinsweep.ico"),
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(os.path.join(HERE, "twinsweep.icns"))
    print("icons written")
