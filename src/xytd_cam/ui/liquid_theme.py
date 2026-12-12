"""可复用 PyQt5 液体主题揭示模块（Liquid Theme Reveal）。

特性：
- 四阶段物理感液体联合轮廓：细长摆动液柱与分离液滴 -> 触底飞溅与局部涟漪 -> 底部波浪积聚 -> 波浪液面平稳上涨覆盖全窗。
- 双层像素对齐：单帧捕获原/新主题高分屏快照，使用单一 QTimer + QElapsedTimer 与 QPainterPath 联合轮廓裁剪，
  不重建业务控件、不重复绑定业务事件、不进入键盘焦点与辅助阅读顺序，完全兼容 Windows 7（零 WA_TranslucentBackground、零 QtSvg）。
- 完整边界保护：重复点击无缝反向打断、窗口缩放/折叠/滚动/隐藏/销毁自动提交并清理、尊重系统减弱动态效果设置、支持可选静音水滴音效接口。
- 可独立复用：调用方只需传入任意 QWidget 与 apply_theme_fn 即可单独使用液体动画，不绑定 XYTD 业务。

静态快照说明：
- 揭示层在约 1.15s 动画期间使用前后两帧高分屏 QPixmap 快照，不逐帧重绘实时视频、OpenGL/WebGL 等动态画面；
  动画结束或发生缩放/滚动时立即提交最终主题并移除遮罩层，恢复实时交互。
"""

from __future__ import annotations

import ctypes
import io
import json
import math
import os
import struct
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Protocol, Tuple

from PyQt5.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QWidget

from .tokens import (
    THEME_DARK,
    THEME_LIGHT,
    get_active_theme,
    get_theme_colors,
    normalize_theme,
    set_active_theme,
)

ThemeMode = str

_SPI_GETCLIENTAREAANIMATION = 0x1042


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def is_reduced_motion_enabled() -> bool:
    """读取操作系统“关闭不必要的客户端动画”偏好（Windows 7/10/11 原生兼容）。"""
    if sys.platform != "win32":
        return False
    try:
        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            _SPI_GETCLIENTAREAANIMATION,
            0,
            ctypes.byref(enabled),
            0,
        )
        if ok:
            return enabled.value == 0
    except Exception:
        pass
    return False


class ThemeSoundAdapter(Protocol):
    """可选主题切换音效适配接口。"""

    def play_reveal(self, from_theme: ThemeMode, to_theme: ThemeMode, volume: float) -> None:
        ...


class SoftWaterSoundAdapter:
    """零外部依赖的柔和滴落水声实现（基于标准库 wave + winsound，默认可静音关闭）。"""

    def __init__(self) -> None:
        self._cache: Dict[Tuple[str, int], bytes] = {}

    def _synthesize_wav(self, to_theme: ThemeMode, volume: float) -> bytes:
        vol_bucket = int(round(_clamp(volume, 0.0, 1.0) * 20))
        key = (to_theme, vol_bucket)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        sample_rate = 22050
        duration_s = 0.24
        n_samples = int(sample_rate * duration_s)
        amp = 0.28 * (vol_bucket / 20.0)
        # 切深色音调略沉稳，切浅色音调略清亮
        f_start = 520.0 if to_theme == THEME_DARK else 640.0
        f_end = 260.0 if to_theme == THEME_DARK else 960.0
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            frames = bytearray()
            phase = 0.0
            for i in range(n_samples):
                t = i / float(sample_rate)
                u = t / duration_s
                freq = f_start + (f_end - f_start) * (u ** 0.75)
                phase += 2.0 * math.pi * freq / sample_rate
                env = math.sin(min(1.0, u / 0.14) * (math.pi * 0.5)) * math.exp(-5.4 * u)
                val = amp * env * (0.82 * math.sin(phase) + 0.18 * math.sin(2.0 * phase))
                sample = max(-32767, min(32767, int(val * 32767.0)))
                frames.extend(struct.pack("<h", sample))
            wf.writeframes(bytes(frames))
        data = buf.getvalue()
        self._cache[key] = data
        return data

    def play_reveal(self, from_theme: ThemeMode, to_theme: ThemeMode, volume: float) -> None:
        if volume <= 0.0 or sys.platform != "win32":
            return
        try:
            import winsound

            wav_bytes = self._synthesize_wav(to_theme, volume)
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass


@dataclass(frozen=True)
class LiquidDroplet:
    """独立液滴或飞溅粒子（逻辑像素坐标）。"""

    x: float
    y: float
    rx: float
    ry: float
    angle_deg: float = 0.0
    kind: str = "detached"  # "detached" | "splash"


