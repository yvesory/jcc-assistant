from __future__ import annotations

import time
from typing import List, Optional, Tuple

from PySide6.QtCore import QLineF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import QWidget

from src.config import format_short_equip_name, is_radiant_hex
from src.models import (
    CompDetail,
    DataBundle,
    DetectedCard,
    HeroBuild,
    RecognitionState,
    SpecialEquipRec,
)
from src.ui.icon_loader import IconCache
from src.ui.theme import (
    BG_OBSIDIAN,
    BG_SUBTLE,
    BG_WELL,
    BORDER_OUTER,
    DIVIDER,
    TEXT_PRIMARY,
    chamfered_octagon_path,
    draw_crisp_text,
    draw_octagon_card,
    draw_rich_line,
    make_font,
    placement_to_tier,
    tier_badge_fg_hex,
    tier_color,
)
from src.win32_utils import (
    WindowRect,
    apply_click_through,
    move_window_physical,
    set_exclude_from_capture,
)


class PassThroughOverlayWindow(QWidget):
    """全屏/游戏客户区物理级鼠标穿透置顶悬浮层（八边形切角 · 红黄蓝绿白五级 · 评价内嵌卡片）。"""

    def __init__(self, icon_cache: IconCache, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self.icon_cache = icon_cache
        self.exclude_from_capture = exclude_from_capture

        self.bundle: Optional[DataBundle] = None
        self.selected_comp: Optional[CompDetail] = None
        self.drawer_expanded: bool = False
        self.rec_state: RecognitionState = RecognitionState()
        self.status_text: str = ""
        self.status_expire_ts: float = 0.0
        self._last_rect: Optional[WindowRect] = None
        self._ex_style: int = 0

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowTitle("JCC_Overlay_PassThrough")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hwnd = int(self.winId())
        self._ex_style = apply_click_through(hwnd, enabled=True)
        if self.exclude_from_capture:
            set_exclude_from_capture(hwnd, True)

    def get_ex_style(self) -> int:
        return self._ex_style

    def sync_to_rect(self, wr: WindowRect) -> None:
        if wr.is_minimized:
            self.hide()
            return
        changed = (
            self._last_rect is None
            or self._last_rect.x != wr.x
            or self._last_rect.y != wr.y
            or self._last_rect.width != wr.width
            or self._last_rect.height != wr.height
        )
        self._last_rect = wr
        if not self.isVisible():
            self._apply_geometry(wr)
            self.show()
            self._apply_geometry(wr)
        elif changed:
            self._apply_geometry(wr)

    def _apply_geometry(self, wr: WindowRect) -> None:
        hwnd = int(self.winId())
        dpr = float(self.devicePixelRatioF() or 0.0)
        if dpr <= 0.0:
            dpr = 1.0
        self.setGeometry(
            int(round(wr.x / dpr)),
            int(round(wr.y / dpr)),
            int(round(wr.width / dpr)),
            int(round(wr.height / dpr)),
        )
        move_window_physical(hwnd, wr.x, wr.y, wr.width, wr.height)
        apply_click_through(hwnd, enabled=True)
        if self.exclude_from_capture:
            set_exclude_from_capture(hwnd, True)
        self.update()

    def set_drawer_expanded(self, expanded: bool) -> None:
        self.drawer_expanded = expanded
        self.update()

    def set_bundle(self, bundle: DataBundle) -> None:
        self.bundle = bundle
        if self.selected_comp is not None:
            self.selected_comp = (
                bundle.all_comps_by_id.get(self.selected_comp.comp_id)
                or bundle.comps_by_id.get(self.selected_comp.comp_id)
            )
        self.update()

    def set_selected_comp(self, comp: Optional[CompDetail]) -> None:
        self.selected_comp = comp
        self.update()

    def set_recognition_state(self, state: RecognitionState) -> None:
        self.rec_state = state
        self.update()

    def set_status(self, text: str, ttl_sec: Optional[float] = None) -> None:
        self.status_text = text
        self.status_expire_ts = (time.time() + ttl_sec) if ttl_sec else 0.0
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w = float(self.width())
        h = float(self.height())
        if w <= 10 or h <= 10:
            return

        if self.selected_comp is not None and not self.drawer_expanded:
            self._paint_selected_comp_bar(painter, w, h, self.selected_comp)

        if self.bundle is not None and self.rec_state.cards:
            if self.rec_state.mode == "HEXTECH":
                self._paint_hex_annotations(painter, w, h, self.rec_state)
            elif self.rec_state.mode == "ARTIFACT":
                self._paint_equip_annotations(painter, w, h, self.rec_state, is_radiant=False)
            elif self.rec_state.mode == "RADIANT_ARMORY":
                self._paint_equip_annotations(painter, w, h, self.rec_state, is_radiant=True)

        if self.status_text and not self.drawer_expanded and (self.status_expire_ts == 0.0 or time.time() < self.status_expire_ts):
            self._paint_status_toast(painter, w, h, self.status_text)

        painter.end()

    def _paint_status_toast(self, painter: QPainter, w: float, h: float, text: str) -> None:
        font = make_font(11, QFont.Weight.Medium)
        painter.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text)
        box_w = min(w * 0.25, tw + 22)
        box_h = 24.0
        right_edge = w * 0.885
        if self.selected_comp is not None:
            ty = self._compute_pinned_bar_rect(w, h, self.selected_comp).bottom() + 6.0
        else:
            right_edge = w * 0.885 - 64.0
            ty = h * 0.012
        rect = QRectF(right_edge - box_w, ty, box_w, box_h)
        draw_octagon_card(painter, rect, 5.0, BG_SUBTLE, BORDER_OUTER, 1.0)
        draw_crisp_text(painter, rect, Qt.AlignmentFlag.AlignCenter, text, TEXT_PRIMARY, shadow=False)

    def _compute_pinned_bar_rect(self, w: float, h: float, comp: CompDetail) -> QRectF:
        scale = max(0.80, min(1.08, w / 1920.0))
        heroes = comp.heroes[:10]
        count = max(1, len(heroes))
        avatar = int(round(36 * scale))
        item_sz = int(round(12 * scale))
        slot_w = max(avatar + 8 * scale, item_sz * 3 + 8 * scale, 44 * scale)
        pad_x = 12.0 * scale
        left_info_w = 104.0 * scale
        bar_w = pad_x * 2 + left_info_w + count * slot_w
        bar_h = 68.0 * scale

        top_right_edge = w * 0.885 - 64.0
        bx_top = top_right_edge - bar_w
        if bx_top >= w * 0.615:
            return QRectF(bx_top, h * 0.010, bar_w, bar_h)
        return QRectF(w * 0.885 - bar_w, h * 0.056, bar_w, bar_h)

    def _paint_selected_comp_bar(self, painter: QPainter, w: float, h: float, comp: CompDetail) -> None:
        scale = max(0.80, min(1.08, w / 1920.0))
        heroes = comp.heroes[:10]
        avatar = int(round(36 * scale))
        item_sz = int(round(12 * scale))
        slot_w = max(avatar + 8 * scale, item_sz * 3 + 8 * scale, 44 * scale)
        pad_x = 12.0 * scale
        left_info_w = 104.0 * scale

        bar_rect = self._compute_pinned_bar_rect(w, h, comp)
        bx, by = bar_rect.left(), bar_rect.top()
        draw_octagon_card(painter, bar_rect, 8 * scale, BG_OBSIDIAN, BORDER_OUTER, 1.0)

        tier = placement_to_tier(comp.avg_placement)
        t_col = tier_color(tier)
        t_fg = QColor(tier_badge_fg_hex(tier))
        tier_rect = QRectF(bx + pad_x, by + 11 * scale, 16 * scale, 16 * scale)
        draw_octagon_card(painter, tier_rect, 3.5 * scale, t_col, None, 0.0, top_highlight=False)
        painter.setFont(make_font(int(10 * scale), QFont.Weight.Bold, numeric=True))
        draw_crisp_text(painter, tier_rect, Qt.AlignmentFlag.AlignCenter, tier, t_fg, shadow=False)

        name_font = make_font(int(13 * scale), QFont.Weight.DemiBold)
        painter.setFont(name_font)
        fm_n = QFontMetrics(name_font)
        name_avail = int(left_info_w - 28 * scale)
        disp_name = fm_n.elidedText(comp.name, Qt.TextElideMode.ElideRight, name_avail)
        draw_crisp_text(
            painter,
            QRectF(bx + pad_x + 21 * scale, by + 10 * scale, name_avail, 18 * scale),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            disp_name,
            TEXT_PRIMARY,
            shadow=False,
        )

        # 除评级字母和排名外，其他字统一纯白
        draw_rich_line(
            painter,
            QRectF(bx + pad_x, by + 32 * scale, left_info_w - 8 * scale, 14 * scale),
            [
                (f"#{comp.avg_placement:.2f}", t_col),
                (f"  ·  前四 {comp.top4_rate:.0f}%", TEXT_PRIMARY),
            ],
            make_font(int(11 * scale), QFont.Weight.Medium, numeric=True),
        )
        draw_crisp_text(
            painter,
            QRectF(bx + pad_x, by + 47 * scale, left_info_w - 8 * scale, 13 * scale),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"出场 {comp.pick_rate:.2f}  {comp.sample_count}局",
            TEXT_PRIMARY,
            shadow=False,
        )

        div_x = bx + pad_x + left_info_w - 5 * scale
        painter.setPen(QPen(DIVIDER, 1.0))
        painter.drawLine(QLineF(div_x, by + 12 * scale, div_x, bar_rect.bottom() - 12 * scale))

        start_x = bx + pad_x + left_info_w
        for idx, hb in enumerate(heroes):
            sx = start_x + idx * slot_w
            ax = sx + (slot_w - avatar) / 2.0
            ay = by + 6 * scale
            self._paint_mini_hero(painter, hb, sx, slot_w, ax, ay, avatar, item_sz, scale)

    def _paint_mini_hero(
        self,
        painter: QPainter,
        hb: HeroBuild,
        sx: float,
        slot_w: float,
        ax: float,
        ay: float,
        avatar: int,
        item_sz: int,
        scale: float,
    ) -> None:
        border_col = "#FFFFFF" if hb.is_carry else "#66666E"
        bw = 1.4 if hb.is_carry else 0.8
        pm = self.icon_cache.get_octagon(hb.picture, avatar, 5.0, border_col, bw)
        if not pm.isNull():
            painter.drawPixmap(int(ax), int(ay), pm)
        else:
            r = QRectF(ax, ay, avatar, avatar)
            draw_octagon_card(painter, r, 5.0, QColor(36, 36, 40, 220), QColor(border_col), bw, top_highlight=False)
            painter.setFont(make_font(int(9 * scale), QFont.Weight.Medium))
            draw_crisp_text(painter, r, Qt.AlignmentFlag.AlignCenter, hb.short_name[:2], TEXT_PRIMARY, shadow=False)

        items = hb.items[:3]
        if items:
            gap = 1.0
            total_iw = len(items) * item_sz + (len(items) - 1) * gap
            ix0 = sx + (slot_w - total_iw) / 2.0
            iy = ay + avatar + 2 * scale
            well_rect = QRectF(ix0 - 1.5, iy - 1.0, total_iw + 3.0, item_sz + 2.0)
            painter.fillPath(chamfered_octagon_path(well_rect, 2.5), BG_WELL)

            eq_border = "#FFFFFF" if hb.build_mode == "core_3item" else "#71717A"
            for i, it in enumerate(items):
                ix = ix0 + i * (item_sz + gap)
                ipm = self.icon_cache.get_octagon(it.picture, item_sz, 2.0, eq_border, 0.7)
                if not ipm.isNull():
                    painter.drawPixmap(int(ix), int(iy), ipm)
                else:
                    ir = QRectF(ix, iy, item_sz, item_sz)
                    draw_octagon_card(painter, ir, 2.0, QColor(52, 52, 56), QColor(eq_border), 0.7, top_highlight=False)

        painter.setFont(make_font(int(9 * scale), QFont.Weight.Normal))
        draw_crisp_text(
            painter,
            QRectF(sx, ay + avatar + item_sz + 2.5 * scale, slot_w, 12 * scale),
            Qt.AlignmentFlag.AlignCenter,
            hb.short_name[:4],
            TEXT_PRIMARY,
            shadow=False,
        )

    def _compute_inner_card_anchor(
        self,
        card: DetectedCard,
        w: float,
        h: float,
        box_w: float,
        box_h: float,
    ) -> QRectF:
        """锚定到海克斯/神器卡片描述下方的卡片内部空白网格区（y ≈ 0.545..0.688），绝不跑到卡片外面。"""
        cx = card.rx * w
        lx = max(12.0, min(w - box_w - 12.0, cx - box_w / 2.0))
        top_inside = card.ry * h + h * 0.092
        bottom_limit = h * 0.686
        if top_inside + box_h > bottom_limit:
            # 高密度（如光明装备推荐）时贴卡片下内缘微向上收紧，仍保证落在卡片内部
            ly = max(card.ry * h + h * 0.068, bottom_limit - box_h)
        else:
            ly = top_inside
        return QRectF(lx, ly, box_w, box_h)

    def _paint_hex_annotations(
        self,
        painter: QPainter,
        w: float,
        h: float,
        state: RecognitionState,
    ) -> None:
        assert self.bundle is not None
        scale = max(0.76, min(1.30, w / 1920.0))
        stage = state.stage
        box_w = w * 0.128

        for card in state.cards:
            is_rad = is_radiant_hex(card.name)

            # 顶行（居中放大加粗）：仅显示该海克斯本身的评级与平均排名
            gh = self.bundle.get_global_hex(card.name, stage)
            hero_is_numeric = gh is not None
            if gh is not None:
                gt = placement_to_tier(gh.avg_placement)
                gc = tier_color(gt)
                hero_segs: List[Tuple[str, QColor]] = [
                    (gt, gc),
                    ("  ", TEXT_PRIMARY),
                    (f"#{gh.avg_placement:.2f}", gc),
                ]
            else:
                hero_segs = [("暂无数据", TEXT_PRIMARY)]

            sub_rows: List[List[Tuple[str, QColor]]] = []

            # 1) 最适阵容排名
            best = self.bundle.get_best_hex(card.name, stage)
            if best is not None:
                bt = placement_to_tier(best.avg_placement)
                bc = tier_color(bt)
                sub_rows.append([
                    (f"最适 {best.comp_name} ", TEXT_PRIMARY),
                    (bt, bc),
                    (" ", TEXT_PRIMARY),
                    (f"#{best.avg_placement:.2f}", bc),
                ])
            else:
                sub_rows.append([("最适 暂无达标样本", TEXT_PRIMARY)])

            # 2) 当前选定阵容排名
            if self.selected_comp is not None:
                cur = self.bundle.get_comp_hex(self.selected_comp.comp_id, card.name, stage)
                if cur is not None:
                    ct = placement_to_tier(cur.avg_placement)
                    cc = tier_color(ct)
                    snote = f"少{cur.sample_count}" if cur.is_low_sample else f"{cur.sample_count}"
                    sub_rows.append([
                        (f"当前 {self.selected_comp.name} ", TEXT_PRIMARY),
                        (ct, cc),
                        (" ", TEXT_PRIMARY),
                        (f"#{cur.avg_placement:.2f}", cc),
                        (f" ({snote})", TEXT_PRIMARY),
                    ])
                else:
                    sub_rows.append([
                        (f"当前 {self.selected_comp.name} 暂无", TEXT_PRIMARY),
                    ])

            # 3) 光明装备推荐（统一居中）
            if is_rad:
                target_comp: Optional[CompDetail] = self.selected_comp
                if target_comp is None and best is not None:
                    target_comp = self.bundle.comps_by_id.get(best.comp_id)
                if target_comp is not None and target_comp.radiant_recs:
                    for r in target_comp.radiant_recs[:2]:
                        sn = format_short_equip_name(r.name).replace("光明", "光·")
                        if r.best_hero_short and r.best_hero_avg is not None:
                            rt = placement_to_tier(r.best_hero_avg)
                            rc = tier_color(rt)
                            sub_rows.append([
                                (f"{sn} {r.best_hero_short} ", TEXT_PRIMARY),
                                (rt, rc),
                                (" ", TEXT_PRIMARY),
                                (f"#{r.best_hero_avg:.2f}", rc),
                            ])
                        else:
                            rt = placement_to_tier(r.avg_placement)
                            rc = tier_color(rt)
                            sub_rows.append([
                                (f"{sn} ", TEXT_PRIMARY),
                                (rt, rc),
                                (" ", TEXT_PRIMARY),
                                (f"#{r.avg_placement:.2f}", rc),
                            ])

            n_sub = len(sub_rows)
            if n_sub >= 4:
                hero_px = int(15.5 * scale)
                hero_h = 22.0 * scale
                sub_px = int(11.5 * scale)
                sub_h = 18.0 * scale
                pad_y = 5.0 * scale
            else:
                hero_px = int(17.5 * scale)
                hero_h = 26.0 * scale
                sub_px = int(12.5 * scale)
                sub_h = 21.0 * scale
                pad_y = 6.0 * scale
            pad_x = 5.0 * scale
            box_h = pad_y * 2 + hero_h + n_sub * sub_h
            rect = self._compute_inner_card_anchor(card, w, h, box_w, box_h)

            f_hero = make_font(hero_px, QFont.Weight.Bold, numeric=hero_is_numeric)
            f_sub = make_font(sub_px, QFont.Weight.DemiBold)
            y_cursor = rect.top() + pad_y
            draw_rich_line(
                painter,
                QRectF(rect.left() + pad_x, y_cursor, box_w - pad_x * 2, hero_h),
                hero_segs,
                f_hero,
                shadow=True,
                center=True,
            )
            y_cursor += hero_h
            for segs in sub_rows:
                draw_rich_line(
                    painter,
                    QRectF(rect.left() + pad_x, y_cursor, box_w - pad_x * 2, sub_h),
                    segs,
                    f_sub,
                    shadow=True,
                    center=True,
                )
                y_cursor += sub_h

    def _paint_equip_annotations(
        self,
        painter: QPainter,
        w: float,
        h: float,
        state: RecognitionState,
        is_radiant: bool,
    ) -> None:
        assert self.bundle is not None
        scale = max(0.76, min(1.30, w / 1920.0))
        count = max(1, len(state.cards))
        box_w = min(w / count - 28.0, w * 0.128)

        for card in state.cards:
            hero_segs: List[Tuple[str, QColor]] = []
            hero_is_numeric = False
            sub_rows: List[List[Tuple[str, QColor]]] = []
            rec: Optional[SpecialEquipRec] = None
            if self.selected_comp is not None:
                lookup = self.selected_comp.radiant_by_name if is_radiant else self.selected_comp.artifact_by_name
                rec = lookup.get(card.name)
                if rec is not None:
                    rt = placement_to_tier(rec.avg_placement)
                    rc = tier_color(rt)
                    snote = f"少{rec.sample_count}" if rec.is_low_sample else f"{rec.sample_count}局"
                    hero_segs = [(rt, rc), ("  ", TEXT_PRIMARY), (f"#{rec.avg_placement:.2f}", rc)]
                    hero_is_numeric = True
                    sub_rows.append([(f"{self.selected_comp.name} ({snote})", TEXT_PRIMARY)])
                    if rec.best_hero_name:
                        if rec.best_hero_avg is not None:
                            ht = placement_to_tier(rec.best_hero_avg)
                            hc = tier_color(ht)
                            sub_rows.append([
                                (f"适配 {rec.best_hero_short} ", TEXT_PRIMARY),
                                (ht, hc),
                                (" ", TEXT_PRIMARY),
                                (f"#{rec.best_hero_avg:.2f}", hc),
                            ])
                        else:
                            sub_rows.append([(f"适配 {rec.best_hero_short}", TEXT_PRIMARY)])
                else:
                    hero_segs = [("暂无样本", TEXT_PRIMARY)]
                    sub_rows.append([(f"{self.selected_comp.name}", TEXT_PRIMARY)])
            else:
                g_map = self.bundle.best_radiant_global if is_radiant else self.bundle.best_artifact_global
                rec = g_map.get(card.name)
                if rec is not None:
                    rt = placement_to_tier(rec.avg_placement)
                    rc = tier_color(rt)
                    hero_segs = [(rt, rc), ("  ", TEXT_PRIMARY), (f"#{rec.avg_placement:.2f}", rc)]
                    hero_is_numeric = True
                    sub_rows.append([(f"最优 {rec.comp_name}", TEXT_PRIMARY)])
                    if rec.best_hero_name and rec.best_hero_avg is not None:
                        ht = placement_to_tier(rec.best_hero_avg)
                        hc = tier_color(ht)
                        sub_rows.append([
                            (f"适配 {rec.best_hero_short} ", TEXT_PRIMARY),
                            (ht, hc),
                            (" ", TEXT_PRIMARY),
                            (f"#{rec.best_hero_avg:.2f}", hc),
                        ])
                else:
                    hero_segs = [("暂无达标样本", TEXT_PRIMARY)]

            hero_px = int(17.0 * scale)
            hero_h = 25.0 * scale
            sub_px = int(12.5 * scale)
            sub_h = 20.0 * scale
            pad_x = 5.0 * scale
            pad_y = 6.0 * scale
            box_h = pad_y * 2 + hero_h + len(sub_rows) * sub_h
            rect = self._compute_inner_card_anchor(card, w, h, box_w, box_h)

            f_hero = make_font(hero_px, QFont.Weight.Bold, numeric=hero_is_numeric)
            f_sub = make_font(sub_px, QFont.Weight.DemiBold)
            y_cursor = rect.top() + pad_y
            draw_rich_line(
                painter,
                QRectF(rect.left() + pad_x, y_cursor, box_w - pad_x * 2, hero_h),
                hero_segs,
                f_hero,
                shadow=True,
                center=True,
            )
            y_cursor += hero_h
            for segs in sub_rows:
                draw_rich_line(
                    painter,
                    QRectF(rect.left() + pad_x, y_cursor, box_w - pad_x * 2, sub_h),
                    segs,
                    f_sub,
                    shadow=True,
                    center=True,
                )
                y_cursor += sub_h
