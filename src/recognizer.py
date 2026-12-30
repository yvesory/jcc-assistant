from __future__ import annotations

import re
import time
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from src.config import normalize_match_text
from src.logger import get_logger
from src.models import DetectedCard, RecognitionState

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError:
    RapidOCR = None  # type: ignore


# 严格排除左侧羁绊栏 (0.00..0.165) 与右侧血量榜 (0.87..1.00)
POPUP_ROI = (0.17, 0.20, 0.84, 0.72)
TITLE_BAND_Y = (0.36, 0.56)  # 仅把包含卡片标题的中部窄带送入 DirectML OCR，省掉 62% 像素
STAGE_ROI = (0.34, 0.00, 0.62, 0.08)

_STAGE_RE = re.compile(r"([1-7])\s*[-—–~·.]\s*([1-7])")


def _normalize_roman_tail(norm_text: str) -> str:
    """将 OCR 常见的罗马数字尾缀错识归一化为 i/ii/iii（仅在精确匹配未命中后启用）。"""
    for pat, rep in (
        (r"(?:111|lll|\|\|\||3)$", "iii"),
        (r"(?:11|ll|\|\||2)$", "ii"),
        (r"(?:1|!|\||l)$", "i"),
    ):
        new_s = re.sub(pat, rep, norm_text)
        if new_s != norm_text:
            return new_s
    return norm_text


def _extract_tier_suffix(norm_text: str) -> str:
    m = re.search(r"(iii|ii|i|\+\+|\+)$", norm_text)
    return m.group(1) if m else ""


def _strip_tier_suffix(norm_text: str) -> str:
    return re.sub(r"(iii|ii|i|\+\+|\+)$", "", norm_text)


def _map_stage_label(major: int, minor: int) -> Optional[str]:
    if major == 2:
        return "2-1"
    if major == 3:
        return "3-2"
    if major >= 4:
        return "4-2"
    return None


def looks_like_selection_modal(gray_roi: np.ndarray) -> bool:
    """< 0.15ms 棋盘皮肤无关的纯像素弹窗预筛门控（双判据）。

    判据 A（海克斯卡片本体 · 棋盘皮肤无关）：3 张卡片内部为不透明深色黑底，即使换成极亮白/粉/金棋盘，
    3 个卡片列（x_rel: 0.08..0.24, 0.42..0.58, 0.76..0.92; y_rel: 0.45..0.90）仍均呈深色；
    判据 B（兼容神器四选一 / 光明武器库）：中心弹窗区整体暗遮罩占比达标。
    """
    if gray_roi is None or gray_roi.size == 0:
        return False

    h, w = gray_roi.shape[:2]
    # 判据 A：3 张海克斯不透明深色卡片本体列（与棋盘皮肤亮度完全无关）
    if h >= 20 and w >= 40:
        y1, y2 = int(h * 0.45), int(h * 0.90)
        card_cols = (
            (int(w * 0.08), int(w * 0.24)),
            (int(w * 0.42), int(w * 0.58)),
            (int(w * 0.76), int(w * 0.92)),
        )
        dark_cards = 0
        for cx1, cx2 in card_cols:
            patch = gray_roi[y1:y2, cx1:cx2]
            if patch.size == 0:
                continue
            med = float(np.median(patch))
            dr = float(np.mean(patch < 78))
            if med < 68.0 and dr >= 0.52:
                dark_cards += 1
        if dark_cards >= 3:
            return True

    # 判据 B：全区暗遮罩（兼容神器四选一 / 光明武器库）
    mean_luma = float(np.mean(gray_roi))
    dark_ratio = float(np.mean(gray_roi < 80))
    if mean_luma < 118.0 and dark_ratio >= 0.38:
        return True
    bright_ratio = float(np.mean(gray_roi > 205))
    if mean_luma < 100.0 and dark_ratio >= 0.30 and bright_ratio >= 0.012:
        return True
    return False