@dataclass(frozen=True)
class LiquidFrameState:
    """单帧液体几何计算结果（纯数据，便于单测与调试复算）。"""

    width: float
    height: float
    origin_x: float
    origin_y: float
    progress: float
    stream_left: Tuple[Tuple[float, float], ...]
    stream_right: Tuple[Tuple[float, float], ...]
    stream_tip_y: float
    droplets: Tuple[LiquidDroplet, ...]
    splash_lobes: Tuple[Tuple[Tuple[float, float], ...], ...]
    wave_points: Tuple[Tuple[float, float], ...]
    wave_mean_y: float
    fully_covered: bool


@dataclass(frozen=True)
class LiquidRevealConfig:
    """液体主题揭示可配置参数。"""

    duration_ms: int = 1150
    fps: int = 60
    reduced_motion: Optional[bool] = None
    sound_enabled: bool = False
    sound_volume: float = 0.35
    edge_highlight: bool = True


# 固定种子飞溅粒子参数：(水平初速度系数, 垂直初速度系数, 发射偏移进度, 基础半径系数)
_SPLASH_SPECS: Tuple[Tuple[float, float, float, float], ...] = (
    (-0.92, 0.94, 0.000, 1.18),
    (0.96, 0.98, 0.000, 1.15),
    (-0.56, 1.24, 0.010, 1.05),
    (0.60, 1.18, 0.012, 1.02),
    (-1.32, 0.72, 0.016, 0.92),
    (1.28, 0.76, 0.018, 0.94),
    (-0.28, 1.06, 0.024, 0.85),
    (0.32, 1.02, 0.026, 0.84),
    (-1.62, 0.54, 0.032, 0.74),
    (1.58, 0.56, 0.034, 0.76),
    (-0.82, 0.62, 0.044, 0.68),
    (0.86, 0.58, 0.046, 0.68),
)

# 确定性分离液滴：(出现进度, 消失进度, 水平漂移方向, 速度倍率, 尺寸倍率)
_DETACHED_SPECS: Tuple[Tuple[float, float, float, float, float], ...] = (
    (0.10, 0.36, -1.0, 1.18, 1.12),
    (0.18, 0.41, 1.0, 1.24, 0.96),
    (0.46, 0.68, -0.45, 1.05, 1.04),
    (0.54, 0.73, 0.42, 1.12, 0.90),
)


