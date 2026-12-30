from __future__ import annotations

from typing import Dict

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap

from src.data_client import icon_cache_path
from src.ui.theme import chamfered_octagon_path

COST_COLORS = {
    1: "#52525B",
    2: "#52525B",
    3: "#63636B",
    4: "#71717A",
    5: "#A1A1AA",
    6: "#D4D4D8",
}

TIER_COLORS = {
    "S": "#EF4444",
    "A": "#FACC15",
    "B": "#60A5FA",
    "C": "#4ADE80",
    "D": "#FAFAFA",
}


class IconCache:
    """线程安全的轻量 QPixmap 缓存（八边形切角裁剪，零圆角）。"""

    def __init__(self) -> None:
        self._raw: Dict[str, QPixmap] = {}
        self._oct: Dict[tuple, QPixmap] = {}

    def clear_missing(self) -> None:
        pass

    def get_raw(self, url: str) -> QPixmap:
        if not url:
            return QPixmap()
        pm = self._raw.get(url)
        if pm is not None and not pm.isNull():
            return pm
        path = icon_cache_path(url)
        if path.exists():
            loaded = QPixmap(str(path))
            if not loaded.isNull():
                self._raw[url] = loaded
                return loaded
        return QPixmap()

    def get_octagon(self, url: str, size: int, cut: float, border_color: str = "", border_width: float = 0.0) -> QPixmap:
        key = (url, size, round(cut, 1), border_color, border_width)
        cached = self._oct.get(key)
        if cached is not None:
            return cached

        raw = self.get_raw(url)
        if raw.isNull():
            return QPixmap()

        out = QPixmap(size, size)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        pad = border_width / 2.0
        path = chamfered_octagon_path(QRectF(pad, pad, size - border_width, size - border_width), cut)
        painter.setClipPath(path)
        scaled = raw.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        painter.drawPixmap(0, 0, scaled)
        painter.setClipping(False)

        if border_color and border_width > 0:
            pen = painter.pen()
            pen.setColor(QColor(border_color))
            pen.setWidthF(border_width)
            painter.setPen(pen)
            painter.drawPath(path)
        painter.end()

        self._oct[key] = out
        return out

    # 兼容旧方法名，统一返回八边形切角图标
    def get_rounded(self, url: str, size: int, radius: int, border_color: str = "", border_width: float = 0.0) -> QPixmap:
        return self.get_octagon(url, size, max(2.0, float(radius)), border_color, border_width)
