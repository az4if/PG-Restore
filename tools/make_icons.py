#!/usr/bin/env python3
"""
Regenerates every icon / image the app and the installer use, from the elephant
artwork in assets/black-orginal.png (only its alpha channel is used).

    pip install pillow
    python tools/make_icons.py

Writes into ../assets:
    app.ico             exe / installer icon: dark tile + white elephant, 16 to 256 px
    icon_dark.png       512 px dark tile + white elephant   (window icon while the UI is light)
    icon_light.png      512 px white tile + dark elephant   (window icon while the UI is dark)
    logo_dark.png       elephant only, near-black   (header logo on a light UI)
    logo_light.png      elephant only, white        (header logo on a dark UI)
    installer/*.bmp     setup.exe wizard artwork
"""

import os
import struct
import sys
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.normpath(os.path.join(HERE, "..", "assets"))
SRC = os.path.join(ASSETS, "black-orginal.png")

INK = (15, 23, 42)  # near-black navy used for the dark elephant
WHITE = (255, 255, 255)
ICO_SIZES = [16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256]


# ------------------------------------------------------------------ artwork
def elephant_mask() -> Image.Image:
    """The elephant silhouette as an 'L' mask, cropped tight."""
    a = Image.open(SRC).convert("RGBA").getchannel("A")
    return a.crop(a.getbbox())


def tinted(mask: Image.Image, color, width: int) -> Image.Image:
    """Elephant in a flat colour, scaled to `width` px wide, with a transparent background."""
    h = round(width * mask.height / mask.width)
    m = mask.resize((width, h), Image.LANCZOS)
    img = Image.new("RGBA", (width, h), color + (255,))
    img.putalpha(m)
    return img


def vgradient(size, top, bottom) -> Image.Image:
    g = Image.linear_gradient("L").resize((1, size))  # black -> white, top to bottom
    g = g.resize((size, size))
    return Image.composite(Image.new("RGB", (size, size), bottom), Image.new("RGB", (size, size), top), g)


def tile(size: int, dark: bool, fill: float, radius: float = 0.225) -> Image.Image:
    """Rounded-square app tile with the elephant centred on it (rendered 4x, then downsampled)."""
    s = size * 4
    if dark:
        bg = vgradient(s, (34, 44, 66), (10, 14, 22))
        eleph = WHITE
    else:
        bg = vgradient(s, (255, 255, 255), (234, 238, 245))
        eleph = INK
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=round(s * radius), fill=255)
    out.paste(bg, (0, 0), mask)
    # hairline edge so the tile reads on any background
    edge = Image.new("L", (s, s), 0)
    ImageDraw.Draw(edge).rounded_rectangle(
        (0, 0, s - 1, s - 1), radius=round(s * radius), outline=255, width=max(2, s // 128)
    )
    edge_rgb = (255, 255, 255, 38) if dark else (15, 23, 42, 46)
    out.alpha_composite(Image.composite(Image.new("RGBA", (s, s), edge_rgb), Image.new("RGBA", (s, s), (0, 0, 0, 0)), edge))
    el = tinted(ELEPHANT, eleph, round(s * fill))
    out.alpha_composite(el, ((s - el.width) // 2, (s - el.height) // 2 + round(s * 0.005)))
    return out.resize((size, size), Image.LANCZOS)


def fill_for(size: int) -> float:
    """Bigger elephant on tiny icons so it stays recognisable."""
    if size <= 24:
        return 0.80
    if size <= 32:
        return 0.76
    if size <= 48:
        return 0.70
    return 0.64


def write_ico(path: str, images):
    blobs = []
    for im in images:
        buf = BytesIO()
        im.save(buf, "PNG", optimize=True)
        blobs.append((im.width, im.height, buf.getvalue()))
    head = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries, data = b"", b""
    for w, h, blob in blobs:
        entries += struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32, len(blob), offset + len(data))
        data += blob
    with open(path, "wb") as f:
        f.write(head + entries + data)


# ---------------------------------------------------------- installer artwork
def find_font(bold: bool):
    names = (
        ["segoeuib.ttf", "Inter-Bold.otf", "DejaVuSans-Bold.ttf", "arialbd.ttf"]
        if bold
        else ["segoeui.ttf", "Inter-Regular.otf", "DejaVuSans.ttf", "arial.ttf"]
    )
    dirs = [
        r"C:\Windows\Fonts",
        "/usr/share/fonts/opentype/inter",
        "/usr/share/fonts/truetype/dejavu",
        "/Library/Fonts",
    ]
    for n in names:
        for d in dirs:
            p = os.path.join(d, n)
            if os.path.exists(p):
                return p
    return None


def font(size: int, bold=False):
    p = find_font(bold)
    return ImageFont.truetype(p, size) if p else ImageFont.load_default()


def wizard_large(w: int, h: int) -> Image.Image:
    """Left-hand banner of the installer (welcome + finish pages)."""
    img = vgradient(max(w, h), (30, 41, 64), (9, 13, 21)).crop((0, 0, w, h)).convert("RGBA")
    # soft blue glow behind the logo
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((-w * 0.2, h * 0.12, w * 1.2, h * 0.12 + w * 1.4), fill=(59, 130, 246, 70))
    from PIL import ImageFilter

    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(w * 0.18)))
    el = tinted(ELEPHANT, WHITE, round(w * 0.62))
    img.alpha_composite(el, ((w - el.width) // 2, round(h * 0.22)))
    d = ImageDraw.Draw(img)
    for text, fnt, y, col in (
        ("PG Restore", font(round(w * 0.15), True), h * 0.22 + el.height + h * 0.06, (255, 255, 255)),
        ("Restore & back up\nPostgreSQL databases", font(round(w * 0.075)), h * 0.22 + el.height + h * 0.06 + w * 0.2, (160, 170, 190)),
    ):
        for i, line in enumerate(text.split("\n")):
            tw = d.textlength(line, font=fnt)
            d.text(((w - tw) / 2, y + i * fnt.size * 1.3), line, font=fnt, fill=col)
    return img.convert("RGB")


def wizard_small(size: int) -> Image.Image:
    img = Image.new("RGB", (size, size), (255, 255, 255))
    t = tile(size, True, 0.66, 0.2)
    img.paste(t, (0, 0), t)
    return img


# --------------------------------------------------------------------- main
ELEPHANT = elephant_mask()


def main():
    # exe / installer icon: every size drawn separately, not scaled from one bitmap
    write_ico(os.path.join(ASSETS, "app.ico"), [tile(s, True, fill_for(s)) for s in ICO_SIZES])

    tile(512, True, 0.64).save(os.path.join(ASSETS, "icon_dark.png"), optimize=True)
    tile(512, False, 0.64).save(os.path.join(ASSETS, "icon_light.png"), optimize=True)

    # header logos (kept sharp: ~1000 px wide, the UI scales them down)
    tinted(ELEPHANT, INK, 1000).save(os.path.join(ASSETS, "logo_dark.png"), optimize=True)
    tinted(ELEPHANT, WHITE, 1000).save(os.path.join(ASSETS, "logo_light.png"), optimize=True)

    inst = os.path.join(ASSETS, "installer")
    os.makedirs(inst, exist_ok=True)
    for w, h in ((164, 314), (246, 471), (328, 628)):
        wizard_large(w, h).save(os.path.join(inst, f"wizard_{w}.bmp"), "BMP")
    for s in (55, 83, 110):
        wizard_small(s).save(os.path.join(inst, f"wizard_small_{s}.bmp"), "BMP")
    print("Icons written to", ASSETS)


if __name__ == "__main__":
    sys.exit(main())