class LiquidGeometryEngine:
    """纯数学四阶段液体轮廓生成器（零 GUI 依赖，可独立复算与单测）。"""

    @staticmethod
    def compute_state(
        width: float,
        height: float,
        origin_x: float,
        origin_y: float,
        progress: float,
    ) -> LiquidFrameState:
        w = max(1.0, float(width))
        h = max(1.0, float(height))
        ox = _clamp(float(origin_x), 14.0, max(14.0, w - 14.0))
        oy = _clamp(float(origin_y), 0.0, h * 0.65)
        p = _clamp(float(progress), 0.0, 1.0)

        if p >= 0.985:
            return LiquidFrameState(
                width=w,
                height=h,
                origin_x=ox,
                origin_y=oy,
                progress=p,
                stream_left=(),
                stream_right=(),
                stream_tip_y=h,
                droplets=(),
                splash_lobes=(),
                wave_points=((0.0, 0.0), (w, 0.0)),
                wave_mean_y=0.0,
                fully_covered=True,
            )

        # --- 阶段 3 & 4：底部积聚与双波叠加液面上涨 ---
        wave_points: List[Tuple[float, float]] = []
        wave_mean_y = h + 24.0
        pool_start = 0.285
        ripple_t = _clamp((p - 0.295) / 0.36, 0.0, 1.0)

        if p >= pool_start:
            # 0.285..0.44 底部积聚成池，0.44..0.97 平稳上涨越过顶边
            if p < 0.44:
                pool_u = _smoothstep(pool_start, 0.44, p)
                fill_ratio = 0.085 * pool_u
            else:
                rise_u = _clamp((p - 0.44) / (0.97 - 0.44), 0.0, 1.0)
                # 前慢后稳，末端顺滑收口覆盖顶边
                eased = 0.5 - 0.5 * math.cos(math.pi * rise_u)
                eased = 0.78 * eased + 0.22 * (rise_u ** 1.35)
                fill_ratio = 0.085 + 0.995 * eased

            wave_amp_scale = _smoothstep(pool_start, 0.40, p) * (1.0 - _smoothstep(0.87, 0.98, p))
            base_amp = max(7.0, min(18.0, h * 0.024 + w * 0.012)) * wave_amp_scale
            wave_mean_y = h - fill_ratio * (h + 26.0)

            # 池面水平摊开过程（触底初期从撞击点迅速向左右边缘铺满）
            spread_u = _smoothstep(pool_start, 0.42, p)
            max_span = max(ox, w - ox)
            active_half_span = max(24.0, max_span * (0.14 + 0.96 * spread_u))

            # 撞击局部涟漪参数
            ripple_amp = max(6.0, min(16.0, h * 0.022)) * math.sin(ripple_t * math.pi) * (1.0 - 0.55 * ripple_t)
            ripple_spread = max(36.0, w * (0.18 + 0.55 * ripple_t))
            ripple_wl = max(14.0, min(32.0, w * 0.085))

            segments = 44
            for i in range(segments + 1):
                x = w * (i / float(segments))
                xn = x / max(1.0, w)
                # 三频叠加起伏波浪
                wave_y = (
                    base_amp * 0.62 * math.sin(xn * 2.35 * math.pi + p * 15.0)
                    + base_amp * 0.30 * math.sin(xn * 4.6 * math.pi - p * 22.5 + 1.1)
                    + base_amp * 0.14 * math.sin(xn * 8.2 * math.pi + p * 31.0 + 0.4)
                )
                # 叠加撞击中心衰减局部涟漪
                dist = abs(x - ox)
                if ripple_amp > 0.1:
                    ripple = ripple_amp * math.exp(-dist / ripple_spread) * math.cos(
                        (dist / ripple_wl) - ripple_t * 10.5
                    )
                else:
                    ripple = 0.0

                # 积聚初期边缘自然贴底收弧，摊平后覆盖全宽
                if spread_u < 0.99:
                    edge_drop = _smoothstep(active_half_span * 0.55, active_half_span, dist) * (h + 18.0 - wave_mean_y)
                else:
                    edge_drop = 0.0

                y = wave_mean_y + wave_y - ripple + edge_drop
                wave_points.append((x, _clamp(y, -32.0, h + 32.0)))

        # 查询撞击点对应的当前液面高度，用于液柱衔接与收口
        surface_y_at_origin = h
        if wave_points:
            idx = int(round((ox / w) * (len(wave_points) - 1)))
            idx = max(0, min(len(wave_points) - 1, idx))
            surface_y_at_origin = wave_points[idx][1]

        # --- 阶段 1：细长液柱从按钮下方流出（自然摆动 + 粗细变化 + 头部垂坠） ---
        fall_t = _clamp(p / 0.31, 0.0, 1.0)
        fall_eased = 0.22 * fall_t + 0.78 * (fall_t ** 1.8)
        tip_y = oy + (h - oy + 6.0) * fall_eased

        tail_t = _smoothstep(0.45, 0.68, p)
        top_y = oy + max(0.0, surface_y_at_origin - oy) * (tail_t ** 1.55)
        bottom_y = min(tip_y, surface_y_at_origin + 16.0) if p >= pool_start else tip_y

        stream_left: List[Tuple[float, float]] = []
        stream_right: List[Tuple[float, float]] = []
        base_r = _clamp(w * 0.022, 4.2, 7.6)

        if p > 0.004 and bottom_y > top_y + 4.0 and tail_t < 0.99:
            stream_len = bottom_y - top_y
            sway_amp = min(13.0, w * 0.044) * min(1.0, stream_len / 120.0) * (1.0 - 0.55 * tail_t)
            taper_all = 1.0 - 0.62 * tail_t
            steps = 18
            for i in range(steps + 1):
                s = i / float(steps)
                y = top_y + stream_len * s
                # 顶部严格锁在按钮正下方，向下产生自然 S 型流体摆动
                env_sway = math.sin(s * math.pi * 0.92)
                cx = ox + sway_amp * (
                    math.sin(s * 2.65 * math.pi - p * 17.5) * env_sway
                    + 0.34 * math.sin(s * 5.1 * math.pi - p * 25.0) * (s ** 0.85)
                )
                # 粗细变化：按钮出口柔和微拱 + 中段细长脉动 + 未触底时前端水滴膨大
                nozzle = 0.78 * math.exp(-s * 10.0) * (1.0 - tail_t)
                pulse = 1.0 + 0.24 * math.sin(s * 7.2 - p * 26.0)
                neck = 0.76 + 0.24 * math.cos(s * math.pi)
                if fall_t < 0.98 and s > 0.74:
                    head_u = (s - 0.74) / 0.26
                    bulge = 1.0 + 0.95 * math.sin(head_u * math.pi * 0.88)
                elif p >= pool_start and s > 0.78:
                    # 触底后在入水处自然外扩形成流体衔接裙边
                    foot_u = (s - 0.78) / 0.22
                    bulge = 1.0 + 1.35 * (foot_u ** 1.65) * (1.0 - tail_t)
                else:
                    bulge = 1.0
                radius = max(1.6, base_r * taper_all * (nozzle + neck * pulse * bulge))
                if i == 0:
                    radius *= 0.72
                elif i == steps and fall_t < 0.98:
                    radius *= 0.42
                stream_left.append((cx - radius, y))
                stream_right.append((cx + radius, y))

        # --- 分离下落液滴 ---
        droplets: List[LiquidDroplet] = []
        for t0, t1, side_dir, speed_mul, size_mul in _DETACHED_SPECS:
            if t0 <= p <= t1:
                u = (p - t0) / (t1 - t0)
                # 先靠近液柱外沿分离，随后重力加速落向底部液面
                start_y = oy + (h - oy) * (0.18 if t0 < 0.3 else 0.05)
                dy = start_y + (min(h, surface_y_at_origin + 10.0) - start_y) * (0.28 * u + 0.72 * (u ** 1.65))
                if dy <= surface_y_at_origin + 4.0:
                    drift = side_dir * (base_r * 1.9 + 11.0 * math.sin(u * math.pi))
                    dx = _clamp(ox + drift, 6.0, w - 6.0)
                    fade = math.sin(min(1.0, u / 0.18) * math.pi * 0.5) * (1.0 - _smoothstep(0.82, 1.0, u))
                    rx = max(1.8, base_r * 0.72 * size_mul * fade)
                    ry = rx * (1.35 + 0.35 * speed_mul * u)
                    droplets.append(LiquidDroplet(dx, dy, rx, ry, angle_deg=side_dir * 8.0, kind="detached"))

        # --- 阶段 2：液柱触底飞溅、小液滴与贴底皇冠水花 ---
        splash_lobes: List[Tuple[Tuple[float, float], ...]] = []
        splash_start = 0.295
        if splash_start <= p <= 0.64:
            # 1) 左右柔和向外扬起的贴底水花弧瓣（融入液池底部，避免僵硬蝴蝶结感）
            crown_u = _clamp((p - splash_start) / 0.20, 0.0, 1.0)
            if crown_u < 1.0:
                crown_env = math.sin(crown_u * math.pi)
                crown_h = max(14.0, min(32.0, h * 0.048)) * crown_env
                crown_w = max(18.0, min(42.0, w * 0.11)) * (0.42 + 0.78 * crown_u)
                base_y = min(h + 8.0, surface_y_at_origin + 14.0)
                for sign in (-1.0, 1.0):
                    p0 = (ox + sign * base_r * 0.4, base_y + 4.0)
                    p1 = (ox + sign * crown_w * 0.45, base_y - crown_h * 0.68)
                    p2 = (ox + sign * crown_w * 0.88, base_y - crown_h)
                    p3 = (ox + sign * crown_w * 1.05, base_y - crown_h * 0.24)
                    p4 = (ox + sign * crown_w * 0.90, base_y + 8.0)
                    splash_lobes.append((p0, p1, p2, p3, p4))

            # 2) 抛物线飞溅小液滴
            spread_vx = max(46.0, min(132.0, w * 0.32))
            jump_vy = max(72.0, min(158.0, h * 0.215))
            gravity = jump_vy * 2.35
            for vx_mul, vy_mul, delay, r_mul in _SPLASH_SPECS:
                t_local = (p - splash_start - delay) / 0.30
                if 0.0 < t_local < 1.0:
                    vx = vx_mul * spread_vx
                    vy = vy_mul * jump_vy
                    sx = ox + vx * t_local
                    sy = (h - 8.0) - vy * t_local + 0.5 * gravity * (t_local ** 2)
                    # 只保留尚在液面上方的飞溅粒子
                    if 4.0 <= sx <= w - 4.0 and sy <= surface_y_at_origin + 2.0:
                        life = math.sin(min(1.0, t_local / 0.14) * math.pi * 0.5) * (1.0 - _smoothstep(0.68, 1.0, t_local))
                        rx = max(2.6, base_r * 0.80 * r_mul * life)
                        cur_vy = -vy + gravity * t_local
                        angle = math.degrees(math.atan2(cur_vy, vx))
                        droplets.append(
                            LiquidDroplet(sx, sy, rx * 1.22, rx * 0.88, angle_deg=angle, kind="splash")
                        )

        return LiquidFrameState(
            width=w,
            height=h,
            origin_x=ox,
            origin_y=oy,
            progress=p,
            stream_left=tuple(stream_left),
            stream_right=tuple(stream_right),
            stream_tip_y=tip_y,
            droplets=tuple(droplets),
            splash_lobes=tuple(splash_lobes),
            wave_points=tuple(wave_points),
            wave_mean_y=wave_mean_y,
            fully_covered=False,
        )

    @staticmethod
    def build_clip_path(state: LiquidFrameState) -> QPainterPath:
        """将液柱、分离液滴、飞溅水花与波浪液池做真正几何并集（united），杜绝重叠反色空洞。"""
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)

        if state.fully_covered:
            path.addRect(QRectF(0.0, 0.0, state.width, state.height))
            return path

        # 1. 底部积聚与持续起伏波浪液面
        if len(state.wave_points) >= 2:
            wave_p = QPainterPath()
            pts = state.wave_points
            wave_p.moveTo(0.0, state.height + 6.0)
            wave_p.lineTo(pts[0][0], pts[0][1])
            for i in range(1, len(pts)):
                px, py = pts[i - 1]
                cx, cy = pts[i]
                wave_p.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
            wave_p.lineTo(pts[-1][0], pts[-1][1])
            wave_p.lineTo(state.width, state.height + 6.0)
            wave_p.closeSubpath()
            path = wave_p if path.isEmpty() else path.united(wave_p)

        # 2. 细长摆动液柱闭合轮廓（顶部圆润微拱 + 前端垂坠水滴）
        if len(state.stream_left) >= 2 and len(state.stream_left) == len(state.stream_right):
            stream = QPainterPath()
            left = state.stream_left
            right = state.stream_right
            top_cx = (left[0][0] + right[0][0]) * 0.5
            top_r = max(1.5, abs(right[0][0] - left[0][0]) * 0.5)
            stream.moveTo(left[0][0], left[0][1])
            for i in range(1, len(left)):
                px, py = left[i - 1]
                cx, cy = left[i]
                stream.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
            stream.lineTo(left[-1][0], left[-1][1])
            tip_cx = (left[-1][0] + right[-1][0]) * 0.5
            tip_r = max(1.5, abs(right[-1][0] - left[-1][0]) * 0.5)
            stream.quadTo(tip_cx, left[-1][1] + tip_r * 1.45, right[-1][0], right[-1][1])
            for i in range(len(right) - 2, -1, -1):
                px, py = right[i + 1]
                cx, cy = right[i]
                stream.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
            stream.lineTo(right[0][0], right[0][1])
            stream.quadTo(top_cx, right[0][1] - top_r * 0.75, left[0][0], left[0][1])
            stream.closeSubpath()
            path = stream if path.isEmpty() else path.united(stream)

        # 3. 贴底飞溅水花弧瓣
        for lobe in state.splash_lobes:
            if len(lobe) >= 5:
                lp = QPainterPath()
                lp.moveTo(lobe[0][0], lobe[0][1])
                lp.quadTo(lobe[1][0], lobe[1][1], lobe[2][0], lobe[2][1])
                lp.quadTo(lobe[3][0], lobe[3][1], lobe[4][0], lobe[4][1])
                lp.closeSubpath()
                path = lp if path.isEmpty() else path.united(lp)

        # 4. 分离液滴与飞溅小液滴
        for drop in state.droplets:
            if drop.rx < 0.6 or drop.ry < 0.6:
                continue
            dp = QPainterPath()
            if abs(drop.angle_deg) < 1.0:
                dp.addEllipse(QPointF(drop.x, drop.y), drop.rx, drop.ry)
            else:
                rad = math.radians(drop.angle_deg)
                cos_a = math.cos(rad)
                sin_a = math.sin(rad)
                segs = 12
                for k in range(segs + 1):
                    th = (2.0 * math.pi * k) / segs
                    lx = drop.rx * math.cos(th)
                    ly = drop.ry * math.sin(th)
                    gx = drop.x + lx * cos_a - ly * sin_a
                    gy = drop.y + lx * sin_a + ly * cos_a
                    if k == 0:
                        dp.moveTo(gx, gy)
                    else:
                        dp.lineTo(gx, gy)
                dp.closeSubpath()
            path = dp if path.isEmpty() else path.united(dp)

        return path

    @staticmethod
    def build_wave_crest_path(state: LiquidFrameState) -> Optional[QPainterPath]:
        """构建极细波浪液面张力高光线，用于增强浅/深过渡边缘可读性（非纯色遮罩）。"""
        if state.fully_covered or len(state.wave_points) < 2:
            return None
        pts = state.wave_points
        crest = QPainterPath()
        crest.moveTo(pts[0][0], pts[0][1])
        for i in range(1, len(pts)):
            px, py = pts[i - 1]
            cx, cy = pts[i]
            crest.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
        crest.lineTo(pts[-1][0], pts[-1][1])
        return crest


