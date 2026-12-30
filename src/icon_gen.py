from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from src.config import BASE_DIR, RESOURCE_DIR

ASSETS_DIR = BASE_DIR / "assets"
APP_ICON_PATH = ASSETS_DIR / "app.ico"
BUNDLED_ICON_PATH = RESOURCE_DIR / "assets" / "app.ico"


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\msyh.ttc",
    ):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def ensure_app_icon(force: bool = False) -> Path:
    """优先返回打包内置/项目现有的 assets/app.ico；仅在缺失或 force=True 时生成兜底图标。"""
    if not force:
        if BUNDLED_ICON_PATH.exists():
            return BUNDLED_ICON_PATH
        if APP_ICON_PATH.exists():
            return APP_ICON_PATH

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    base_size = 256
    img = Image.new("RGBA", (base_size, base_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 圆角纯黑底 + 极简纯白细框
    draw.rounded_rectangle(
        [14, 14, base_size - 14, base_size - 14],
        radius=52,
        fill=(18, 18, 18, 255),
        outline=(235, 235, 235, 255),
        width=10,
    )
    font = _load_font(148)
    text = "铲"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (base_size - tw) / 2 - bbox[0]
    ty = (base_size - th) / 2 - bbox[1] - 4
    draw.text((tx, ty), text, font=font, fill=(245, 245, 245, 255))

    sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save(str(APP_ICON_PATH), format="ICO", sizes=sizes)
    return APP_ICON_PATH


if __name__ == "__main__":
    p = ensure_app_icon(force=True)
    print(f"ICON_GENERATED={p} SIZE={p.stat().st_size}")
