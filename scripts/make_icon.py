#!/usr/bin/env python3
"""Regenerate the StereoFit app icon (requires Pillow).

Usage: python scripts/make_icon.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "stereofit" / "assets"
SIZE = 256
SCALE = 4


def lerp(a: int, b: int, t: float) -> int:
    return int(round(a + (b - a) * t))


def gradient(size: int, start=(45, 212, 191), end=(59, 130, 246)) -> Image.Image:
    image = Image.new("RGBA", (size, size))
    pixels = image.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            pixels[x, y] = (
                lerp(start[0], end[0], t),
                lerp(start[1], end[1], t),
                lerp(start[2], end[2], t),
                255,
            )
    return image


def build_icon() -> Image.Image:
    s = SIZE * SCALE
    base = gradient(s)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.235), fill=255)
    icon = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    icon.paste(base, (0, 0), mask)

    draw = ImageDraw.Draw(icon)
    # Soft highlight along the top-left edge for depth.
    draw.rounded_rectangle(
        (int(s * 0.045), int(s * 0.045), int(s * 0.955), int(s * 0.955)),
        radius=int(s * 0.205),
        outline=(255, 255, 255, 38),
        width=max(1, int(s * 0.012)),
    )

    # Dark play triangle.
    navy = (11, 18, 32, 255)
    triangle = [
        (s * 0.365, s * 0.275),
        (s * 0.365, s * 0.725),
        (s * 0.725, s * 0.5),
    ]
    draw.polygon(triangle, fill=navy)

    return icon.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    icon = build_icon()
    png_path = ASSETS / "icon.png"
    icon.save(png_path)
    icon.save(ASSETS / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"Wrote {png_path} and {ASSETS / 'icon.ico'}")


if __name__ == "__main__":
    main()
