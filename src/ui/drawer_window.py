from __future__ import annotations

import webbrowser
from typing import List, Optional

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.config import (
    APP_AUTHOR,
    APP_NAME,
    APP_REPO_URL,
    APP_VERSION,
    BASE_DIR,
    RESOURCE_DIR,
    FilterConfig,
)
from src.models import CompDetail, DataBundle, HeroBuild
from src.ui.icon_loader import IconCache
from src.ui.theme import (
    ACCENT_WHITE,
    BG_OBSIDIAN,
    BG_WELL,
    BORDER_OUTER,
    TEXT_PRIMARY,
    OctagonIconButton,
    chamfered_octagon_path,
    draw_octagon_card,
    draw_vector_icon,
    make_font,
    num_font_family,
    placement_to_tier,
    tier_badge_fg_hex,
    tier_color,
    tier_hex,
    ui_font_family,
)
from src.win32_utils import (
    HWND_TOPMOST,
    SWP_NOMOVE,
    SWP_NOSIZE,
    WindowRect,
    apply_drawer_style,
    focus_window,
    get_window_dpi_scale,
    move_window_physical,
    set_exclude_from_capture,
    user32,
)


class ThresholdDialog(QDialog):
    """极简黑曜石八边形门槛设置对话框（强制置顶于列表窗口之前）。"""

    def __init__(self, cfg: FilterConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("门槛设置")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        ff = ui_font_family()
        nf = num_font_family()
        self.setStyleSheet(f"""
            QDialog {{
                background: #101012;
                color: #FAFAFA;
                font-family: '{ff}';
            }}
            QLabel {{
                color: #FAFAFA;
                font-size: 12px;
                padding-right: 8px;
            }}
            QDoubleSpinBox, QSpinBox {{
                background: #1A1A1E;
                color: #FAFAFA;
                border: 1px solid rgba(255, 255, 255, 42);
                border-radius: 0px;
                padding: 4px 8px;
                min-width: 96px;
                font-family: '{nf}';
                font-size: 12px;
            }}
            QDoubleSpinBox:focus, QSpinBox:focus {{
                border-color: rgba(255, 255, 255, 165);
            }}
            QPushButton {{
                background: #232327;
                color: #FAFAFA;
                border: 1px solid rgba(255, 255, 255, 42);
                border-radius: 0px;
                padding: 5px 16px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background: #303036;
                border-color: rgba(255, 255, 255, 120);
            }}
            QPushButton:default {{
                background: #FFFFFF;
                color: #0F0F10;
                border: none;
                font-weight: bold;
            }}
        """)

        form = QFormLayout(self)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(10)

        self.comp_pick = QDoubleSpinBox()
        self.comp_pick.setRange(0.0, 5.0)
        self.comp_pick.setSingleStep(0.05)
        self.comp_pick.setValue(cfg.comp_min_pick_rate)
        form.addRow("阵容出场率", self.comp_pick)

        self.comp_n = QSpinBox()
        self.comp_n.setRange(1, 5000)
        self.comp_n.setSingleStep(10)
        self.comp_n.setValue(cfg.comp_min_samples)
        form.addRow("阵容最小局数", self.comp_n)

        self.hex_pr = QDoubleSpinBox()
        self.hex_pr.setRange(0.0, 30.0)
        self.hex_pr.setSingleStep(0.5)
        self.hex_pr.setSuffix(" %")
        self.hex_pr.setValue(cfg.hex_min_play_rate)
        form.addRow("海克斯单阶段出场率", self.hex_pr)

        self.hex_n = QSpinBox()
        self.hex_n.setRange(1, 500)
        self.hex_n.setValue(cfg.hex_min_samples)
        form.addRow("海克斯单阶段局数", self.hex_n)

        self.h3_pr = QDoubleSpinBox()
        self.h3_pr.setRange(0.0, 30.0)
        self.h3_pr.setSingleStep(0.5)
        self.h3_pr.setSuffix(" %")
        self.h3_pr.setValue(cfg.hero3_min_play_rate)
        form.addRow("三神装出场率", self.h3_pr)

        self.h3_n = QSpinBox()
        self.h3_n.setRange(1, 500)
        self.h3_n.setValue(cfg.hero3_min_samples)
        form.addRow("三神装局数", self.h3_n)

        self.sp_pr = QDoubleSpinBox()
        self.sp_pr.setRange(0.0, 20.0)
        self.sp_pr.setSingleStep(0.2)
        self.sp_pr.setSuffix(" %")
        self.sp_pr.setValue(cfg.special_min_play_rate)
        form.addRow("光明 / 神器出场率", self.sp_pr)

        self.sp_n = QSpinBox()
        self.sp_n.setRange(1, 200)
        self.sp_n.setValue(cfg.special_min_samples)
        form.addRow("光明 / 神器局数", self.sp_n)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)
        self._base_cfg = cfg

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hwnd = int(self.winId())
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        self.raise_()
        self.activateWindow()

    def get_config(self) -> FilterConfig:
        return FilterConfig(
            comp_min_pick_rate=round(self.comp_pick.value(), 3),
            comp_min_samples=self.comp_n.value(),
            hex_min_play_rate=round(self.hex_pr.value(), 2),
            hex_min_samples=self.hex_n.value(),
            hero3_min_play_rate=round(self.h3_pr.value(), 2),
            hero3_min_samples=self.h3_n.value(),
            hero1_fallback_play_rate=self._base_cfg.hero1_fallback_play_rate,
            hero1_fallback_samples=self._base_cfg.hero1_fallback_samples,
            special_min_play_rate=round(self.sp_pr.value(), 2),
            special_min_samples=self.sp_n.value(),
            special_holder_min_samples=self._base_cfg.special_holder_min_samples,
            keep_drawer_open_on_select=self._base_cfg.keep_drawer_open_on_select,
            only_show_when_game_running=self._base_cfg.only_show_when_game_running,
            top_n=self._base_cfg.top_n,
        )


