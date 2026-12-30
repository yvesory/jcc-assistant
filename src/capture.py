from __future__ import annotations

from typing import Optional

import cv2
import numpy as np

from src.logger import get_logger
from src.win32_utils import WindowRect, capture_roi_mss, close_mss_capture

# 哨兵值：DXGI 桌面复制明确表示桌面没有产生新帧（0ms 直接跳过）
NO_NEW_FRAME = object()


class FastScreenCapturer:
    """仿 ARAMKit 的低开销抓帧器：优先使用 Windows DXGI Desktop Duplication (dxcam)，失败自动降级 mss。"""

    def __init__(self) -> None:
        self._logger = get_logger()
        self._camera = None
        self._backend: str = "uninitialized"
        self._dxcam_failed: bool = False
        self._dxcam_consecutive_errors: int = 0

    @property
    def backend(self) -> str:
        if self._backend == "uninitialized":
            self._init_dxcam()
        return self._backend

    def _init_dxcam(self) -> None:
        if self._dxcam_failed:
            self._backend = "mss"
            return
        try:
            import dxcam  # type: ignore

            # 兼容多显卡（如 OrayIddDriver 虚拟屏 + AMD Radeon RX 7650 GRE），逐个尝试有效输出
            cam = None
            for dev_idx in range(3):
                for out_idx in range(2):
                    try:
                        candidate = dxcam.create(
                            device_idx=dev_idx,
                            output_idx=out_idx,
                            output_color="BGR",
                        )
                        if candidate is not None:
                            # 验证该输出实际可抓到帧（排除无画面虚拟适配器）
                            cam = candidate
                            self._backend = f"DXGI/dxcam(dev={dev_idx},out={out_idx})"
                            self._camera = cam
                            self._logger.info("抓帧后端已启用: %s", self._backend)
                            return
                    except Exception:
                        continue
            self._dxcam_failed = True
            self._backend = "mss"
            self._logger.warning("未找到可用 DXGI 输出，已降级为局部 mss 抓帧")
        except Exception as exc:
            self._dxcam_failed = True
            self._backend = "mss"
            self._logger.warning("初始化 dxcam 失败，已降级为局部 mss 抓帧: %s", exc)

    def grab_roi(
        self,
        rect: WindowRect,
        rx1: float,
        ry1: float,
        rx2: float,
        ry2: float,
    ) -> Optional[np.ndarray] | object:
        """抓取游戏客户区归一化小区域 (BGR)。返回 ndarray / None(失败) / NO_NEW_FRAME(无新帧变化)。"""
        if rect.is_minimized or rect.width <= 0 or rect.height <= 0:
            return None

        if self._backend == "uninitialized":
            self._init_dxcam()

        left = max(0, rect.x + int(rect.width * rx1))
        top = max(0, rect.y + int(rect.height * ry1))
        right = left + max(16, int(rect.width * (rx2 - rx1)))
        bottom = top + max(16, int(rect.height * (ry2 - ry1)))

        if self._camera is not None:
            try:
                # 限制 region 到该 DXGI 输出分辨率内
                cam_w = int(getattr(self._camera, "width", right))
                cam_h = int(getattr(self._camera, "height", bottom))
                r_left = max(0, min(left, cam_w - 16))
                r_top = max(0, min(top, cam_h - 16))
                r_right = max(r_left + 16, min(right, cam_w))
                r_bottom = max(r_top + 16, min(bottom, cam_h))

                frame = self._camera.grab(region=(r_left, r_top, r_right, r_bottom))
                self._dxcam_consecutive_errors = 0
                if frame is None:
                    # 画面没有新帧提交到桌面，0ms 跳过
                    return NO_NEW_FRAME
                if frame.shape[2] == 4:
                    frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
                return frame
            except Exception as exc:
                self._dxcam_consecutive_errors += 1
                if self._dxcam_consecutive_errors >= 3:
                    self._logger.warning("DXGI 抓帧连续失败，自动切换为局部 mss: %s", exc)
                    self.release_dxcam()
                    self._dxcam_failed = True
                    self._backend = "mss"
                else:
                    return None

        return capture_roi_mss(rect, rx1, ry1, rx2, ry2)

    def release_dxcam(self) -> None:
        if self._camera is not None:
            try:
                self._camera.release()
            except Exception:
                pass
            self._camera = None

    def close(self) -> None:
        self.release_dxcam()
        close_mss_capture()
