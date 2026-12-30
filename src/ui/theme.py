from __future__ import annotations

from typing import List, Optional, Tuple

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QPushButton, QWidget

# --- 黑曜石极简配色（微微透，高对比度，零花哨渐变） ---
BG_OBSIDIAN = QColor(12, 12, 14, 232)
BG_SUBTLE = QColor(12, 12, 14, 224)
BG_WELL = QColor(255, 255, 255, 12)
BORDER_OUTER = QColor(255, 255, 255, 42)
BORDER_STRONG = QColor(255, 255, 255, 140)
HIGHLIGHT_TOP = QColor(255, 255, 255, 26)
DIVIDER = QColor(255, 255, 255, 22)

TEXT_PRIMARY = QColor("#FAFAFA")   # 纯白主文字
TEXT_SECONDARY = QColor("#FAFAFA") # 按用户要求：除评级字母与排名外统一白色
TEXT_MUTED = QColor("#E4E4E7")     # 轻微区分的柔白（仍为白系）
TEXT_SHADOW = QColor(0, 0, 0, 220)

ACCENT_WHITE = QColor("#FFFFFF")

# --- 统一五级排名分级（S / A / B / C / D：红、黄、蓝、绿、白） ---
TIER_HEX_MAP = {
    "S": "#EF4444",  # 红
    "A": "#FACC15",  # 黄
    "B": "#60A5FA",  # 蓝
    "C": "#4ADE80",  # 绿
    "D": "#FAFAFA",  # 白
}

TIER_BADGE_FG_MAP = {
    "S": "#FFFFFF",
    "A": "#141416",
    "B": "#141416",
    "C": "#141416",
    "D": "#141416",
}


def placement_to_tier(avg_placement: float) -> str:
    p = float(avg_placement)
    if p <= 3.80:
        return "S"
    if p <= 4.15:
        return "A"
    if p <= 4.45:
        return "B"
    if p <= 4.75:
        return "C"
    return "D"


def tier_hex(tier: str) -> str:
    return TIER_HEX_MAP.get(tier, "#FAFAFA")


def tier_color(tier: str) -> QColor:
    return QColor(tier_hex(tier))


def tier_badge_fg_hex(tier: str) -> str:
    return TIER_BADGE_FG_MAP.get(tier, "#141416")


def placement_color(avg_placement: float) -> QColor:
    return tier_color(placement_to_tier(avg_placement))


_UI_FONT_FAMILY: Optional[str] = None
_NUM_FONT_FAMILY: Optional[str] = None


def ui_font_family() -> str:
    global _UI_FONT_FAMILY
    if _UI_FONT_FAMILY is not None:
        return _UI_FONT_FAMILY
    families = set(QFontDatabase.families())
    for cand in ("Noto Sans SC", "MiSans", "PingFang SC", "HarmonyOS Sans SC", "Microsoft YaHei UI", "Microsoft YaHei"):
        if cand in families:
            _UI_FONT_FAMILY = cand
            return cand
    _UI_FONT_FAMILY = "Microsoft YaHei UI"
    return _UI_FONT_FAMILY


def num_font_family() -> str:
    global _NUM_FONT_FAMILY
    if _NUM_FONT_FAMILY is not None:
        return _NUM_FONT_FAMILY
    families = set(QFontDatabase.families())
    for cand in ("Bahnschrift", "Segoe UI", ui_font_family()):
        if cand in families:
            _NUM_FONT_FAMILY = cand
            return cand
    _NUM_FONT_FAMILY = ui_font_family()
    return _NUM_FONT_FAMILY


def make_font(
    pixel_size: int,
    weight: QFont.Weight = QFont.Weight.Normal,
    numeric: bool = False,
) -> QFont:
    f = QFont(num_font_family() if numeric else ui_font_family())
    f.setPixelSize(max(8, int(pixel_size)))
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def chamfered_octagon_path(rect: QRectF, cut: float) -> QPainterPath:
    """生成 45° 直线切角八边形路径（将圆角的四分之一圆全部替换为直线连接）。"""
    x1, y1, x2, y2 = rect.left(), rect.top(), rect.right(), rect.bottom()
    max_c = min(rect.width(), rect.height()) * 0.45
    c = max(0.0, min(cut, max_c))
    poly = QPolygonF([
        QPointF(x1 + c, y1),
        QPointF(x2 - c, y1),
        QPointF(x2, y1 + c),
        QPointF(x2, y2 - c),
        QPointF(x2 - c, y2),
        QPointF(x1 + c, y2),
        QPointF(x1, y2 - c),
        QPointF(x1, y1 + c),
    ])
    path = QPainterPath()
    path.addPolygon(poly)
    path.closeSubpath()
    return path