class HeroSlotWidget(QWidget):
    """八边形切角紧凑棋子槽位（39x54）：头像 28px + 装备托盘 10px + 白色简称。"""

    def __init__(self, hb: HeroBuild, icon_cache: IconCache, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.hb = hb
        self.icon_cache = icon_cache
        self.avatar_size = 28
        self.item_size = 10
        self.setFixedSize(39, 54)

        mode_str = "三神装(单件排名序)" if hb.build_mode == "core_3item" else (
            "单件补齐" if hb.build_mode == "single_fallback" else "无样本"
        )
        lines = [f"{hb.name} · {mode_str}"]
        if hb.combo_avg_placement is not None:
            lines.append(f"组合 #{hb.combo_avg_placement:.2f}（{hb.combo_sample_count}局）")
        for idx, it in enumerate(hb.items, 1):
            lines.append(f"{idx}. {it.name} #{it.avg_placement:.2f}（{it.sample_count}局）")
        self.setToolTip("\n".join(lines))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w = self.width()
        av = self.avatar_size
        ax = (w - av) // 2
        ay = 2

        border_col = "#FFFFFF" if self.hb.is_carry else "#52525B"
        bw = 1.3 if self.hb.is_carry else 0.7
        pm = self.icon_cache.get_octagon(self.hb.picture, av, 4.0, border_col, bw)
        if not pm.isNull():
            painter.drawPixmap(ax, ay, pm)
        else:
            path = chamfered_octagon_path(QRectF(ax, ay, av, av), 4.0)
            painter.fillPath(path, QColor(36, 36, 40, 220))
            painter.setPen(QPen(QColor(border_col), bw))
            painter.drawPath(path)
            painter.setFont(make_font(9, QFont.Weight.Medium))
            painter.setPen(TEXT_PRIMARY)
            painter.drawText(ax, ay, av, av, Qt.AlignmentFlag.AlignCenter, self.hb.short_name[:2])

        items = self.hb.items[:3]
        isz = self.item_size
        gap = 1
        if items:
            total_w = len(items) * isz + (len(items) - 1) * gap
            ix0 = (w - total_w) // 2
            iy = ay + av + 1
            painter.fillPath(chamfered_octagon_path(QRectF(ix0 - 1, iy - 0.5, total_w + 2, isz + 1), 2.0), BG_WELL)

            eq_border = "#FFFFFF" if self.hb.build_mode == "core_3item" else "#71717A"
            for i, it in enumerate(items):
                ix = ix0 + i * (isz + gap)
                ipm = self.icon_cache.get_octagon(it.picture, isz, 1.8, eq_border, 0.7)
                if not ipm.isNull():
                    painter.drawPixmap(ix, iy, ipm)
                else:
                    ip = chamfered_octagon_path(QRectF(ix, iy, isz, isz), 1.8)
                    painter.fillPath(ip, QColor(52, 52, 56))
                    painter.setPen(QPen(QColor(eq_border), 0.7))
                    painter.drawPath(ip)

        painter.setFont(make_font(8, QFont.Weight.Normal))
        painter.setPen(TEXT_PRIMARY)
        painter.drawText(0, ay + av + isz + 1, w, 12, Qt.AlignmentFlag.AlignCenter, self.hb.short_name[:4])
        painter.end()


class OctagonTierBadge(QWidget):
    """八边形切角五色评级徽章（S红/A黄/B蓝/C绿/D白）。"""

    def __init__(self, tier: str, size: int = 15, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.tier = tier
        self.setFixedSize(size, size)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        r = QRectF(0, 0, self.width(), self.height())
        draw_octagon_card(p, r, 3.0, tier_color(self.tier), None, 0.0, top_highlight=False)
        p.setFont(make_font(9, QFont.Weight.Bold, numeric=True))
        p.setPen(QColor(tier_badge_fg_hex(self.tier)))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.tier)
        p.end()


class CompRowWidget(QFrame):
    """八边形切角阵容行（高 62px，选中行左侧纯白指示条，仅评级字母和排名着色）。"""

    clicked = Signal(str)

    def __init__(
        self,
        comp: CompDetail,
        icon_cache: IconCache,
        selected: bool,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.comp = comp
        self.selected = selected
        self._hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(62)

        ff = ui_font_family()
        nf = num_font_family()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 3, 6, 3)
        layout.setSpacing(4)

        info = QWidget(self)
        info.setFixedWidth(92)
        iv = QVBoxLayout(info)
        iv.setContentsMargins(0, 4, 0, 4)
        iv.setSpacing(2)

        top_line = QHBoxLayout()
        top_line.setContentsMargins(0, 0, 0, 0)
        top_line.setSpacing(4)

        tier = placement_to_tier(comp.avg_placement)
        t_bg = tier_hex(tier)
        top_line.addWidget(OctagonTierBadge(tier, size=15, parent=info))

        name_lbl = QLabel(comp.name)
        name_lbl.setStyleSheet(f"color: #FAFAFA; font-family: '{ff}'; font-size: 11px; font-weight: 600;")
        name_lbl.setMaximumWidth(72)
        top_line.addWidget(name_lbl, 1)
        iv.addLayout(top_line)

        stat1 = QLabel(f"<span style='color:{t_bg};'>#{comp.avg_placement:.2f}</span>  ·  <span style='color:#FAFAFA;'>{comp.top4_rate:.0f}%</span>")
        stat1.setTextFormat(Qt.TextFormat.RichText)
        stat1.setStyleSheet(f"color: #FAFAFA; font-family: '{nf}'; font-size: 10px; font-weight: 600;")
        iv.addWidget(stat1)

        stat2 = QLabel(f"出场 {comp.pick_rate:.2f}  {comp.sample_count}局")
        stat2.setStyleSheet(f"color: #FAFAFA; font-family: '{nf}'; font-size: 9px;")
        iv.addWidget(stat2)

        layout.addWidget(info)

        heroes_box = QHBoxLayout()
        heroes_box.setContentsMargins(0, 0, 0, 0)
        heroes_box.setSpacing(2)
        for hb in comp.heroes[:10]:
            heroes_box.addWidget(HeroSlotWidget(hb, icon_cache, self))
        heroes_box.addStretch(1)
        layout.addLayout(heroes_box, 1)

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
        if self.selected:
            draw_octagon_card(p, r, 6.0, QColor(255, 255, 255, 28), QColor(255, 255, 255, 86), 1.0, top_highlight=False)
            p.fillPath(chamfered_octagon_path(QRectF(2.5, 11.0, 2.5, self.height() - 22.0), 1.0), ACCENT_WHITE)
        elif self._hovered:
            draw_octagon_card(p, r, 6.0, QColor(255, 255, 255, 20), QColor(255, 255, 255, 50), 1.0, top_highlight=False)
        else:
            draw_octagon_card(p, r, 6.0, QColor(255, 255, 255, 8), QColor(255, 255, 255, 18), 1.0, top_highlight=False)
        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.comp.comp_id)
        super().mousePressEvent(event)