class GameFrameRecognizer:
    """仿 ARAMKit 的极低开销识别引擎：DirectML GPU 推理 + <0.3ms 纯像素弹窗门控 + 防羁绊误触。"""

    def __init__(
        self,
        hex_names: Optional[List[str]] = None,
        artifact_names: Optional[List[str]] = None,
        radiant_names: Optional[List[str]] = None,
    ) -> None:
        self._logger = get_logger()
        self._ocr = None
        self.execution_provider: str = "uninitialized"
        self.ocr_call_count: int = 0
        self.pixel_gate_skipped_count: int = 0
        self._last_stage: Optional[str] = None
        self._last_raw_stage: Optional[str] = None
        self._last_stage_ts: float = 0.0
        self._last_modal_active: bool = False
        self._last_title_thumb: Optional[np.ndarray] = None
        self._last_state: RecognitionState = RecognitionState()

        self._hex_map: Dict[str, str] = {}
        self._artifact_map: Dict[str, str] = {}
        self._radiant_map: Dict[str, str] = {}
        self.update_dictionaries(hex_names or [], artifact_names or [], radiant_names or [])

    def _detect_actual_provider(self, ocr) -> str:
        for attr in ("text_det", "text_rec"):
            obj = getattr(ocr, attr, None)
            if obj is None:
                continue
            for sub in ("infer", "session"):
                holder = getattr(obj, sub, None)
                sess = getattr(holder, "session", holder)
                if sess is not None and hasattr(sess, "get_providers"):
                    try:
                        providers = sess.get_providers()
                        if providers:
                            return str(providers[0])
                    except Exception:
                        pass
        return "CPUExecutionProvider"

    def _ensure_ocr(self):
        if self._ocr is None:
            if RapidOCR is None:
                raise RuntimeError("未安装 rapidocr-onnxruntime")
            # 优先尝试 DirectML GPU 异步推理（不抢 CPU 游戏主线程），失败时自动降级为单线程 CPU
            try:
                self._ocr = RapidOCR(
                    use_cls=False,
                    det_use_dml=True,
                    rec_use_dml=True,
                    intra_op_num_threads=1,
                    inter_op_num_threads=1,
                )
            except Exception as exc:
                self._logger.warning("DirectML 初始化失败，回退低线程 CPU: %s", exc)
                self._ocr = RapidOCR(
                    use_cls=False,
                    intra_op_num_threads=2,
                    inter_op_num_threads=1,
                )
            self.execution_provider = self._detect_actual_provider(self._ocr)
            self._logger.info("OCR 推理后端已启用: %s", self.execution_provider)
        return self._ocr

    def _run_ocr_safe(self, img: np.ndarray):
        ocr = self._ensure_ocr()
        try:
            return ocr(img)
        except Exception as exc:
            if "Dml" in self.execution_provider or "dml" in str(exc).lower():
                self._logger.warning("DirectML 运行异常，自动回退低线程 CPU: %s", exc)
                self._ocr = RapidOCR(
                    use_cls=False,
                    intra_op_num_threads=2,
                    inter_op_num_threads=1,
                )
                self.execution_provider = self._detect_actual_provider(self._ocr)
                return self._ocr(img)
            raise

    def update_dictionaries(
        self,
        hex_names: List[str],
        artifact_names: List[str],
        radiant_names: List[str],
    ) -> None:
        self._hex_map = {normalize_match_text(n): n for n in hex_names if n}
        self._artifact_map = {normalize_match_text(n): n for n in artifact_names if n}
        rmap: Dict[str, str] = {}
        for n in radiant_names:
            if not n:
                continue
            rmap[normalize_match_text(n)] = n
            if n.startswith("光明版"):
                rmap[normalize_match_text("光明" + n[3:])] = n
                rmap[normalize_match_text("圣光" + n[3:])] = n
        self._radiant_map = rmap

    def _match_in_dict(
        self,
        text: str,
        vocab: Dict[str, str],
        min_ratio: float = 0.76,
    ) -> Optional[Tuple[str, float]]:
        norm = normalize_match_text(text)
        if len(norm) < 2:
            return None
        # 1. 原始精确匹配（保护如“成吨的属性！”等本身带感叹号的名称）
        if norm in vocab:
            return vocab[norm], 1.0

        # 2. 罗马数字尾缀错识纠偏（如 “星界赐福！” -> “星界赐福i”，“电火花1” -> “电火花i”）
        norm_roman = _normalize_roman_tail(norm)
        if norm_roman != norm and norm_roman in vocab:
            return vocab[norm_roman], 0.96

        # 2.5. OCR 检测框漏切尾部细小“I”时（如“电火花 I”被读成“电火花”），仅在无同名基础词条时匹配 I 阶
        if f"{norm}i" in vocab:
            return vocab[f"{norm}i"], 0.90
        # 3. 模糊匹配（分别尝试原词与罗马尾缀纠偏词）
        candidates = [norm] if norm_roman == norm else [norm_roman, norm]
        best_name: Optional[str] = None
        best_ratio = 0.0
        for cand in candidates:
            t_suf = _extract_tier_suffix(cand)
            t_base = _strip_tier_suffix(cand)
            if len(t_base) < 2:
                continue
            for v_norm, canonical in vocab.items():
                if abs(len(v_norm) - len(cand)) > max(2, int(len(v_norm) * 0.4)):
                    continue
                if t_suf != _extract_tier_suffix(v_norm):
                    continue
                ratio = SequenceMatcher(None, cand, v_norm).ratio()
                if len(cand) == len(v_norm) and len(cand) >= 4:
                    if sum(1 for a, b in zip(cand, v_norm) if a != b) == 1:
                        ratio = max(ratio, 0.80)
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_name = canonical

        if best_name and best_ratio >= min_ratio:
            return best_name, best_ratio
        return None

    def detect_stage_roi(self, stage_bgr: Optional[np.ndarray]) -> Tuple[Optional[str], Optional[str]]:
        if stage_bgr is None or stage_bgr.size == 0:
            return self._last_stage, self._last_raw_stage
        scaled = cv2.resize(stage_bgr, None, fx=1.35, fy=1.35, interpolation=cv2.INTER_LINEAR)
        self.ocr_call_count += 1
        result, _ = self._run_ocr_safe(scaled)
        self._last_stage_ts = time.time()
        if result:
            for item in result:
                txt = str(item[1] or "")
                m = _STAGE_RE.search(txt)
                if m:
                    maj, minr = int(m.group(1)), int(m.group(2))
                    raw = f"{maj}-{minr}"
                    mapped = _map_stage_label(maj, minr)
                    self._last_raw_stage = raw
                    if mapped:
                        self._last_stage = mapped
                    return self._last_stage, self._last_raw_stage
        return self._last_stage, self._last_raw_stage

    def should_check_stage(self, min_interval_sec: float = 10.0) -> bool:
        return (time.time() - self._last_stage_ts) >= min_interval_sec

    def _cluster_card_row(self, candidates: List[DetectedCard]) -> List[DetectedCard]:
        """同一弹窗卡片标题具有近似相同的纵坐标 ry (<=0.055) 且横向间距 >= 0.12。"""
        if len(candidates) <= 1:
            return candidates

        best_group: List[DetectedCard] = []
        for anchor in candidates:
            row_items = [c for c in candidates if abs(c.ry - anchor.ry) <= 0.055]
            row_items.sort(key=lambda c: (-c.score, -c.rh))
            deduped: List[DetectedCard] = []
            for item in row_items:
                if all(abs(item.rx - kept.rx) >= 0.12 for kept in deduped):
                    deduped.append(item)
            if len(deduped) > len(best_group) or (
                len(deduped) == len(best_group)
                and sum(x.score for x in deduped) > sum(x.score for x in best_group)
            ):
                best_group = deduped

        best_group.sort(key=lambda c: c.rx)
        return best_group

    def analyze_roi(
        self,
        popup_bgr: np.ndarray,
        stage_bgr: Optional[np.ndarray] = None,
        force: bool = False,
        bypass_pixel_gate: bool = False,
        roi_norm: Tuple[float, float, float, float] = POPUP_ROI,
    ) -> RecognitionState:
        """分析已裁剪的中心弹窗小区域（无死锁两级门控：皮肤无关像素门控 + 纯标题区帧差缓存 + DirectML）。"""
        if popup_bgr is None or popup_bgr.size == 0:
            return RecognitionState(mode="IDLE", stage=self._last_stage, timestamp=time.time())

        # 第 1 关（< 0.15ms）：棋盘皮肤无关的纯像素弹窗预筛（非弹窗直接 0ms 返回 IDLE）
        sub = popup_bgr[::8, ::8]
        gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
        if not bypass_pixel_gate and not looks_like_selection_modal(gray):
            self.pixel_gate_skipped_count += 1
            self._last_modal_active = False
            self._last_title_thumb = None
            self._last_stage_ts = 0.0
            self._last_state = RecognitionState(
                mode="IDLE",
                stage=self._last_stage,
                raw_stage=self._last_raw_stage,
                timestamp=time.time(),
            )
            return self._last_state

        was_modal = self._last_modal_active
        self._last_modal_active = True

        # 裁剪中部标题窄带（整屏 y=0.36..0.56，避开卡片上下边框发光动画）
        rx1, ry1, rx2, ry2 = roi_norm
        rh_norm = ry2 - ry1
        full_h_roi = popup_bgr.shape[0]
        by1_rel = max(0.0, min(1.0, (TITLE_BAND_Y[0] - ry1) / rh_norm))
        by2_rel = max(by1_rel + 0.1, min(1.0, (TITLE_BAND_Y[1] - ry1) / rh_norm))
        y_off_px = int(full_h_roi * by1_rel)
        y_end_px = int(full_h_roi * by2_rel)
        band_bgr = popup_bgr[y_off_px:y_end_px, :]
        eff_ry1 = ry1 + by1_rel * rh_norm
        eff_ry2 = ry1 + by2_rel * rh_norm

        # 第 2 关（< 0.05ms）：仅对「纯黑底白字标题核心行」（整屏 y=0.41..0.50）做帧差缓存
        # 彻底避开卡片图标与边框发光动画：同一组卡 10s 内只跑 1 次 OCR，重随换卡才重跑！
        c1_rel = max(0.0, min(1.0, (0.41 - ry1) / rh_norm))
        c2_rel = max(c1_rel + 0.05, min(1.0, (0.50 - ry1) / rh_norm))
        core_bgr = popup_bgr[int(full_h_roi * c1_rel):int(full_h_roi * c2_rel), :]
        core_gray = cv2.cvtColor(core_bgr[::6, ::6], cv2.COLOR_BGR2GRAY)
        title_thumb = cv2.resize(core_gray, (96, 16), interpolation=cv2.INTER_NEAREST).astype(np.float32)
        if (
            not force
            and not bypass_pixel_gate
            and self._last_title_thumb is not None
            and self._last_state.mode != "IDLE"
        ):
            t_mse = float(np.mean((title_thumb - self._last_title_thumb) ** 2))
            if t_mse < 120.0:
                return self._last_state
        self._last_title_thumb = title_thumb

        # 刚进入弹窗、尚未识别出有效卡片、或手动识别时，立即刷新顶部阶段号
        if stage_bgr is not None and (
            force
            or bypass_pixel_gate
            or not was_modal
            or self._last_state.mode == "IDLE"
            or self.should_check_stage(10.0)
        ):
            stage, raw_stage = self.detect_stage_roi(stage_bgr)
        else:
            stage, raw_stage = self._last_stage, self._last_raw_stage

        # 窄带高度仅为屏幕 20%，适当放宽宽度上限至 1152px 保留细小“+”和“I”的笔画清晰度
        rw_px = band_bgr.shape[1]
        if rw_px > 1152:
            scale = 1152.0 / rw_px
            roi_proc = cv2.resize(band_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        else:
            scale = 1.0
            roi_proc = band_bgr

        self.ocr_call_count += 1
        result, _ = self._run_ocr_safe(roi_proc)
        if not result:
            state = RecognitionState(mode="IDLE", stage=stage, raw_stage=raw_stage, timestamp=time.time())
            self._last_state = state
            return state

        rw_norm = rx2 - rx1
        eff_rh_norm = eff_ry2 - eff_ry1
        rh_px = float(band_bgr.shape[0])
        rw_f = float(band_bgr.shape[1])

        hex_hits: List[DetectedCard] = []
        artifact_hits: List[DetectedCard] = []
        radiant_hits: List[DetectedCard] = []

        for item in result:
            box, text, conf = item[0], str(item[1] or ""), float(item[2] or 0.0)
            if conf < 0.58:
                continue
            cleaned = text.strip()
            if len(cleaned) < 2 or len(cleaned) > 18:
                continue

            xs = [float(p[0]) / scale for p in box]
            ys = [float(p[1]) / scale for p in box]
            cx = rx1 + ((min(xs) + max(xs)) / 2.0 / rw_f) * rw_norm
            cy = eff_ry1 + ((min(ys) + max(ys)) / 2.0 / rh_px) * eff_rh_norm
            bw = ((max(xs) - min(xs)) / rw_f) * rw_norm
            bh = ((max(ys) - min(ys)) / rh_px) * eff_rh_norm

            if cx < 0.17 or cx > 0.84:
                continue

            mh = self._match_in_dict(cleaned, self._hex_map, min_ratio=0.76)
            ma = self._match_in_dict(cleaned, self._artifact_map, min_ratio=0.78)
            mr = self._match_in_dict(cleaned, self._radiant_map, min_ratio=0.78)

            scored = []
            if mr:
                scored.append(("RADIANT_ARMORY", mr[0], mr[1]))
            if ma:
                scored.append(("ARTIFACT", ma[0], ma[1]))
            if mh:
                scored.append(("HEXTECH", mh[0], mh[1]))
            if not scored:
                continue

            scored.sort(key=lambda t: (-t[2], 0 if t[0] == "RADIANT_ARMORY" else 1))
            cat, canon, ratio = scored[0]
            final_score = ratio * 0.75 + min(1.0, conf) * 0.25
            card = DetectedCard(
                category=cat,
                name=canon,
                score=final_score,
                rx=cx,
                ry=cy,
                rw=bw,
                rh=bh,
            )
            if cat == "HEXTECH":
                hex_hits.append(card)
            elif cat == "ARTIFACT":
                artifact_hits.append(card)
            elif cat == "RADIANT_ARMORY":
                radiant_hits.append(card)

        hex_row = self._cluster_card_row(hex_hits)
        art_row = self._cluster_card_row(artifact_hits)
        rad_row = self._cluster_card_row(radiant_hits)

        mode = "IDLE"
        chosen_cards: List[DetectedCard] = []
        if len(rad_row) >= 2 and len(rad_row) >= len(art_row) and len(rad_row) >= len(hex_row):
            mode = "RADIANT_ARMORY"
            chosen_cards = rad_row
        elif len(art_row) >= 2 and len(art_row) >= len(hex_row):
            mode = "ARTIFACT"
            chosen_cards = art_row
        elif len(hex_row) >= 2:
            mode = "HEXTECH"
            chosen_cards = hex_row

        state = RecognitionState(
            mode=mode,
            stage=stage,
            raw_stage=raw_stage,
            cards=chosen_cards,
            timestamp=time.time(),
        )
        self._last_state = state
        return state

    def analyze_frame(self, frame_bgr: np.ndarray, force: bool = False) -> RecognitionState:
        """从完整客户区图像裁剪中心弹窗与阶段条后分析（供测试脚本与离线帧调用）。"""
        if frame_bgr is None or frame_bgr.size == 0:
            return RecognitionState(mode="IDLE", stage=self._last_stage, timestamp=time.time())
        h, w = frame_bgr.shape[:2]
        px1, py1, px2, py2 = POPUP_ROI
        popup_bgr = frame_bgr[int(h * py1):int(h * py2), int(w * px1):int(w * px2)]
        stage_bgr = None
        if force or not self._last_modal_active or self._last_state.mode == "IDLE" or self.should_check_stage():
            sx1, sy1, sx2, sy2 = STAGE_ROI
            stage_bgr = frame_bgr[int(h * sy1):int(h * sy2), int(w * sx1):int(w * sx2)]
        return self.analyze_roi(popup_bgr, stage_bgr=stage_bgr, force=force, roi_norm=POPUP_ROI)
