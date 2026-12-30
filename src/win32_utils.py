from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import mss
import numpy as np

from src.config import TARGET_PROCESS_NAME, TARGET_WINDOW_CLASS

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

PW_RENDERFULLCONTENT = 0x00000002
DIB_RGB_COLORS = 0
BI_RGB = 0

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class POINT(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_long),
        ("y", ctypes.c_long),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


@dataclass
class WindowRect:
    x: int
    y: int
    width: int
    height: int
    hwnd: int = 0
    is_game_window: bool = False
    is_minimized: bool = False


def enable_per_monitor_dpi() -> None:
    """在创建 QApplication 前尝试开启 Per-Monitor DPI v2 感知。"""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _get_process_image_name(hwnd: int) -> str:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        kernel32.CloseHandle(handle)
    return ""


def _get_window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def find_game_window() -> int:
    """查找金铲铲电脑端主窗口句柄（jkchess_hd / UnityWndClass）。"""
    found_hwnd = 0
    fallback_hwnd = 0

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd, lparam):
        nonlocal found_hwnd, fallback_hwnd
        if not user32.IsWindowVisible(hwnd):
            return True
        cls = _get_window_class(hwnd)
        title = _get_window_title(hwnd)
        if cls == TARGET_WINDOW_CLASS and TARGET_PROCESS_NAME.lower() in title.lower():
            found_hwnd = int(hwnd)
            return False
        if cls == TARGET_WINDOW_CLASS:
            img = _get_process_image_name(hwnd)
            if TARGET_PROCESS_NAME.lower() in img.lower():
                found_hwnd = int(hwnd)
                return False
        if TARGET_PROCESS_NAME.lower() in title.lower() and "antigravity" not in title.lower():
            img = _get_process_image_name(hwnd)
            if TARGET_PROCESS_NAME.lower() in img.lower():
                fallback_hwnd = int(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    return found_hwnd or fallback_hwnd


def get_client_rect_screen(hwnd: int) -> Optional[WindowRect]:
    """返回指定窗口客户区在屏幕上的物理像素坐标。"""
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    if user32.IsIconic(hwnd):
        return WindowRect(0, 0, 0, 0, hwnd=hwnd, is_game_window=True, is_minimized=True)
    crect = RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(crect)):
        return None
    w = int(crect.right - crect.left)
    h = int(crect.bottom - crect.top)
    if w <= 100 or h <= 100:
        return None
    pt = POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    return WindowRect(x=int(pt.x), y=int(pt.y), width=w, height=h, hwnd=hwnd, is_game_window=True)


def get_primary_screen_rect() -> WindowRect:
    w = int(user32.GetSystemMetrics(0))
    h = int(user32.GetSystemMetrics(1))
    return WindowRect(x=0, y=0, width=w, height=h, hwnd=0, is_game_window=False)


_CACHED_GAME_HWND: int = 0
_LAST_ENUM_TS: float = 0.0
_MSS_INSTANCE = None
THREAD_PRIORITY_BELOW_NORMAL = -1


def lower_current_thread_priority() -> None:
    """将当前后台线程优先级降为 BELOW_NORMAL，绝不抢占游戏渲染线程。"""
    try:
        kernel32.GetCurrentThread.restype = wintypes.HANDLE
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL)
    except Exception:
        pass


def get_target_rect() -> WindowRect:
    global _CACHED_GAME_HWND, _LAST_ENUM_TS
    if _CACHED_GAME_HWND and user32.IsWindow(_CACHED_GAME_HWND) and user32.IsWindowVisible(_CACHED_GAME_HWND):
        wr = get_client_rect_screen(_CACHED_GAME_HWND)
        if wr is not None:
            return wr
    else:
        _CACHED_GAME_HWND = 0

    now = time.monotonic()
    if (now - _LAST_ENUM_TS) >= 2.5:
        _LAST_ENUM_TS = now
        hwnd = find_game_window()
        if hwnd:
            _CACHED_GAME_HWND = hwnd
            wr = get_client_rect_screen(hwnd)
            if wr is not None:
                return wr
    return get_primary_screen_rect()