class SearchBoxFrame(QFrame):
    """八边形切角搜索框（左侧带放大镜矢量符号）。"""

    text_changed = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(26)
        self.setMinimumWidth(140)
        hl = QHBoxLayout(self)
        hl.setContentsMargins(24, 0, 8, 0)
        hl.setSpacing(0)

        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText("搜索阵容或棋子...")
        self.edit.setClearButtonEnabled(True)
        self.edit.setStyleSheet(f"""
            QLineEdit {{
                background: transparent;
                border: none;
                color: #FAFAFA;
                font-family: '{ui_font_family()}';
                font-size: 11px;
                padding: 0px;
            }}
        """)
        self.edit.textChanged.connect(self.text_changed.emit)
        hl.addWidget(self.edit)

    def text(self) -> str:
        return self.edit.text()

    def clear(self) -> None:
        self.edit.clear()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        draw_octagon_card(p, r, 5.0, QColor(255, 255, 255, 12), QColor(255, 255, 255, 36), 1.0, top_highlight=False)
        draw_vector_icon(p, "search", QRectF(4, 2, 18, self.height() - 4), QColor("#FAFAFA"), stroke=1.4)
        p.end()


class AboutDialog(QDialog):
    """极简黑曜石八边形「关于」弹窗，展示专属 Logo、作者署名与项目主页。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(f"关于 {APP_NAME}")
        self.setFixedSize(316, 286)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = DrawerPanelFrame(self)
        outer.addWidget(card)

        v = QVBoxLayout(card)
        v.setContentsMargins(24, 24, 24, 20)
        v.setSpacing(6)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)

        logo_lbl = QLabel(card)
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_lbl.setStyleSheet("background: transparent;")
        logo_path = RESOURCE_DIR / "assets" / "logo.png"
        if not logo_path.exists():
            logo_path = BASE_DIR / "assets" / "logo.png"
        if logo_path.exists():
            pm = QPixmap(str(logo_path))
            if not pm.isNull():
                logo_lbl.setPixmap(pm.scaled(76, 76, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        v.addWidget(logo_lbl)
        v.addSpacing(4)

        ff = ui_font_family()
        nf = num_font_family()

        title = QLabel(APP_NAME, card)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet(f"color: #FAFAFA; font-family: '{nf}'; font-size: 18px; font-weight: 700; background: transparent;")
        v.addWidget(title)

        meta = QLabel(f"v{APP_VERSION}  ·  by {APP_AUTHOR}", card)
        meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        meta.setStyleSheet(f"color: #F5C451; font-family: '{nf}'; font-size: 12px; font-weight: 600; background: transparent;")
        v.addWidget(meta)

        v.addSpacing(4)
        desc = QLabel("金铲铲之战 PC 端低开销实时悬浮助手", card)
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc.setStyleSheet(f"color: rgba(250, 250, 250, 175); font-family: '{ff}'; font-size: 11px; background: transparent;")
        v.addWidget(desc)

        v.addSpacing(6)
        sep = QFrame(card)
        sep.setFixedHeight(1)
        sep.setFixedWidth(220)
        sep.setStyleSheet("background: rgba(255, 255, 255, 22); border: none;")
        v.addWidget(sep, alignment=Qt.AlignmentFlag.AlignCenter)
        v.addSpacing(6)

        link_btn = QPushButton("GitHub · yvesory/jcc-assistant", card)
        link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        link_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                color: #FAFAFA;
                font-family: '{nf}';
                font-size: 11px;
                padding: 2px 6px;
            }}
            QPushButton:hover {{
                color: #F5C451;
            }}
        """)
        link_btn.clicked.connect(lambda: webbrowser.open(APP_REPO_URL))
        v.addWidget(link_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        copy_lbl = QLabel(f"© 2026 {APP_AUTHOR}", card)
        copy_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        copy_lbl.setStyleSheet(f"color: rgba(250, 250, 250, 110); font-family: '{nf}'; font-size: 10px; background: transparent;")
        v.addWidget(copy_lbl)

        v.addSpacing(6)
        close_btn = QPushButton("关闭", card)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setFixedSize(88, 28)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(255, 255, 255, 16);
                color: #FAFAFA;
                border: 1px solid rgba(255, 255, 255, 48);
                border-radius: 0px;
                font-family: '{ff}';
                font-size: 11px;
            }}
            QPushButton:hover {{
                background: rgba(255, 255, 255, 32);
                border-color: rgba(255, 255, 255, 120);
            }}
        """)
        close_btn.clicked.connect(self.accept)
        v.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignCenter)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hwnd = int(self.winId())
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        self.raise_()
        self.activateWindow()


class DrawerPanelFrame(QFrame):
    """八边形切角黑曜石主面板。"""

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        draw_octagon_card(p, r, 10.0, BG_OBSIDIAN, BORDER_OUTER, 1.0, top_highlight=True)
        p.end()


class CompDrawerWindow(QWidget):
    """右上角可折叠抽屉窗口：收起态 58x28 八边形双符号按钮（录像机+下箭头），展开态含全阵容搜索。"""

    comp_selected = Signal(object)
    expanded_changed = Signal(bool)
    manual_scan_requested = Signal()
    refresh_requested = Signal()
    config_changed = Signal(object)
    minimize_to_tray_requested = Signal()
    quit_requested = Signal()

    COLLAPSED_W = 58
    COLLAPSED_H = 28
    EXPANDED_W = 540
    EXPANDED_H = 500

    def __init__(
        self,
        icon_cache: IconCache,
        cfg: FilterConfig,
        exclude_from_capture: bool = True,
    ) -> None:
        super().__init__(None)
        self.icon_cache = icon_cache
        self.cfg = cfg
        self.exclude_from_capture = exclude_from_capture
        self.bundle: Optional[DataBundle] = None
        self.selected_comp_id: Optional[str] = None
        self.expanded = False
        self._search_query: str = ""
        self._last_target: Optional[WindowRect] = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setWindowTitle("JCC_Drawer")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶行始终保留右上角双按钮（左录像红点识别 + 右展开/收起，展开后位置 0px 不变）
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(0)
        top_row.addStretch(1)

        self.pill = QWidget()
        self.pill.setFixedSize(self.COLLAPSED_W, self.COLLAPSED_H)
        pill_layout = QHBoxLayout(self.pill)
        pill_layout.setContentsMargins(0, 0, 0, 0)
        pill_layout.setSpacing(2)

        self.scan_btn = OctagonIconButton("camera", "手动识别海克斯/神器 (F8)", size=28, cut=5.5, bordered=True)
        self.scan_btn.clicked.connect(self._on_manual_scan_clicked)
        pill_layout.addWidget(self.scan_btn)

        self.toggle_btn = OctagonIconButton("chevron_down", "展开阵容列表", size=28, cut=5.5, bordered=True)
        self.toggle_btn.clicked.connect(self.toggle_expanded)
        pill_layout.addWidget(self.toggle_btn)

        top_row.addWidget(self.pill)
        root.addLayout(top_row)

        # 展开态与顶部双按钮之间的透明间隔（避开游戏阶段栏，收起态隐藏）
        self._panel_gap = QWidget()
        self._panel_gap.setStyleSheet("background: transparent;")
        self._panel_gap.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._panel_gap.setFixedHeight(0)
        self._panel_gap.hide()
        root.addWidget(self._panel_gap)

        # 展开态八边形主面板
        self.panel = DrawerPanelFrame()
        pv = QVBoxLayout(self.panel)
        pv.setContentsMargins(10, 8, 10, 8)
        pv.setSpacing(6)

        tb = QHBoxLayout()
        tb.setContentsMargins(2, 0, 0, 0)
        tb.setSpacing(3)

        self.header_lbl = QLabel("Top 10")
        self.header_lbl.setStyleSheet(
            f"color: #FAFAFA; font-family: '{num_font_family()}'; font-size: 11px; font-weight: 600;"
        )
        tb.addWidget(self.header_lbl)

        self.search_box = SearchBoxFrame(self.panel)
        self.search_box.text_changed.connect(self._on_search_changed)
        tb.addWidget(self.search_box, 1)

        btn_clear = OctagonIconButton("unpin", "取消选定阵容", size=24, cut=4.5, bordered=False)
        btn_clear.clicked.connect(lambda: self._emit_select(None))
        tb.addWidget(btn_clear)

        btn_cfg = OctagonIconButton("sliders", "门槛设置", size=24, cut=4.5, bordered=False)
        btn_cfg.clicked.connect(self._open_threshold_dialog)
        tb.addWidget(btn_cfg)

        btn_refresh = OctagonIconButton("refresh", "强制刷新数据", size=24, cut=4.5, bordered=False)
        btn_refresh.clicked.connect(self.refresh_requested.emit)
        tb.addWidget(btn_refresh)

        btn_quit = OctagonIconButton("close", "最小化到托盘", size=24, cut=4.5, bordered=False)
        btn_quit.clicked.connect(self.minimize_to_tray_requested.emit)
        tb.addWidget(btn_quit)
        pv.addLayout(tb)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background: rgba(255, 255, 255, 20); border: none;")
        pv.addWidget(sep)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical {
                background: #18181B;
                width: 5px;
                margin: 2px 0;
                border: none;
            }
            QScrollBar::handle:vertical {
                background: #52525B;
                min-height: 28px;
                border: none;
            }
            QScrollBar::handle:vertical:hover {
                background: #A1A1AA;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
                background: none;
                border: none;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: #18181B;
                border: none;
            }
        """)
        self.list_container = QWidget()
        self.list_container.setStyleSheet("background: transparent;")
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 1, 2, 1)
        self.list_layout.setSpacing(4)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(self.list_container)
        pv.addWidget(self.scroll, 1)

        footer = QPushButton(f"{APP_NAME} v{APP_VERSION} · by {APP_AUTHOR}", self.panel)
        footer.setCursor(Qt.CursorShape.PointingHandCursor)
        footer.setFixedHeight(16)
        footer.setToolTip(APP_REPO_URL)
        footer.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                color: rgba(250, 250, 250, 108);
                font-family: '{num_font_family()}';
                font-size: 10px;
                padding: 0px;
            }}
            QPushButton:hover {{
                color: #FAFAFA;
            }}
        """)
        footer.clicked.connect(lambda: webbrowser.open(APP_REPO_URL))
        pv.addWidget(footer)

        root.addWidget(self.panel)
        self.panel.hide()
        self.pill.show()
        self.setFixedSize(self.COLLAPSED_W, self.COLLAPSED_H)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hwnd = int(self.winId())
        apply_drawer_style(hwnd, allow_activate=self.expanded)
        if self.exclude_from_capture:
            set_exclude_from_capture(hwnd, True)
        if self._last_target is not None:
            self._apply_geometry()

    def _update_toggle_style(self) -> None:
        has_sel = bool(self.selected_comp_id)
        self.toggle_btn.accent_border = has_sel
        self.toggle_btn.show_dot = False
        if self.expanded:
            self.toggle_btn.icon_kind = "chevron_up"
            self.toggle_btn.setToolTip("收起列表")
        else:
            self.toggle_btn.icon_kind = "chevron_down"
            self.toggle_btn.setToolTip("展开阵容列表")
        self.toggle_btn.update()

    def _apply_geometry(self) -> None:
        if self._last_target is None or self._last_target.is_minimized:
            return
        wr = self._last_target
        hwnd = int(self.winId())
        dpr = float(self.devicePixelRatioF() or 0.0)
        if dpr <= 0.0:
            dpr = get_window_dpi_scale(hwnd) if hwnd else 1.0
        if dpr <= 0.0:
            dpr = 1.0

        right_edge = wr.x + int(wr.width * 0.885)
        anchor_y = wr.y + int(wr.height * 0.010)

        if self.expanded:
            gap_log = 6
            max_w_log = max(420, int(wr.width * 0.55 / dpr))
            max_h_log = max(320, int(wr.height * 0.78 / dpr))
            panel_w = min(self.EXPANDED_W, max_w_log)
            panel_h = min(self.EXPANDED_H, max_h_log)
            self._panel_gap.setFixedHeight(gap_log)
            self._panel_gap.show()
            self.panel.setFixedSize(panel_w, panel_h)
            self.panel.show()
            lw = panel_w
            lh = self.COLLAPSED_H + gap_log + panel_h
            phys_w = int(round(lw * dpr))
            phys_h = int(round(lh * dpr))
            anchor_x = max(wr.x + 8, right_edge - phys_w)
        else:
            self.panel.hide()
            self._panel_gap.hide()
            lw, lh = self.COLLAPSED_W, self.COLLAPSED_H
            phys_w = int(round(lw * dpr))
            phys_h = int(round(lh * dpr))
            anchor_x = right_edge - phys_w

        log_x = int(round(anchor_x / dpr))
        log_y = int(round(anchor_y / dpr))
        self.setFixedSize(lw, lh)
        self.move(log_x, log_y)
        move_window_physical(hwnd, anchor_x, anchor_y, phys_w, phys_h)

        # 展开态允许获得焦点（供搜索框输入）；收起态恢复 WS_EX_NOACTIVATE 绝不抢游戏焦点
        apply_drawer_style(hwnd, allow_activate=self.expanded)
        if self.exclude_from_capture:
            set_exclude_from_capture(hwnd, True)
        self._update_toggle_style()

    def sync_to_rect(self, wr: WindowRect) -> None:
        if wr.is_minimized:
            self.hide()
            return
        changed = (
            self._last_target is None
            or self._last_target.x != wr.x
            or self._last_target.y != wr.y
            or self._last_target.width != wr.width
            or self._last_target.height != wr.height
        )
        self._last_target = wr
        if not self.isVisible():
            self._apply_geometry()
            self.show()
            self._apply_geometry()
        elif changed:
            self._apply_geometry()

    def expand(self) -> None:
        self.expanded = True
        self._apply_geometry()
        self.expanded_changed.emit(True)

    def collapse(self) -> None:
        self.expanded = False
        self._apply_geometry()
        self.expanded_changed.emit(False)

    def toggle_expanded(self) -> None:
        if self.expanded:
            self.collapse()
        else:
            self.expand()

    def set_bundle(self, bundle: DataBundle) -> None:
        self.bundle = bundle
        pool_count = len(bundle.all_comps) if bundle.all_comps else len(bundle.comps)
        self.header_lbl.setText(f"{bundle.game_version} · {pool_count}")
        if self.selected_comp_id:
            valid = self.selected_comp_id in bundle.all_comps_by_id or self.selected_comp_id in bundle.comps_by_id
            if not valid:
                self.selected_comp_id = None
                self.comp_selected.emit(None)
        self._rebuild_rows()

    def refresh_icons(self) -> None:
        self._rebuild_rows()

    def get_visible_comps(self) -> List[CompDetail]:
        """搜索为空时默认展示 Top 10；有搜索词时从全部阵容中按阵容名或棋子名实时过滤。"""
        if not self.bundle:
            return []
        q = self._search_query.strip().lower().replace("·", "")
        if not q:
            return self.bundle.comps
        pool = self.bundle.all_comps if self.bundle.all_comps else self.bundle.comps
        matched: List[CompDetail] = []
        for c in pool:
            if q in c.name.lower().replace("·", ""):
                matched.append(c)
                continue
            if any(
                q in h.name.lower().replace("·", "") or q in h.short_name.lower()
                for h in c.heroes
            ):
                matched.append(c)
        return matched

    def _on_search_changed(self, text: str) -> None:
        self._search_query = text
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        while self.list_layout.count() > 0:
            item = self.list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        visible = self.get_visible_comps()
        if not visible:
            msg = "未找到匹配阵容" if self._search_query.strip() else "暂无数据"
            empty = QLabel(msg)
            empty.setStyleSheet(f"color: #FAFAFA; font-family: '{ui_font_family()}'; font-size: 11px; padding: 16px;")
            self.list_layout.addWidget(empty)
            self.list_layout.addStretch(1)
            return

        for comp in visible:
            row = CompRowWidget(
                comp,
                self.icon_cache,
                selected=(comp.comp_id == self.selected_comp_id),
                parent=self.list_container,
            )
            row.clicked.connect(self._on_row_clicked)
            self.list_layout.addWidget(row)
        self.list_layout.addStretch(1)
        self.list_container.adjustSize()
        self.list_layout.activate()
        self._update_toggle_style()

    def _on_manual_scan_clicked(self) -> None:
        if self.expanded:
            self.collapse()
        self.manual_scan_requested.emit()
        if self._last_target and self._last_target.is_game_window and self._last_target.hwnd:
            focus_window(self._last_target.hwnd)

    def _on_row_clicked(self, comp_id: str) -> None:
        if not self.bundle:
            return
        comp = self.bundle.all_comps_by_id.get(comp_id) or self.bundle.comps_by_id.get(comp_id)
        self._emit_select(comp)
        if not self.cfg.keep_drawer_open_on_select:
            self.collapse()
        if self._last_target and self._last_target.is_game_window and self._last_target.hwnd:
            focus_window(self._last_target.hwnd)

    def _emit_select(self, comp: Optional[CompDetail]) -> None:
        self.selected_comp_id = comp.comp_id if comp else None
        self.comp_selected.emit(comp)
        self._rebuild_rows()

    def _open_threshold_dialog(self) -> None:
        dlg = ThresholdDialog(self.cfg, self)
        dlg.adjustSize()
        center = self.geometry().center()
        dlg.move(
            center.x() - dlg.width() // 2,
            center.y() - dlg.height() // 2,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.cfg = dlg.get_config()
            self.cfg.save()
            self.config_changed.emit(self.cfg)
        apply_drawer_style(int(self.winId()), allow_activate=self.expanded)
