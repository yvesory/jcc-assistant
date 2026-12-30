from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QGuiApplication, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from src.capture import NO_NEW_FRAME, FastScreenCapturer
from src.config import APP_AUTHOR, APP_NAME, APP_VERSION, FilterConfig
from src.data_client import download_icons, fetch_if_needed, rebuild_bundle_from_snapshot
from src.icon_gen import ensure_app_icon
from src.logger import get_logger, install_exception_hooks
from src.models import CompDetail, DataBundle
from src.recognizer import POPUP_ROI, STAGE_ROI, GameFrameRecognizer
from src.ui.drawer_window import AboutDialog, CompDrawerWindow
from src.ui.icon_loader import IconCache
from src.ui.overlay_window import PassThroughOverlayWindow
from src.ui.theme import ui_font_family
from src.win32_utils import (
    MOD_CONTROL,
    MOD_NOREPEAT,
    VK_F8,
    VK_F9,
    WM_HOTKEY,
    acquire_single_instance_mutex,
    enable_per_monitor_dpi,
    get_autostart_enabled,
    get_target_rect,
    is_game_foreground,
    is_left_mouse_down,
    lower_current_thread_priority,
    register_global_hotkey,
    release_mutex,
    set_autostart_enabled,
    unregister_global_hotkey,
)

IPC_SERVER_NAME = "JCC_Overlay_Assistant_IPC_v1"
HOTKEY_ID_TOGGLE = 1001
HOTKEY_ID_SCAN = 1002


class AppSignals(QObject):
    bundle_ready = Signal(object)
    sync_status = Signal(str, float)
    icons_updated = Signal()
    recognition_updated = Signal(object)
    tray_error = Signal(str)
    hotkey_pressed = Signal()
    scan_hotkey_pressed = Signal()


def _build_fallback_tray_icon() -> QIcon:
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(4, 4, size - 8, size - 8), 14, 14)
    p.fillPath(path, QColor(20, 20, 20, 240))
    p.setPen(QColor(235, 235, 235))
    p.drawPath(path)
    p.setFont(QFont("Microsoft YaHei UI", 28, QFont.Weight.Bold))
    p.setPen(QColor(245, 245, 245))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "铲")
    p.end()
    return QIcon(pm)


def _load_app_icon() -> QIcon:
    try:
        ico_path = ensure_app_icon()
        if ico_path.exists():
            icon = QIcon(str(ico_path))
            if not icon.isNull():
                return icon
    except Exception:
        pass
    return _build_fallback_tray_icon()


def _build_autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    run_py = Path(__file__).resolve()
    pythonw = shutil.which("pythonw")
    if pythonw:
        return f'"{pythonw}" "{run_py}"'
    return f'"{sys.executable}" "{run_py}"'


def _notify_existing_instance(server_name: str = IPC_SERVER_NAME, timeout_ms: int = 800) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(server_name)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(b"WAKE\n")
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return True


class HotkeyEventFilter(QAbstractNativeEventFilter):
    """监听 Win32 WM_HOTKEY（支持多热键 ID，无键盘钩子，安全稳定）。"""

    def __init__(self, handlers: dict) -> None:
        super().__init__()
        self.handlers = handlers

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if msg.message == WM_HOTKEY:
                    fn = self.handlers.get(int(msg.wParam))
                    if fn is not None:
                        fn()
                        return True, 0
            except Exception:
                pass
        return False, 0