def apply_click_through(hwnd: int, enabled: bool = True) -> int:
    """设置/取消 Win32 物理级鼠标穿透 + 置顶 + 不抢焦点。返回更新后的 ex_style。"""
    if not hwnd:
        return 0
    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new_style = ex_style | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    if enabled:
        new_style |= WS_EX_TRANSPARENT
    else:
        new_style &= ~WS_EX_TRANSPARENT
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
    user32.SetWindowPos(
        hwnd,
        HWND_TOPMOST,
        0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )
    return int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))


def apply_drawer_style(hwnd: int, allow_activate: bool = False) -> int:
    """设置抽屉窗口为置顶工具窗。展开态 allow_activate=True 以支持搜索框打字；收起态防抢焦点。"""
    if not hwnd:
        return 0
    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new_style = (ex_style | WS_EX_TOPMOST | WS_EX_TOOLWINDOW) & ~WS_EX_TRANSPARENT
    if allow_activate:
        new_style &= ~WS_EX_NOACTIVATE
    else:
        new_style |= WS_EX_NOACTIVATE
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
    return int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))


def get_window_ex_style(hwnd: int) -> int:
    if not hwnd:
        return 0
    return int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))


def get_window_rect_physical(hwnd: int) -> Tuple[int, int, int, int]:
    """返回窗口在屏幕上的真实物理矩形 (left, top, right, bottom)。"""
    if not hwnd:
        return (0, 0, 0, 0)
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return (0, 0, 0, 0)
    return (int(r.left), int(r.top), int(r.right), int(r.bottom))


def set_exclude_from_capture(hwnd: int, exclude: bool = True) -> bool:
    """从系统截屏中排除本悬浮窗（彻底避免 OCR 自污染死循环）。"""
    if not hwnd:
        return False
    try:
        affinity = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        return bool(user32.SetWindowDisplayAffinity(hwnd, affinity))
    except Exception:
        return False


def move_window_physical(hwnd: int, x: int, y: int, width: int, height: int) -> None:
    """使用物理像素精确把窗口定位到目标区域并保持置顶不抢焦点。"""
    if not hwnd:
        return
    user32.SetWindowPos(
        hwnd,
        HWND_TOPMOST,
        int(x),
        int(y),
        int(width),
        int(height),
        SWP_NOACTIVATE,
    )