class _LiquidRevealOverlay(QWidget):
    """宿主的顶层绘制子控件：不抢焦点、透传鼠标事件、兼容 Win7（无 WA_TranslucentBackground）。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("_xytdLiquidRevealOverlay")
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self._before: Optional[QPixmap] = None
        self._after: Optional[QPixmap] = None
        self._state: Optional[LiquidFrameState] = None
        self._clip_path: Optional[QPainterPath] = None
        self._crest_path: Optional[QPainterPath] = None
        self._edge_color = QColor("#2E8B57")
        self._edge_highlight = True

    def configure(
        self,
        before: QPixmap,
        after: QPixmap,
        edge_color: str,
        edge_highlight: bool = True,
    ) -> None:
        self._before = before
        self._after = after
        self._edge_color = QColor(edge_color)
        self._edge_color.setAlpha(96)
        self._edge_highlight = edge_highlight
        self._state = None
        self._clip_path = None
        self._crest_path = None

    def set_frame_state(self, state: LiquidFrameState) -> None:
        self._state = state
        self._clip_path = LiquidGeometryEngine.build_clip_path(state)
        self._crest_path = (
            LiquidGeometryEngine.build_wave_crest_path(state) if self._edge_highlight else None
        )
        self.update()

    def paintEvent(self, _event) -> None:
        if self._before is None or self._after is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)

        # 1. 原主题底层（1:1 像素对齐，自动遵循 pixmap 自身 DPR）
        painter.drawPixmap(0, 0, self._before)

        # 2. 新主题揭示层（仅在液体联合轮廓内部呈现）
        if self._clip_path is not None and not self._clip_path.isEmpty():
            painter.save()
            painter.setClipPath(self._clip_path)
            painter.drawPixmap(0, 0, self._after)
            painter.restore()

            # 3. 极克制液面张力微高光线（仅勾勒波峰边，非纯色遮罩）
            if self._crest_path is not None:
                pen = QPen(self._edge_color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(self._crest_path)

        painter.end()


class LiquidThemeController(QObject):
    """受控液体主题揭示控制器（可独立于 XYTD 业务复用到任意 PyQt5 窗口）。"""

    theme_changed = pyqtSignal(str)
    animation_started = pyqtSignal(str, str)
    animation_finished = pyqtSignal(str)

    def __init__(
        self,
        host: QWidget,
        *,
        initial_theme: ThemeMode = THEME_LIGHT,
        config: Optional[LiquidRevealConfig] = None,
        apply_theme_fn: Optional[Callable[[ThemeMode], None]] = None,
        on_theme_change: Optional[Callable[[ThemeMode], None]] = None,
        sound_adapter: Optional[ThemeSoundAdapter] = None,
    ) -> None:
        super().__init__(host)
        self._host = host
        self._theme = normalize_theme(initial_theme)
        self._config = config or LiquidRevealConfig()
        self._apply_theme_fn = apply_theme_fn
        self._on_theme_change = on_theme_change
        self._sound_adapter: ThemeSoundAdapter = sound_adapter or SoftWaterSoundAdapter()

        self._overlay: Optional[_LiquidRevealOverlay] = None
        self._animating = False
        self._origin = QPointF(0.0, 0.0)
        self._progress = 0.0
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(max(8, int(round(1000.0 / max(24, self._config.fps)))))
        self._timer.timeout.connect(self._on_tick)

        self._host.installEventFilter(self)
        self._host.destroyed.connect(self._on_host_destroyed)

    @property
    def theme(self) -> ThemeMode:
        return self._theme

    @property
    def is_animating(self) -> bool:
        return self._animating

    @property
    def progress(self) -> float:
        return self._progress

    @property
    def config(self) -> LiquidRevealConfig:
        return self._config

    def set_config(self, config: LiquidRevealConfig) -> None:
        self._config = config
        self._timer.setInterval(max(8, int(round(1000.0 / max(24, self._config.fps)))))

    def set_sound_options(
        self,
        *,
        enabled: Optional[bool] = None,
        volume: Optional[float] = None,
        adapter: Optional[ThemeSoundAdapter] = None,
    ) -> None:
        cfg = self._config
        self._config = LiquidRevealConfig(
            duration_ms=cfg.duration_ms,
            fps=cfg.fps,
            reduced_motion=cfg.reduced_motion,
            sound_enabled=cfg.sound_enabled if enabled is None else bool(enabled),
            sound_volume=cfg.sound_volume if volume is None else _clamp(float(volume), 0.0, 1.0),
            edge_highlight=cfg.edge_highlight,
        )
        if adapter is not None:
            self._sound_adapter = adapter

    def sync_theme_state(self, theme: ThemeMode) -> None:
        """外部同步受控主题状态（不触发动画）。"""
        self._theme = normalize_theme(theme)

    def toggle(
        self,
        *,
        origin_widget: Optional[QWidget] = None,
        origin_pos: Optional[QPointF] = None,
        animate: bool = True,
    ) -> ThemeMode:
        target = THEME_DARK if self._theme == THEME_LIGHT else THEME_LIGHT
        return self.set_theme(target, origin_widget=origin_widget, origin_pos=origin_pos, animate=animate)

    def _resolve_origin(
        self,
        origin_widget: Optional[QWidget],
        origin_pos: Optional[QPointF],
    ) -> QPointF:
        if origin_pos is not None:
            return QPointF(origin_pos.x(), origin_pos.y())
        if origin_widget is not None:
            bottom_center = origin_widget.mapTo(
                self._host,
                QPoint(origin_widget.width() // 2, origin_widget.height()),
            )
            return QPointF(float(bottom_center.x()), float(bottom_center.y()))
        return QPointF(self._host.width() * 0.5, 28.0)

    def _should_animate(self, animate: bool) -> bool:
        if not animate or self._config.duration_ms <= 0:
            return False
        reduced = (
            self._config.reduced_motion
            if self._config.reduced_motion is not None
            else is_reduced_motion_enabled()
        )
        if reduced:
            return False
        if not self._host.isVisible() or self._host.isMinimized():
            return False
        if self._host.width() < 60 or self._host.height() < 60:
            return False
        return True

    def _commit_theme_only(self, target: ThemeMode) -> None:
        self._theme = target
        if self._apply_theme_fn is not None:
            self._apply_theme_fn(target)
        if self._on_theme_change is not None:
            self._on_theme_change(target)
        self.theme_changed.emit(target)

    def set_theme(
        self,
        target_theme: ThemeMode,
        *,
        origin_widget: Optional[QWidget] = None,
        origin_pos: Optional[QPointF] = None,
        animate: bool = True,
    ) -> ThemeMode:
        target = normalize_theme(target_theme)
        if target == self._theme and not self._animating:
            return self._theme

        previous = self._theme
        if not self._should_animate(animate):
            self.cancel_and_commit()
            self._commit_theme_only(target)
            return target

        # 支持动画中途重复点击：捕获当前半程混合画面作为新的原主题底层，避免跳闪或状态错乱
        was_animating = self._animating and self._overlay is not None and self._overlay.isVisible()
        self._timer.stop()

        # 注意：必须在 updatesEnabled=True 下抓取快照，否则 Qt 会跳过子控件仅绘纯背景；
        # 整个切换与挂载遮罩在同一同步事件帧内完成（不返回事件循环），屏幕不会出现中间态闪烁。
        if was_animating and self._overlay is not None:
            before_pix = self._overlay.grab()
            self._overlay.hide()
        else:
            before_pix = self._host.grab()

        # 实际业务窗口直接切到新主题，保证所有状态/输入/滚动位置原样保留，无重复控件
        self._commit_theme_only(target)
        if self._host.layout() is not None:
            self._host.layout().activate()
        after_pix = self._host.grab()

        if self._overlay is None:
            self._overlay = _LiquidRevealOverlay(self._host)
        self._overlay.setGeometry(self._host.rect())
        palette = get_theme_colors(target)
        self._overlay.configure(
            before=before_pix,
            after=after_pix,
            edge_color=palette.brand_accent,
            edge_highlight=self._config.edge_highlight,
        )
        self._origin = self._resolve_origin(origin_widget, origin_pos)
        self._progress = 0.0
        first_state = LiquidGeometryEngine.compute_state(
            self._host.width(),
            self._host.height(),
            self._origin.x(),
            self._origin.y(),
            0.0,
        )
        self._overlay.set_frame_state(first_state)
        self._overlay.raise_()
        self._overlay.show()
        self._animating = True
        self._host.update()
        self.animation_started.emit(previous, target)

        if self._config.sound_enabled and self._config.sound_volume > 0.0:
            self._sound_adapter.play_reveal(previous, target, self._config.sound_volume)

        self._elapsed.start()
        self._timer.start()
        return target

    def set_progress_for_preview(self, progress: float) -> Optional[LiquidFrameState]:
        """供自动化测试与实机帧审查精确采样指定进度（不破坏正常帧循环）。"""
        if not self._animating or self._overlay is None:
            return None
        self._progress = _clamp(float(progress), 0.0, 1.0)
        state = LiquidGeometryEngine.compute_state(
            self._host.width(),
            self._host.height(),
            self._origin.x(),
            self._origin.y(),
            self._progress,
        )
        self._overlay.set_frame_state(state)
        return state

    def _on_tick(self) -> None:
        if not self._animating or self._overlay is None:
            self._timer.stop()
            return
        duration = max(1, int(self._config.duration_ms))
        p = _clamp(self._elapsed.elapsed() / float(duration), 0.0, 1.0)
        self._progress = p
        state = LiquidGeometryEngine.compute_state(
            self._host.width(),
            self._host.height(),
            self._origin.x(),
            self._origin.y(),
            p,
        )
        self._overlay.set_frame_state(state)
        if p >= 1.0 or state.fully_covered:
            self._finish_animation()

    def _finish_animation(self) -> None:
        self._timer.stop()
        was_animating = self._animating
        self._animating = False
        self._progress = 1.0
        self._dispose_overlay()
        if was_animating:
            self.animation_finished.emit(self._theme)

    def cancel_and_commit(self) -> None:
        """立即安全中止动画并移除遮罩（真实窗体已处于最新目标主题，无状态不一致）。"""
        self._timer.stop()
        was_animating = self._animating
        self._animating = False
        self._progress = 0.0
        self._dispose_overlay()
        if was_animating:
            self.animation_finished.emit(self._theme)

    def _dispose_overlay(self) -> None:
        if self._overlay is not None:
            ov = self._overlay
            self._overlay = None
            ov.hide()
            ov.setParent(None)
            ov.deleteLater()

    def cleanup(self) -> None:
        self.cancel_and_commit()
        try:
            self._host.removeEventFilter(self)
        except RuntimeError:
            pass

    def _on_host_destroyed(self, _obj=None) -> None:
        self._timer.stop()
        self._animating = False
        self._overlay = None

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._host and self._animating:
            etype = event.type()
            if etype in (QEvent.Resize, QEvent.Hide, QEvent.Close, QEvent.Wheel):
                self.cancel_and_commit()
            elif etype == QEvent.WindowStateChange and self._host.isMinimized():
                self.cancel_and_commit()
        return super().eventFilter(obj, event)


def _theme_prefs_path() -> Path:
    override = os.environ.get("XYTD_THEME_PREFS_PATH", "").strip()
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "XYTD_CAM" / "dock_prefs.json"
    return Path.home() / ".xytd_cam_dock.json"


def load_persisted_theme() -> ThemeMode:
    """从本地偏好文件恢复持久化主题（读取失败时回退浅色主题）。"""
    try:
        path = _theme_prefs_path()
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and "theme" in raw:
                return normalize_theme(str(raw.get("theme")))
    except Exception:
        pass
    return THEME_LIGHT


def save_persisted_theme(theme: ThemeMode) -> None:
    """将当前主题合并写入本地偏好文件，保留 dock_side / recent_tools 等其他配置项。"""
    resolved = normalize_theme(theme)
    try:
        path = _theme_prefs_path()
        existing: Dict[str, object] = {}
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                existing = data
        existing["theme"] = resolved
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


class ThemeManager(QObject):
    """XYTD_CAM 全局主题真源：首屏恢复、样式表切换、持久化与多窗体广播。"""

    theme_changed = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._initialized = False

    @property
    def current_theme(self) -> ThemeMode:
        return get_active_theme()

    def init_app_theme(self, app: QApplication, *, force_reload: bool = False) -> ThemeMode:
        """首屏初始化即恢复持久化主题并一次性设置全局 QSS，避免启动闪现错误主题。"""
        if not self._initialized or force_reload:
            saved = load_persisted_theme()
            set_active_theme(saved)
            self._initialized = True
        from .window_utils import apply_app_theme_stylesheet

        theme = apply_app_theme_stylesheet(app, get_active_theme())
        return theme

    def apply_theme(
        self,
        theme: ThemeMode,
        *,
        persist: bool = True,
        app: Optional[QApplication] = None,
    ) -> ThemeMode:
        resolved = set_active_theme(theme)
        self._initialized = True
        if persist:
            save_persisted_theme(resolved)
        qt_app = app if app is not None else QApplication.instance()
        if isinstance(qt_app, QApplication):
            from .window_utils import apply_app_theme_stylesheet

            apply_app_theme_stylesheet(qt_app, resolved)
            for widget in qt_app.topLevelWidgets():
                if widget is not None:
                    widget.update()
        self.theme_changed.emit(resolved)
        return resolved


_THEME_MANAGER: Optional[ThemeManager] = None


def get_theme_manager() -> ThemeManager:
    global _THEME_MANAGER
    if _THEME_MANAGER is None:
        _THEME_MANAGER = ThemeManager()
    return _THEME_MANAGER