class JccAssistantApp:
    def __init__(
        self,
        exclude_from_capture: bool = True,
        ipc_server_name: str = IPC_SERVER_NAME,
        enable_hotkey: bool = True,
    ) -> None:
        self.logger = get_logger()
        self.cfg = FilterConfig.load()
        self.icon_cache = IconCache()
        self.signals = AppSignals()
        self.bundle: Optional[DataBundle] = None
        self.recognizer = GameFrameRecognizer()
        self._stop_event = threading.Event()
        self._sync_running = False
        self._in_tray = False
        self._hidden_by_game_guard = False
        self._latest_rect = get_target_rect()
        self._ipc_server_name = ipc_server_name
        self._ipc_server: Optional[QLocalServer] = None
        self._mutex_handle: int = 0
        self._enable_hotkey = enable_hotkey
        self._hotkey_registered = False
        self._hotkey_label = "未注册"
        self._scan_hotkey_registered = False
        self._scan_hotkey_label = "未注册"
        self._hotkey_filter: Optional[HotkeyEventFilter] = None
        self._manual_scan_event = threading.Event()
        self._manual_scan_busy = False

        self.app_icon = _load_app_icon()
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.setWindowIcon(self.app_icon)

        self.overlay = PassThroughOverlayWindow(self.icon_cache, exclude_from_capture=exclude_from_capture)
        self.drawer = CompDrawerWindow(self.icon_cache, self.cfg, exclude_from_capture=exclude_from_capture)

        self.signals.bundle_ready.connect(self._on_bundle_ready)
        self.signals.sync_status.connect(self._on_sync_status)
        self.signals.icons_updated.connect(self._on_icons_updated)
        self.signals.recognition_updated.connect(self.overlay.set_recognition_state)
        self.signals.tray_error.connect(self._on_tray_error)
        self.signals.hotkey_pressed.connect(self.toggle_tray_visibility)
        self.signals.scan_hotkey_pressed.connect(self.trigger_manual_scan)

        self.drawer.comp_selected.connect(self._on_comp_selected)
        self.drawer.expanded_changed.connect(self.overlay.set_drawer_expanded)
        self.drawer.manual_scan_requested.connect(self.trigger_manual_scan)
        self.drawer.refresh_requested.connect(lambda: self.start_sync(force=True))
        self.drawer.config_changed.connect(self._on_config_changed)
        self.drawer.minimize_to_tray_requested.connect(self.minimize_to_tray)
        self.drawer.quit_requested.connect(self.quit)

        # 右下角系统托盘图标与菜单
        self.tray_icon = QSystemTrayIcon(self.app_icon)
        self.tray_icon.setToolTip(f"{APP_NAME} v{APP_VERSION} · by {APP_AUTHOR}")
        self.tray_menu = QMenu()
        ff = ui_font_family()
        self.tray_menu.setStyleSheet(f"""
            QMenu {{
                background: #141416;
                color: #FAFAFA;
                border: 1px solid rgba(255, 255, 255, 36);
                border-radius: 6px;
                padding: 4px;
                font-family: '{ff}';
                font-size: 12px;
            }}
            QMenu::item {{
                padding: 6px 22px 6px 24px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background: rgba(255, 255, 255, 22);
                color: #FFFFFF;
            }}
            QMenu::separator {{
                height: 1px;
                background: rgba(255, 255, 255, 18);
                margin: 4px 8px;
            }}
        """)
        self.act_restore = QAction("显示/隐藏", self.tray_menu)
        self.act_restore.triggered.connect(self.toggle_tray_visibility)
        self.tray_menu.addAction(self.act_restore)

        self.tray_menu.addSeparator()

        self.act_only_game = QAction("仅游戏运行时显示", self.tray_menu)
        self.act_only_game.setCheckable(True)
        self.act_only_game.setChecked(self.cfg.only_show_when_game_running)
        self.act_only_game.toggled.connect(self._on_only_game_toggled)
        self.tray_menu.addAction(self.act_only_game)

        self.act_autostart = QAction("开机自启", self.tray_menu)
        self.act_autostart.setCheckable(True)
        self.act_autostart.setChecked(get_autostart_enabled())
        self.act_autostart.toggled.connect(self._on_autostart_toggled)
        self.tray_menu.addAction(self.act_autostart)

        self.tray_menu.addSeparator()

        act_about = QAction(f"关于 {APP_NAME}", self.tray_menu)
        act_about.triggered.connect(self._show_about_dialog)
        self.tray_menu.addAction(act_about)

        act_quit = QAction("彻底退出", self.tray_menu)
        act_quit.triggered.connect(self.quit)
        self.tray_menu.addAction(act_quit)

        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)

        # 500ms 窗口位置追踪定时器（低开销，配合 Win32 hwnd 缓存）
        self.track_timer = QTimer()
        self.track_timer.setInterval(500)
        self.track_timer.timeout.connect(self._tick_window_track)

        self._ocr_thread: Optional[threading.Thread] = None

    def set_mutex_handle(self, handle: int) -> None:
        self._mutex_handle = handle

    def _start_ipc_server(self) -> None:
        QLocalServer.removeServer(self._ipc_server_name)
        server = QLocalServer()
        if server.listen(self._ipc_server_name):
            server.newConnection.connect(self._on_ipc_connection)
            self._ipc_server = server
            self.logger.info("IPC 单实例服务已启动: %s", self._ipc_server_name)
        else:
            self.logger.warning("IPC 服务启动失败: %s", server.errorString())

    def _on_ipc_connection(self) -> None:
        if self._ipc_server is None:
            return
        woke = False
        while self._ipc_server.hasPendingConnections():
            sock = self._ipc_server.nextPendingConnection()
            if sock is None:
                continue
            sock.waitForReadyRead(100)
            sock.readAll()
            sock.disconnectFromServer()
            sock.deleteLater()
            woke = True
        if woke:
            self.logger.info("收到重复启动唤醒信号，恢复显示")
            self.restore_from_tray()

    def _register_hotkey(self) -> None:
        if not self._enable_hotkey:
            return
        handlers = {}
        if register_global_hotkey(HOTKEY_ID_TOGGLE, MOD_NOREPEAT, VK_F9):
            self._hotkey_registered = True
            self._hotkey_label = "F9"
            handlers[HOTKEY_ID_TOGGLE] = lambda: self.signals.hotkey_pressed.emit()
        elif register_global_hotkey(HOTKEY_ID_TOGGLE, MOD_NOREPEAT | MOD_CONTROL, VK_F9):
            self._hotkey_registered = True
            self._hotkey_label = "Ctrl+F9"
            handlers[HOTKEY_ID_TOGGLE] = lambda: self.signals.hotkey_pressed.emit()
        else:
            self._hotkey_registered = False
            self._hotkey_label = "被占用"
            self.logger.warning("全局快捷键 F9 与 Ctrl+F9 均注册失败")

        if register_global_hotkey(HOTKEY_ID_SCAN, MOD_NOREPEAT, VK_F8):
            self._scan_hotkey_registered = True
            self._scan_hotkey_label = "F8"
            handlers[HOTKEY_ID_SCAN] = lambda: self.signals.scan_hotkey_pressed.emit()
        elif register_global_hotkey(HOTKEY_ID_SCAN, MOD_NOREPEAT | MOD_CONTROL, VK_F8):
            self._scan_hotkey_registered = True
            self._scan_hotkey_label = "Ctrl+F8"
            handlers[HOTKEY_ID_SCAN] = lambda: self.signals.scan_hotkey_pressed.emit()
        else:
            self._scan_hotkey_registered = False
            self._scan_hotkey_label = "未注册"
            self.logger.warning("全局快捷键 F8 与 Ctrl+F8 均注册失败")

        if handlers:
            self._hotkey_filter = HotkeyEventFilter(handlers)
            app_inst = QApplication.instance()
            if app_inst is not None:
                app_inst.installNativeEventFilter(self._hotkey_filter)
        if self._hotkey_registered:
            self.act_restore.setText(f"显示/隐藏 ({self._hotkey_label})")
            self.tray_icon.setToolTip(f"{APP_NAME} v{APP_VERSION} · by {APP_AUTHOR} ({self._hotkey_label} / {self._scan_hotkey_label})")
            self.logger.info("全局快捷键已注册: 显隐=%s, 手动识别=%s", self._hotkey_label, self._scan_hotkey_label)
        if self._scan_hotkey_registered:
            self.drawer.scan_btn.setToolTip(f"手动识别海克斯/神器 ({self._scan_hotkey_label})")

    def _show_about_dialog(self) -> None:
        dlg = AboutDialog(None)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            center = screen.availableGeometry().center()
            dlg.move(center.x() - dlg.width() // 2, center.y() - dlg.height() // 2)
        dlg.exec()

    def start(self) -> None:
        self.logger.info("%s v%s (by %s) 启动", APP_NAME, APP_VERSION, APP_AUTHOR)
        install_exception_hooks(on_error=lambda msg: self.signals.tray_error.emit(msg))
        self._start_ipc_server()
        self._register_hotkey()

        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon.show()

        self._latest_rect = get_target_rect()
        self._apply_visibility_state(self._latest_rect)
        self.track_timer.start()

        # 每日仅更新一次，或检测到版本变化时自动更新
        self.start_sync()

        # 启动后台 OCR 识别线程
        self._ocr_thread = threading.Thread(target=self._ocr_loop, name="ocr_worker", daemon=True)
        self._ocr_thread.start()

    def _on_tray_error(self, msg: str) -> None:
        short = msg if len(msg) <= 100 else msg[:97] + "..."
        if self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                "金铲铲助手发生异常",
                f"{short}\n详情已写入 logs/app.log",
                QSystemTrayIcon.MessageIcon.Warning,
                4000,
            )

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_tray_visibility()

    def toggle_tray_visibility(self) -> None:
        if self._in_tray:
            self.restore_from_tray()
        else:
            self.minimize_to_tray()

    def minimize_to_tray(self) -> None:
        self._in_tray = True
        self.drawer.collapse()
        self.drawer.hide()
        self.overlay.hide()

    def restore_from_tray(self) -> None:
        self._in_tray = False
        wr = get_target_rect()
        self._latest_rect = wr
        if self.cfg.only_show_when_game_running and not wr.is_game_window:
            self._hidden_by_game_guard = True
            self.drawer.hide()
            self.overlay.hide()
            if self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    "金铲铲助手",
                    "当前未检测到游戏窗口（已开启“仅游戏运行时显示”）。",
                    QSystemTrayIcon.MessageIcon.NoIcon,
                    2200,
                )
        else:
            self._hidden_by_game_guard = False
            self.overlay.sync_to_rect(wr)
            self.drawer.sync_to_rect(wr)
        if not self.track_timer.isActive():
            self.track_timer.start()

    def _apply_visibility_state(self, wr) -> None:
        if self._in_tray:
            self.overlay.hide()
            self.drawer.hide()
            return
        if self.cfg.only_show_when_game_running and not wr.is_game_window:
            self._hidden_by_game_guard = True
            self.overlay.hide()
            self.drawer.hide()
            return
        self._hidden_by_game_guard = False
        self.overlay.sync_to_rect(wr)
        self.drawer.sync_to_rect(wr)

    def _tick_window_track(self) -> None:
        wr = get_target_rect()
        self._latest_rect = wr
        if self._in_tray:
            return
        self._apply_visibility_state(wr)

    def _on_only_game_toggled(self, checked: bool) -> None:
        self.cfg.only_show_when_game_running = checked
        self.cfg.save()
        self._latest_rect = get_target_rect()
        self._apply_visibility_state(self._latest_rect)

    def _on_autostart_toggled(self, checked: bool) -> None:
        cmd = _build_autostart_command() if checked else ""
        ok = set_autostart_enabled(checked, cmd)
        if not ok:
            self.logger.warning("设置开机自启失败: checked=%s", checked)
            self.act_autostart.blockSignals(True)
            self.act_autostart.setChecked(get_autostart_enabled())
            self.act_autostart.blockSignals(False)

    def start_sync(self, force: bool = False) -> None:
        if self._sync_running:
            return
        self._sync_running = True
        self.signals.sync_status.emit("正在同步..." if force else "检查版本更新...", 0.0)

        def _worker() -> None:
            try:
                bundle = fetch_if_needed(
                    self.cfg,
                    force=force,
                    on_progress=lambda msg: self.signals.sync_status.emit(msg, 0.0),
                    allow_cache_fallback=True,
                )
                self.signals.bundle_ready.emit(bundle)
                dl = download_icons(bundle.icon_urls)
                if dl > 0:
                    self.signals.icons_updated.emit()
                if bundle.skipped_sync:
                    tip = f"{bundle.game_version} 今日已最新"
                elif bundle.from_cache:
                    tip = f"离线缓存 {bundle.game_version}"
                else:
                    tip = f"已更新 {bundle.game_version}（{bundle.fetch_duration_sec:.1f}s）"
                self.logger.info("同步完成: %s", tip)
                self.signals.sync_status.emit(tip, 2.5)
            except Exception as exc:
                self.logger.exception("同步失败")
                self.signals.sync_status.emit(f"同步失败: {exc}", 5.0)
            finally:
                self._sync_running = False

        threading.Thread(target=_worker, name="sync_worker", daemon=True).start()

    def _on_bundle_ready(self, bundle: DataBundle) -> None:
        self.bundle = bundle
        self.recognizer.update_dictionaries(
            bundle.all_hex_names,
            bundle.all_artifact_names,
            bundle.all_radiant_names,
        )
        self.overlay.set_bundle(bundle)
        self.drawer.set_bundle(bundle)

    def _on_icons_updated(self) -> None:
        self.drawer.refresh_icons()
        self.overlay.update()

    def _on_sync_status(self, text: str, ttl: float) -> None:
        self.overlay.set_status(text, ttl if ttl > 0 else None)

    def _on_comp_selected(self, comp: Optional[CompDetail]) -> None:
        self.overlay.set_selected_comp(comp)

    def _on_config_changed(self, new_cfg: FilterConfig) -> None:
        self.cfg = new_cfg
        rebuilt = rebuild_bundle_from_snapshot(new_cfg)
        if rebuilt is not None:
            self._on_bundle_ready(rebuilt)
            self.signals.sync_status.emit("已按新门槛重新计算 Top 10", 2.5)
        else:
            self.start_sync(force=True)

    def trigger_manual_scan(self) -> None:
        """用户点击「识」按钮或按下 F8 时触发：无视像素门控与前台限制，立即抓帧识别一次。"""
        if self.bundle is None:
            self.signals.sync_status.emit("数据尚未就绪", 1.8)
            return
        self._manual_scan_event.set()
        self.signals.sync_status.emit("正在识别...", 0.0)

    def _ocr_loop(self) -> None:
        """仿 ARAMKit 的极低开销后台监控循环：
        前台门控 + DXGI 抓帧 + 无死锁状态机 + 皮肤无关像素预筛 + 左键选卡清屏 + 手动识别支持。
        """
        lower_current_thread_priority()
        capturer = FastScreenCapturer()
        last_mode = "IDLE"
        prev_lbtn = False
        recheck_after_click = False

        try:
            while not self._stop_event.is_set():
                # 0. 手动识别请求优先响应（无视像素门控与前台限制）
                manual_req = self._manual_scan_event.is_set()
                if manual_req:
                    self._manual_scan_event.clear()
                    wr = get_target_rect()
                    self._latest_rect = wr
                    if self.bundle is not None and not wr.is_minimized:
                        try:
                            popup_roi = capturer.grab_roi(wr, *POPUP_ROI)
                            if popup_roi is NO_NEW_FRAME:
                                # DXGI 无新帧时用局部 mss 兜底抓当前静态画面
                                from src.win32_utils import capture_roi_mss
                                popup_roi = capture_roi_mss(wr, *POPUP_ROI)
                            sr = capturer.grab_roi(wr, *STAGE_ROI)
                            if sr is NO_NEW_FRAME:
                                from src.win32_utils import capture_roi_mss
                                sr = capture_roi_mss(wr, *STAGE_ROI)
                            stage_roi = sr if (sr is not None and sr is not NO_NEW_FRAME) else None
                            if popup_roi is not None and popup_roi is not NO_NEW_FRAME:
                                state = self.recognizer.analyze_roi(
                                    popup_roi,
                                    stage_bgr=stage_roi,
                                    force=True,
                                    bypass_pixel_gate=True,
                                    roi_norm=POPUP_ROI,
                                )
                                last_mode = state.mode
                                self.signals.recognition_updated.emit(state)
                                if state.mode == "IDLE":
                                    self.signals.sync_status.emit("未检测到海克斯/神器弹窗", 1.8)
                                else:
                                    self.signals.sync_status.emit(f"已识别 {len(state.cards)} 张卡片", 1.5)
                            else:
                                self.signals.sync_status.emit("抓帧失败，请确认游戏未最小化", 2.0)
                        except Exception:
                            self.logger.exception("手动识别异常")
                            self.signals.sync_status.emit("手动识别出错", 2.0)
                    time.sleep(0.15)
                    continue

                wr = self._latest_rect
                # 1. 托盘 / 非游戏 / 最小化 / 游戏不在前台时彻底休眠（0% 抓帧与推理占用）
                if (
                    self._in_tray
                    or self._hidden_by_game_guard
                    or self.bundle is None
                    or wr.is_minimized
                    or not wr.is_game_window
                    or not is_game_foreground(wr.hwnd)
                ):
                    prev_lbtn = False
                    self._manual_scan_event.wait(0.85)
                    continue

                # 2. 若当前正在显示弹窗字幕，监听玩家左键点击选卡（无钩子轻量查询）
                force_recheck = False
                if last_mode != "IDLE":
                    cur_lbtn = is_left_mouse_down()
                    if prev_lbtn and not cur_lbtn:
                        recheck_after_click = True
                        time.sleep(0.35)
                    prev_lbtn = cur_lbtn
                    if recheck_after_click:
                        force_recheck = True
                        recheck_after_click = False
                else:
                    prev_lbtn = False

                try:
                    popup_roi = capturer.grab_roi(wr, *POPUP_ROI)
                    if popup_roi is NO_NEW_FRAME and not force_recheck:
                        self._manual_scan_event.wait(0.45 if last_mode != "IDLE" else 0.85)
                        continue
                    if popup_roi is not None and popup_roi is not NO_NEW_FRAME:
                        stage_roi = None
                        if (last_mode == "IDLE") or force_recheck or self.recognizer.should_check_stage(12.0):
                            sr = capturer.grab_roi(wr, *STAGE_ROI)
                            if sr is not None and sr is not NO_NEW_FRAME:
                                stage_roi = sr
                        state = self.recognizer.analyze_roi(
                            popup_roi,
                            stage_bgr=stage_roi,
                            force=force_recheck,
                            roi_norm=POPUP_ROI,
                        )
                        if state.mode != last_mode or state.cards != self.overlay.rec_state.cards:
                            self.signals.recognition_updated.emit(state)
                        last_mode = state.mode
                except Exception:
                    self.logger.exception("低开销监控循环异常")

                self._manual_scan_event.wait(0.45 if last_mode != "IDLE" else 0.85)
        finally:
            capturer.close()

    def cleanup(self) -> None:
        self._stop_event.set()
        self._manual_scan_event.set()
        self.track_timer.stop()
        if self._hotkey_registered:
            unregister_global_hotkey(HOTKEY_ID_TOGGLE)
            self._hotkey_registered = False
        if self._scan_hotkey_registered:
            unregister_global_hotkey(HOTKEY_ID_SCAN)
            self._scan_hotkey_registered = False
        if self._hotkey_filter is not None:
            app_inst = QApplication.instance()
            if app_inst is not None:
                app_inst.removeNativeEventFilter(self._hotkey_filter)
            self._hotkey_filter = None
        if self._ipc_server is not None:
            self._ipc_server.close()
            QLocalServer.removeServer(self._ipc_server_name)
            self._ipc_server = None
        release_mutex(self._mutex_handle)
        self._mutex_handle = 0
        self.tray_icon.hide()
        self.overlay.close()
        self.drawer.close()

    def quit(self) -> None:
        self.logger.info("金铲铲助手彻底退出")
        self.cleanup()
        QApplication.quit()


def main() -> int:
    enable_per_monitor_dpi()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    # 双保险单实例锁：防止重复打开，若已运行则唤醒已有实例
    mutex_handle, is_primary = acquire_single_instance_mutex()
    if not is_primary:
        _notify_existing_instance()
        release_mutex(mutex_handle)
        return 0

    assistant = JccAssistantApp(exclude_from_capture=True)
    assistant.set_mutex_handle(mutex_handle)
    assistant.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