def get_window_dpi_scale(hwnd: int) -> float:
    try:
        dpi = user32.GetDpiForWindow(hwnd)
        if dpi > 0:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def capture_window_printwindow(hwnd: int) -> Optional[np.ndarray]:
    """优先使用 PrintWindow(PW_RENDERFULLCONTENT) 截取窗口自身渲染帧（BGR ndarray）。"""
    if not hwnd or not user32.IsWindow(hwnd) or user32.IsIconic(hwnd):
        return None
    wr = get_client_rect_screen(hwnd)
    if not wr or wr.width <= 0 or wr.height <= 0:
        return None

    wrect = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wrect))
    ww = int(wrect.right - wrect.left)
    wh = int(wrect.bottom - wrect.top)
    if ww <= 0 or wh <= 0:
        return None

    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, ww, wh)
    old_obj = gdi32.SelectObject(mem_dc, bmp)
    try:
        ok = user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
        if not ok:
            return None

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = ww
        bmi.bmiHeader.biHeight = -wh  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        buf = ctypes.create_string_buffer(ww * wh * 4)
        lines = gdi32.GetDIBits(mem_dc, bmp, 0, wh, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if lines != wh:
            return None

        arr = np.frombuffer(buf, dtype=np.uint8).reshape((wh, ww, 4))
        bgr = arr[:, :, :3].copy()

        # 裁剪到客户区
        ox = max(0, wr.x - wrect.left)
        oy = max(0, wr.y - wrect.top)
        ox2 = min(ww, ox + wr.width)
        oy2 = min(wh, oy + wr.height)
        client_bgr = bgr[oy:oy2, ox:ox2]
        if client_bgr.size == 0:
            return None
        # 检测全黑帧（部分 Unity/DXGI 全屏独占下 PrintWindow 会返回全黑）
        if float(client_bgr.mean()) < 2.0:
            return None
        return client_bgr
    except Exception:
        return None
    finally:
        gdi32.SelectObject(mem_dc, old_obj)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def capture_region_mss(rect: WindowRect) -> Optional[np.ndarray]:
    """使用 mss 截取屏幕物理矩形（配合 WDA_EXCLUDEFROMCAPTURE 避开悬浮窗自污染）。"""
    if rect.width <= 0 or rect.height <= 0:
        return None
    try:
        with mss.mss() as sct:
            mon = {
                "left": int(rect.x),
                "top": int(rect.y),
                "width": int(rect.width),
                "height": int(rect.height),
            }
            shot = sct.grab(mon)
            bgra = np.asarray(shot, dtype=np.uint8)
            return bgra[:, :, :3].copy()
    except Exception:
        return None


def capture_roi_mss(
    rect: WindowRect,
    rx1: float,
    ry1: float,
    rx2: float,
    ry2: float,
) -> Optional[np.ndarray]:
    """仅截取游戏客户区的指定归一化小区域（配合 WDA_EXCLUDEFROMCAPTURE，零 GPU PrintWindow 卡顿）。"""
    global _MSS_INSTANCE
    if rect.is_minimized or rect.width <= 0 or rect.height <= 0:
        return None
    left = rect.x + int(rect.width * rx1)
    top = rect.y + int(rect.height * ry1)
    width = max(16, int(rect.width * (rx2 - rx1)))
    height = max(16, int(rect.height * (ry2 - ry1)))
    try:
        if _MSS_INSTANCE is None:
            _MSS_INSTANCE = mss.mss()
        shot = _MSS_INSTANCE.grab({"left": left, "top": top, "width": width, "height": height})
        bgra = np.asarray(shot, dtype=np.uint8)
        return bgra[:, :, :3].copy()
    except Exception:
        _MSS_INSTANCE = None
        return None


def close_mss_capture() -> None:
    global _MSS_INSTANCE
    if _MSS_INSTANCE is not None:
        try:
            _MSS_INSTANCE.close()
        except Exception:
            pass
        _MSS_INSTANCE = None


VK_LBUTTON = 0x01


def is_game_foreground(hwnd: int) -> bool:
    """检查金铲铲主窗口当前是否在前台（切屏/大厅/桌面时彻底休眠）。"""
    if not hwnd:
        return False
    try:
        fg = int(user32.GetForegroundWindow())
        return fg == int(hwnd)
    except Exception:
        return False


def is_left_mouse_down() -> bool:
    """轻量读取鼠标左键实时状态（无钩子、零反作弊风险）。"""
    try:
        return bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
    except Exception:
        return False


def focus_window(hwnd: int) -> None:
    if hwnd and user32.IsWindow(hwnd):
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass


# --- 单实例互斥锁、全局快捷键与开机自启辅助 ---
WM_HOTKEY = 0x0312
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_F8 = 0x77
VK_F9 = 0x78
ERROR_ALREADY_EXISTS = 183
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "JccAssistant"


def acquire_single_instance_mutex(name: str = "Local\\JCC_Overlay_Assistant_Mutex_v1") -> Tuple[int, bool]:
    """创建命名互斥锁。返回 (handle, is_primary)。"""
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, name)
    err = kernel32.GetLastError()
    if not handle:
        return 0, True
    if err == ERROR_ALREADY_EXISTS:
        return int(handle), False
    return int(handle), True


def release_mutex(handle: int) -> None:
    if handle:
        try:
            kernel32.CloseHandle(wintypes.HANDLE(handle))
        except Exception:
            pass


def register_global_hotkey(hotkey_id: int = 1001, modifiers: int = MOD_NOREPEAT, vk: int = VK_F9) -> bool:
    return bool(user32.RegisterHotKey(None, hotkey_id, modifiers, vk))


def unregister_global_hotkey(hotkey_id: int = 1001) -> None:
    try:
        user32.UnregisterHotKey(None, hotkey_id)
    except Exception:
        pass


def get_autostart_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return bool(val)
    except OSError:
        return False


def set_autostart_enabled(enabled: bool, command_line: str = "") -> bool:
    """读写当前用户 Run 注册表项控制开机自启。"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, command_line)
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
