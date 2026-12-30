from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtWidgets import QApplication

from src.config import SNAPSHOT_PATH, FilterConfig, is_radiant_hex
from src.data_client import download_icons, fetch_if_needed, fetch_latest_bundle
from src.recognizer import GameFrameRecognizer
from src.ui.drawer_window import CompDrawerWindow
from src.ui.icon_loader import IconCache
from src.ui.overlay_window import PassThroughOverlayWindow
from src.win32_utils import (
    WS_EX_LAYERED,
    WS_EX_TRANSPARENT,
    WindowRect,
    enable_per_monitor_dpi,
    get_window_ex_style,
    get_window_rect_physical,
)

OUT_DIR = BASE_DIR / "tests" / "artifacts"
OUT_DIR.mkdir(parents=True, exist_ok=True)
REAL_GAME_SHOT = Path(
    r"C:\Users\A\.gemini\antigravity\brain\7d3c53e2-9bb7-4547-a0e0-674a2a6ad27e\.user_uploaded\media_1798280356915_ea609dd8.jpg"
)


def _load_cn_font(size: int) -> ImageFont.FreeTypeFont:
    for p in [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
    ]:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def make_mock_hextech_frame(hex_names: list[str], stage_text: str = "3-2") -> np.ndarray:
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (18, 28, 38))
    dr = ImageDraw.Draw(img)

    for r in range(4):
        for c in range(7):
            x0 = 420 + c * 155
            y0 = 470 + r * 88
            col = (26, 42, 54) if (r + c) % 2 == 0 else (21, 35, 46)
            dr.rectangle([x0, y0, x0 + 145, y0 + 78], fill=col)

    dr.rounded_rectangle([690, 8, 1140, 56], radius=10, fill=(12, 20, 32), outline=(72, 118, 148), width=2)
    f_stage = _load_cn_font(28)
    dr.text((735, 16), f"阶段 {stage_text}", font=f_stage, fill=(240, 245, 250))
    dr.text((970, 16), "备战 24", font=f_stage, fill=(230, 200, 110))

    f_hdr = _load_cn_font(34)
    dr.text((835, 195), "选择强化符文", font=f_hdr, fill=(250, 232, 175))

    f_card_t = _load_cn_font(32)
    f_card_d = _load_cn_font(22)
    card_w, card_h = 370, 440
    xs = [310, 775, 1240]
    y0 = 265
    for idx, name in enumerate(hex_names[:3]):
        x0 = xs[idx]
        border = (245, 196, 80) if is_radiant_hex(name) else (80, 185, 235)
        dr.rounded_rectangle([x0, y0, x0 + card_w, y0 + card_h], radius=18, fill=(20, 32, 50), outline=border, width=4)
        dr.ellipse([x0 + 135, y0 + 38, x0 + 235, y0 + 138], fill=(38, 60, 88), outline=border, width=3)
        tb = dr.textbbox((0, 0), name, font=f_card_t)
        tw = tb[2] - tb[0]
        dr.text((x0 + (card_w - tw) / 2, y0 + 170), name, font=f_card_t, fill=(255, 255, 255))
        desc = "打开武器库，从 5 件\n光明武器中选择 1 件。" if is_radiant_hex(name) else "提供强大的经济或\n战斗属性加成效果。"
        dr.multiline_text((x0 + 55, y0 + 250), desc, font=f_card_d, fill=(195, 210, 225), spacing=10)
        dr.rounded_rectangle([x0 + 125, y0 + 370, x0 + 245, y0 + 412], radius=8, fill=(45, 62, 82))
        dr.text((x0 + 158, y0 + 378), "刷新", font=f_card_d, fill=(220, 230, 240))

    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def make_mock_artifact_frame(art_names: list[str], stage_text: str = "4-2") -> np.ndarray:
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (22, 20, 32))
    dr = ImageDraw.Draw(img)

    dr.rounded_rectangle([690, 8, 1140, 56], radius=10, fill=(18, 16, 28), outline=(145, 115, 185), width=2)
    f_stage = _load_cn_font(28)
    dr.text((735, 16), f"阶段 {stage_text}", font=f_stage, fill=(240, 245, 250))

    f_hdr = _load_cn_font(34)
    dr.text((815, 220), "选择一件神器装备", font=f_hdr, fill=(225, 200, 255))

    f_card_t = _load_cn_font(30)
    f_card_d = _load_cn_font(20)
    card_w, card_h = 300, 370
    gap = 48
    total_w = len(art_names[:4]) * card_w + (len(art_names[:4]) - 1) * gap
    start_x = (w - total_w) // 2
    y0 = 310
    for idx, name in enumerate(art_names[:4]):
        x0 = start_x + idx * (card_w + gap)
        dr.rounded_rectangle([x0, y0, x0 + card_w, y0 + card_h], radius=16, fill=(32, 28, 48), outline=(170, 130, 245), width=3)
        dr.rounded_rectangle([x0 + 100, y0 + 40, x0 + 200, y0 + 140], radius=14, fill=(58, 44, 88), outline=(210, 180, 255), width=2)
        tb = dr.textbbox((0, 0), name, font=f_card_t)
        tw = tb[2] - tb[0]
        dr.text((x0 + (card_w - tw) / 2, y0 + 175), name, font=f_card_t, fill=(255, 248, 255))
        dr.text((x0 + 62, y0 + 245), "奥恩神器 · 专属特效", font=f_card_d, fill=(205, 195, 225))

    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def _compose_widgets_on_bg(
    bg_path_or_bgr,
    widgets: list[tuple[object, QPoint]],
    out_path: Path,
    target_size: tuple[int, int] = (1920, 1080),
) -> None:
    tw, th = target_size
    if isinstance(bg_path_or_bgr, Path):
        bg = QImage(str(bg_path_or_bgr))
        if bg.isNull():
            raise RuntimeError(f"无法读取背景图: {bg_path_or_bgr}")
        bg = bg.scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    else:
        rgb = cv2.cvtColor(bg_path_or_bgr, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        bg = QImage(rgb.data, w, h, w * ch, QImage.Format.Format_RGB888).copy()

    canvas = QImage(tw, th, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(canvas)
    p.drawImage(0, 0, bg)
    for widget, pos in widgets:
        layer = QImage(widget.width(), widget.height(), QImage.Format.Format_ARGB32_Premultiplied)
        layer.fill(Qt.GlobalColor.transparent)
        widget.render(layer, QPoint(0, 0))
        p.drawImage(pos, layer)
    p.end()
    canvas.save(str(out_path))


def main() -> int:
    print("=== [1/4] 每日仅更新一次 + 版本变更检测验证 ===")
    cfg = FilterConfig()
    # 先确保快照带今日日期
    bundle = fetch_if_needed(cfg, force=False, on_progress=lambda m: print("  [SYNC1]", m))
    assert bundle.fetched_date == datetime.now().strftime("%Y-%m-%d"), "快照缺少今日日期！"
    print(f"  首次检查/拉取: ver={bundle.game_version} date={bundle.fetched_date} skipped={bundle.skipped_sync} elapsed={bundle.fetch_duration_sec:.2f}s")

    # 第二次调用：当日同版本应跳过全量拉取
    t0 = time.perf_counter()
    bundle2 = fetch_if_needed(cfg, force=False, on_progress=lambda m: print("  [SYNC2]", m))
    t2 = time.perf_counter() - t0
    assert bundle2.skipped_sync is True and bundle2.from_cache is True, "当日同版本未跳过全量更新！"
    assert t2 < 4.0, f"跳过更新耗时过长: {t2:.2f}s"
    print(f"  [PASS] 当日同版本跳过全量拉取: skipped={bundle2.skipped_sync} elapsed={t2:.2f}s")

    # 模拟线上版本号变更 -> 必须触发 fetch_latest_bundle
    with patch("src.data_client._parse_version_and_set", return_value=(bundle.set_id, "99.9z", 12345)):
        with patch("src.data_client.fetch_latest_bundle", return_value=bundle) as mock_fetch:
            fetch_if_needed(cfg, force=False)
            assert mock_fetch.call_count == 1, "版本变化时未触发更新！"
    print("  [PASS] 版本变更检测触发更新分支验证通过")

    # 模拟跨天 -> 必须触发 fetch_latest_bundle
    snap = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    snap_old_date = dict(snap, fetched_date="2020-01-01")
    with patch("src.data_client._load_snapshot", return_value=snap_old_date):
        with patch("src.data_client.fetch_latest_bundle", return_value=bundle) as mock_fetch:
            fetch_if_needed(cfg, force=False)
            assert mock_fetch.call_count == 1, "跨天时未触发更新！"
    print("  [PASS] 跨天触发更新分支验证通过")

    download_icons(bundle.icon_urls)
    target_comp = next((c for c in bundle.comps if c.name == "6护卫"), bundle.comps[0])

    print("\n=== [2/4] Win32 穿透位与右上角极简尺寸校验 ===")
    enable_per_monitor_dpi()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication([])

    icon_cache = IconCache()
    overlay = PassThroughOverlayWindow(icon_cache, exclude_from_capture=False)
    drawer = CompDrawerWindow(icon_cache, cfg, exclude_from_capture=False)
    mock_wr = WindowRect(x=0, y=0, width=1920, height=1080, hwnd=0, is_game_window=False)

    overlay.set_bundle(bundle)
    overlay.set_selected_comp(target_comp)
    overlay.set_status(f"{bundle.game_version} 今日已最新", ttl_sec=None)
    overlay.sync_to_rect(mock_wr)

    drawer.set_bundle(bundle)
    drawer.selected_comp_id = target_comp.comp_id
    drawer._rebuild_rows()
    drawer.expanded_changed.connect(overlay.set_drawer_expanded)
    drawer.sync_to_rect(mock_wr)
    for _ in range(4):
        app.processEvents()

    ex_style = get_window_ex_style(int(overlay.winId()))
    assert (ex_style & WS_EX_TRANSPARENT) and (ex_style & WS_EX_LAYERED), "悬浮层缺少穿透位！"
    print(f"  [PASS] PassThroughOverlayWindow ex_style={hex(ex_style)}")
    print(f"  CompDrawerWindow 收起态尺寸: {drawer.width()}x{drawer.height()} (期望 58x28)")
    assert drawer.width() == 58 and drawer.height() == 28, f"收起态尺寸异常: {drawer.width()}x{drawer.height()}"

    # 关键实证：用 Win32 GetWindowRect 读回经过 show() + _rebuild_rows() 后的真实屏幕物理坐标！
    col_l, col_t, col_r, col_b = get_window_rect_physical(int(drawer.winId()))
    print(f"  CompDrawerWindow 收起态真实 Win32 坐标: ({col_l}, {col_t}) -> ({col_r}, {col_b})")
    assert col_l >= 1920 * 0.80 and col_t <= 1080 * 0.05, f"收起按钮不在右上角！真实坐标: {(col_l, col_t, col_r, col_b)}"
    assert col_r <= 1920 * 0.90, f"收起按钮侵入了游戏阵容按钮！right={col_r}"

    print("\n=== [3/4] 真实游戏截图右上角布局渲染（使用真实 Win32 坐标） ===")
    # 截图 E: 游戏实景 + 8棋子常驻选定阵容(比列表更大) + 收起按钮
    btn_pos = QPoint(col_l, col_t)
    path_e = OUT_DIR / "verify_E_ingame_pinned.png"
    _compose_widgets_on_bg(
        REAL_GAME_SHOT,
        [(overlay, QPoint(0, 0)), (drawer, btn_pos)],
        path_e,
    )
    print(f"  [PASS] 已生成截图 E (实景8棋子常驻+收起): {path_e}")

    # 截图 E2: 10棋子常驻选定阵容（验证自动下移避开阶段栏且不重叠）
    comp10 = next((c for c in bundle.comps if len(c.heroes) >= 10), target_comp)
    overlay.set_selected_comp(comp10)
    overlay.set_status("", ttl_sec=None)
    app.processEvents()
    bar10 = overlay._compute_pinned_bar_rect(1920.0, 1080.0, comp10)
    print(f"  10棋子({comp10.name}) 常驻条真实矩形: x={bar10.left():.0f}..{bar10.right():.0f}, y={bar10.top():.0f}..{bar10.bottom():.0f}")
    path_e2 = OUT_DIR / "verify_E2_ingame_pinned_10heroes.png"
    _compose_widgets_on_bg(
        REAL_GAME_SHOT,
        [(overlay, QPoint(0, 0)), (drawer, btn_pos)],
        path_e2,
    )
    print(f"  [PASS] 已生成截图 E2 (实景10棋子常驻): {path_e2}")

    # 恢复 6护卫 并展开抽屉（应自动隐藏常驻条避免重叠）
    overlay.set_selected_comp(target_comp)
    drawer.expand()
    for _ in range(4):
        app.processEvents()
    exp_l, exp_t, exp_r, exp_b = get_window_rect_physical(int(drawer.winId()))
    print(f"  CompDrawerWindow 展开态真实 Win32 坐标: ({exp_l}, {exp_t}) -> ({exp_r}, {exp_b})")
    assert exp_r <= 1920 * 0.90 and exp_t >= 1080 * 0.05, f"展开面板位置异常: {(exp_l, exp_t, exp_r, exp_b)}"
    assert overlay.drawer_expanded is True, "展开抽屉时未通知 overlay 隐藏常驻条！"
    drawer_pos = QPoint(exp_l, exp_t)
    path_d = OUT_DIR / "verify_D_ingame_drawer.png"
    _compose_widgets_on_bg(
        REAL_GAME_SHOT,
        [(overlay, QPoint(0, 0)), (drawer, drawer_pos)],
        path_d,
    )
    print(f"  [PASS] 已生成截图 D (实景右上角展开列表): {path_d} ({drawer.width()}x{drawer.height()} @ {exp_l},{exp_t})")

    drawer.collapse()
    app.processEvents()

    # 校验海克斯本身全服排名已解析
    print(f"  [GLOBAL HEX] total={len(bundle.global_hex_all)} | 3-2={len(bundle.global_hex_by_stage.get('3-2', {}))}")
    assert len(bundle.global_hex_all) >= 280, f"海克斯全服排名数量异常: {len(bundle.global_hex_all)}"
    for hn in ("炽天使之拥", "光明圣物", "冲进舞池"):
        gh = bundle.get_global_hex(hn, "3-2")
        assert gh is not None, f"缺少海克斯本身排名: {hn}"
        print(f"    - {hn} (3-2 本身): #{gh.avg_placement:.2f} / 前四 {gh.top4_rate:.0f}% / {gh.sample_count}局")

    print("\n=== [4/4] DXGI + DirectML + 纯像素门控基准 + 左侧羁绊零误识 ===")
    import onnxruntime as ort
    from src.capture import NO_NEW_FRAME, FastScreenCapturer
    print(f"  [ORT] providers={ort.get_available_providers()}")
    assert "DmlExecutionProvider" in ort.get_available_providers(), "缺少 DmlExecutionProvider！"

    cap = FastScreenCapturer()
    _ = cap.backend  # 预热初始化，单独测稳态单次抓帧耗时
    _ = cap.grab_roi(mock_wr, 0.17, 0.20, 0.84, 0.72)
    t_cap = time.perf_counter()
    test_grab = cap.grab_roi(mock_wr, 0.17, 0.20, 0.84, 0.72)
    cap_ms = (time.perf_counter() - t_cap) * 1000.0
    print(f"  [CAPTURE] backend={cap.backend} warm_grab_ms={cap_ms:.2f}ms got={'NO_NEW_FRAME' if test_grab is NO_NEW_FRAME else type(test_grab).__name__}")
    cap.close()

    recognizer = GameFrameRecognizer(bundle.all_hex_names, bundle.all_artifact_names, bundle.all_radiant_names)

    # 4a) 极亮白棋盘皮肤 + 3 张不透明深色海克斯卡片 -> 必须放行！
    bright_bg = np.full((561, 1286), 230, dtype=np.uint8)
    for cx1, cx2 in ((0.08, 0.24), (0.42, 0.58), (0.76, 0.92)):
        bright_bg[int(561 * 0.42):int(561 * 0.92), int(1286 * cx1):int(1286 * cx2)] = 35
    from src.recognizer import looks_like_selection_modal
    assert looks_like_selection_modal(bright_bg) is True, "极亮棋盘皮肤下 3 张海克斯卡片未被放行！"
    print("  [PASS] 极亮白棋盘皮肤(luma=230)下 3 张深色海克斯卡片 100% 放行！")

    # 4b) 真实冰雪棋盘（左侧叠入同名羁绊 心之钢/五杀摇滚）100 帧压测：必须 100% 由纯像素门控拦截，0 次唤醒 OCR！
    real_bgr = cv2.imread(str(REAL_GAME_SHOT))
    assert real_bgr is not None
    trait_pil = Image.fromarray(cv2.cvtColor(real_bgr, cv2.COLOR_BGR2RGB))
    tdr = ImageDraw.Draw(trait_pil)
    tf = _load_cn_font(26)
    tdr.text((135, 195), "心之钢", font=tf, fill=(255, 255, 255))
    tdr.text((135, 255), "五杀摇滚", font=tf, fill=(255, 255, 255))
    trait_bgr = cv2.cvtColor(np.array(trait_pil), cv2.COLOR_RGB2BGR)

    h0, w0 = trait_bgr.shape[:2]
    trait_roi = trait_bgr[int(h0 * 0.20):int(h0 * 0.72), int(w0 * 0.17):int(w0 * 0.84)]
    t_gate = time.perf_counter()
    for _ in range(100):
        st = recognizer.analyze_roi(trait_roi, stage_bgr=None, force=True)
        assert st.mode == "IDLE" and not st.cards
    avg_gate_ms = (time.perf_counter() - t_gate) * 1000.0 / 100.0
    print(f"  [PIXEL GATE] 真实棋盘 100 帧强制检测: ocr_calls={recognizer.ocr_call_count}, pixel_skipped={recognizer.pixel_gate_skipped_count}, avg={avg_gate_ms:.3f}ms/帧")
    assert recognizer.ocr_call_count == 0, f"纯像素门控漏放了 {recognizer.ocr_call_count} 次非弹窗棋盘！"
    assert avg_gate_ms < 2.0, f"纯像素门控耗时过高: {avg_gate_ms:.3f}ms"

    # 4b) DirectML 弹窗识别实测（海克斯三选一 & 神器四选一）
    hex_frame = make_mock_hextech_frame(["炽天使之拥", "光明圣物", "冲进舞池"], stage_text="3-2")
    t_hex = time.perf_counter()
    hex_state = recognizer.analyze_frame(hex_frame, force=True)
    hex_ms = (time.perf_counter() - t_hex) * 1000.0
    print(f"  [DML HEX] provider={recognizer.execution_provider} mode={hex_state.mode} stage={hex_state.stage} latency={hex_ms:.1f}ms")
    assert hex_state.mode == "HEXTECH" and hex_state.stage == "3-2"
    overlay.set_recognition_state(hex_state)
    overlay.set_status(f"{bundle.game_version} 今日已最新", ttl_sec=None)
    app.processEvents()
    path_b = OUT_DIR / "verify_B_hextech_overlay.png"
    _compose_widgets_on_bg(hex_frame, [(overlay, QPoint(0, 0))], path_b)

    art_frame = make_mock_artifact_frame(["魔蕴", "永恒契约", "枯萎珠宝", "飞升护符"], stage_text="4-2")
    t_art = time.perf_counter()
    art_state = recognizer.analyze_frame(art_frame, force=True)
    art_ms = (time.perf_counter() - t_art) * 1000.0
    print(f"  [DML ART] provider={recognizer.execution_provider} mode={art_state.mode} stage={art_state.stage} latency={art_ms:.1f}ms cards={[c.name for c in art_state.cards]}")
    assert art_state.mode == "ARTIFACT" and art_state.stage == "4-2"
    assert {c.name for c in art_state.cards} == {"魔蕴", "永恒契约", "枯萎珠宝", "飞升护符"}
    overlay.set_recognition_state(art_state)
    app.processEvents()
    path_c = OUT_DIR / "verify_C_artifact_overlay.png"
    _compose_widgets_on_bg(art_frame, [(overlay, QPoint(0, 0))], path_c)

    drawer.close()
    overlay.close()
    print("\n=== ALL VERIFICATIONS PASSED ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
