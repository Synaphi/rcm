"""Draws assets/icon.ico and icon.png."""

import math
import os
from PIL import Image, ImageDraw, ImageFont
from release_info import DISPLAY_VERSION, ICON_SHORT_BADGE

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
os.makedirs(ASSETS, exist_ok=True)
BG_TOP = (24, 28, 42)
BG_BOTTOM = (16, 18, 28)
ACCENT = (56, 189, 248)
ACCENT_DIM = (37, 99, 235)
NODE = (226, 232, 240)
LINK = (71, 110, 160)
BADGE = (250, 204, 21)
BADGE_DARK = (30, 41, 59)


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def vertical_gradient(size, top, bottom):
    base = Image.new("RGB", (size, size), top)
    top_img = Image.new("RGB", (size, size), bottom)
    mask = Image.new("L", (size, size))
    md = mask.load()
    for y in range(size):
        v = int(255 * (y / max(1, size - 1)))
        for x in range(size):
            md[x, y] = v
    base.paste(top_img, (0, 0), mask)
    return base


def load_font(px, bold=False):
    names = [
        "C:\\Windows\\Fonts\\tahomabd.ttf" if bold else "C:\\Windows\\Fonts\\tahoma.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf" if bold else "C:\\Windows\\Fonts\\arial.ttf",
        "C:\\Windows\\Fonts\\segoeuib.ttf" if bold else "C:\\Windows\\Fonts\\segoeui.ttf",
    ]
    for path in names:
        try:
            return ImageFont.truetype(path, px)
        except Exception:
            pass
    return ImageFont.load_default()


def draw_icon(size):
    scale = 4
    s = size * scale
    img = vertical_gradient(s, BG_TOP, BG_BOTTOM).convert("RGBA")
    draw = ImageDraw.Draw(img)
    if size < 32:
        cx, cy = (s / 2, s / 2)
        hub_r = s * 0.18
        draw.ellipse(
            [cx - hub_r, cy - s * 0.36 - hub_r, cx + hub_r, cy - s * 0.36 + hub_r], fill=ACCENT + (255,)
        )
        label = ICON_SHORT_BADGE
        font = load_font(int(s * 0.42), bold=True)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        x = int((s - tw) / 2)
        y = int(s * 0.5 - th / 2 - bbox[1])
        draw.text((x + max(1, s // 64), y + max(1, s // 64)), label, font=font, fill=BADGE_DARK + (255,))
        draw.text((x, y), label, font=font, fill=BADGE + (255,))
        mask = rounded_mask(s, int(s * 0.22))
        out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        return out.resize((size, size), Image.LANCZOS)
    cx, cy = (s / 2, s / 2)
    r_orbit = s * 0.3
    sat_r = s * 0.072
    hub_r = s * 0.115
    sats = []
    for i in range(3):
        ang = math.radians(-90 + i * 120)
        sats.append((cx + r_orbit * math.cos(ang), cy + r_orbit * math.sin(ang)))
    for x, y in sats:
        draw.line([(cx, cy), (x, y)], fill=LINK + (255,), width=max(2, int(s * 0.018)))
    for x, y in sats:
        draw.ellipse([x - sat_r, y - sat_r, x + sat_r, y + sat_r], fill=NODE + (255,))
    glow_r = hub_r * 1.7
    draw.ellipse([cx - glow_r, cy - glow_r, cx + glow_r, cy + glow_r], fill=ACCENT_DIM + (70,))
    draw.ellipse([cx - hub_r, cy - hub_r, cx + hub_r, cy + hub_r], fill=ACCENT + (255,))
    draw.ellipse(
        [cx - hub_r * 0.45, cy - hub_r * 0.45, cx + hub_r * 0.45, cy + hub_r * 0.45],
        fill=(255, 255, 255, 255),
    )
    if size >= 16:
        label = DISPLAY_VERSION if size >= 32 else ICON_SHORT_BADGE
        font_px = max(10 * scale, int(s * 0.115)) if size >= 32 else int(s * 0.22)
        font = load_font(font_px, bold=True)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pad_x = int(s * (0.045 if size >= 32 else 0.035))
        pad_y = int(s * (0.02 if size >= 32 else 0.01))
        y2 = int(s * 0.925)
        y1 = y2 - th - pad_y * 2
        x1 = int((s - tw) / 2) - pad_x
        x2 = int((s + tw) / 2) + pad_x
        draw.rounded_rectangle(
            [x1, y1, x2, y2],
            radius=max(2, int(s * 0.045)),
            fill=BADGE_DARK + (235,),
            outline=BADGE + (255,),
            width=max(1, int(s * 0.01)),
        )
        draw.text((int((s - tw) / 2), y1 + pad_y - bbox[1]), label, font=font, fill=BADGE + (255,))
    mask = rounded_mask(s, int(s * 0.22))
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out.resize((size, size), Image.LANCZOS)


def main():
    sizes = [256, 128, 64, 48, 32, 16]
    imgs = [draw_icon(n) for n in sizes]
    png = draw_icon(256)
    png.save(os.path.join(ASSETS, "icon.png"))
    imgs[0].save(
        os.path.join(ASSETS, "icon.ico"), format="ICO", append_images=imgs[1:], sizes=[(n, n) for n in sizes]
    )
    print("Wrote", os.path.join(ASSETS, "icon.ico"))
    print("Wrote", os.path.join(ASSETS, "icon.png"))


if __name__ == "__main__":
    main()