def draw_octagon_card(
    painter: QPainter,
    rect: QRectF,
    cut: float,
    fill: QColor = BG_OBSIDIAN,
    border: Optional[QColor] = BORDER_OUTER,
    border_width: float = 1.0,
    top_highlight: bool = True,
) -> None:
    """绘制带极细外框与顶边 1px 微弱高光的切角八边形容器。"""
    path = chamfered_octagon_path(rect, cut)
    painter.fillPath(path, fill)
    if border is not None and border_width > 0:
        painter.setPen(QPen(border, border_width))
        painter.drawPath(path)
    if top_highlight and rect.width() > cut * 2.5:
        painter.setPen(QPen(HIGHLIGHT_TOP, 1.0))
        y = rect.top() + 1.0
        painter.drawLine(QLineF(rect.left() + cut + 1.0, y, rect.right() - cut - 1.0, y))


# 兼容旧函数名调用，统一输出八边形
def draw_obsidian_card(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    fill: QColor = BG_OBSIDIAN,
    border: Optional[QColor] = BORDER_OUTER,
    border_width: float = 1.0,
    top_highlight: bool = True,
) -> None:
    draw_octagon_card(painter, rect, radius, fill, border, border_width, top_highlight)


def draw_crisp_text(
    painter: QPainter,
    rect: QRectF,
    flags,
    text: str,
    color: QColor,
    shadow: bool = True,
) -> None:
    if shadow:
        painter.setPen(TEXT_SHADOW)
        painter.drawText(rect.translated(0.0, 1.0), flags, text)
    painter.setPen(color)
    painter.drawText(rect, flags, text)


def draw_rich_line(
    painter: QPainter,
    rect: QRectF,
    segments: List[Tuple[str, QColor]],
    font: QFont,
    shadow: bool = True,
    center: bool = False,
) -> None:
    """在同一行按段绘制不同颜色（仅评级字母与排名着五色，其余文字纯白），超出自动省略。"""
    painter.setFont(font)
    fm = QFontMetrics(font)
    if center:
        total_w = sum(fm.horizontalAdvance(t) for t, _ in segments if t)
        x = rect.left() + max(0.0, (rect.width() - total_w) / 2.0)
    else:
        x = rect.left()
    max_x = rect.right()
    for text, color in segments:
        if x >= max_x:
            break
        if not text:
            continue
        rem = int(max_x - x)
        w = fm.horizontalAdvance(text)
        draw_txt = text if w <= rem else fm.elidedText(text, Qt.TextElideMode.ElideRight, rem)
        seg_rect = QRectF(x, rect.top(), max_x - x, rect.height())
        if shadow:
            painter.setPen(TEXT_SHADOW)
            painter.drawText(
                seg_rect.translated(0.0, 1.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                draw_txt,
            )
        painter.setPen(color)
        painter.drawText(
            seg_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            draw_txt,
        )
        x += w


def draw_vector_icon(
    painter: QPainter,
    kind: str,
    rect: QRectF,
    color: QColor,
    stroke: float = 1.5,
) -> None:
    """绘制极简几何矢量符号（零汉字按钮）。"""
    cx, cy = rect.center().x(), rect.center().y()
    s = min(rect.width(), rect.height()) * 0.56
    r = s / 2.0
    pen = QPen(color, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.MiterJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "camera":
        # 录像按钮符号：白色外圆环 + 实心红色内圆
        outer_r = r * 0.85
        inner_r = r * 0.44
        painter.setPen(QPen(color, stroke, Qt.PenStyle.SolidLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), outer_r, outer_r)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#EF4444"))
        painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

    elif kind == "chevron_down":
        poly = QPolygonF([
            QPointF(cx - r * 0.75, cy - r * 0.32),
            QPointF(cx, cy + r * 0.42),
            QPointF(cx + r * 0.75, cy - r * 0.32),
        ])
        painter.drawPolyline(poly)

    elif kind == "chevron_up":
        poly = QPolygonF([
            QPointF(cx - r * 0.75, cy + r * 0.32),
            QPointF(cx, cy - r * 0.42),
            QPointF(cx + r * 0.75, cy + r * 0.32),
        ])
        painter.drawPolyline(poly)

    elif kind == "close":
        d = r * 0.62
        painter.drawLine(QLineF(cx - d, cy - d, cx + d, cy + d))
        painter.drawLine(QLineF(cx + d, cy - d, cx - d, cy + d))

    elif kind == "unpin":
        # 斜杠清除圆环符号（取消选定）
        rad = r * 0.72
        painter.drawPath(chamfered_octagon_path(QRectF(cx - rad, cy - rad, rad * 2, rad * 2), rad * 0.45))
        painter.drawLine(QLineF(cx - rad * 0.68, cy + rad * 0.68, cx + rad * 0.68, cy - rad * 0.68))

    elif kind == "sliders":
        # 三道滑块调节符号（门槛设置）
        xs = (cx - r * 0.78, cx + r * 0.78)
        ys = (cy - r * 0.56, cy, cy + r * 0.56)
        knobs = (cx + r * 0.24, cx - r * 0.30, cx + r * 0.14)
        for y, kx in zip(ys, knobs):
            painter.drawLine(QLineF(xs[0], y, xs[1], y))
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(QRectF(kx - 1.6, y - 2.3, 3.2, 4.6))
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)

    elif kind == "refresh":
        # 几何环形刷新箭头
        rad = r * 0.72
        rect_arc = QRectF(cx - rad, cy - rad, rad * 2, rad * 2)
        painter.drawArc(rect_arc, 35 * 16, 285 * 16)
        # 箭头头部
        ax = cx + rad * 0.82
        ay = cy - rad * 0.48
        painter.drawPolyline(QPolygonF([
            QPointF(ax - 3.6, ay - 0.5),
            QPointF(ax, ay + 1.0),
            QPointF(ax - 0.2, ay - 3.6),
        ]))

    elif kind == "search":
        rad = r * 0.56
        ccx, ccy = cx - r * 0.18, cy - r * 0.18
        painter.drawEllipse(QPointF(ccx, ccy), rad, rad)
        painter.drawLine(QLineF(ccx + rad * 0.72, ccy + rad * 0.72, cx + r * 0.78, cy + r * 0.78))


class OctagonIconButton(QPushButton):
    """八边形切角纯矢量符号按钮（零汉字标注，悬停显示中文 tooltip）。"""

    def __init__(
        self,
        icon_kind: str,
        tooltip: str,
        size: int = 24,
        cut: float = 5.0,
        bordered: bool = False,
        fill_alpha: int = 232,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("", parent)
        self.icon_kind = icon_kind
        self.cut = cut
        self.bordered = bordered
        self.fill_alpha = fill_alpha
        self.accent_border = False
        self.show_dot = False
        self._hovered = False
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        if self.bordered:
            fill = QColor(34, 34, 38, 242) if self._hovered else QColor(12, 12, 14, self.fill_alpha)
            if self._hovered or self.accent_border:
                bcol = QColor(255, 255, 255, 165)
            else:
                bcol = QColor(255, 255, 255, 52)
            draw_octagon_card(p, r, self.cut, fill, bcol, 1.0, top_highlight=True)
        else:
            if self._hovered:
                draw_octagon_card(p, r, self.cut, QColor(255, 255, 255, 26), None, 0.0, top_highlight=False)

        fg = QColor("#FFFFFF") if self._hovered else QColor("#E4E4E7")
        draw_vector_icon(p, self.icon_kind, QRectF(0, 0, self.width(), self.height()), fg, stroke=1.5)
        if self.show_dot:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#EF4444"))
            p.drawRect(QRectF(self.width() - 6.0, 3.0, 3.0, 3.0))
        p.end()
