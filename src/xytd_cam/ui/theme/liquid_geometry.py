"""Liquid geometry."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QPainterPath

from .tokens import MOTION


ThemeMode = str


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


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

    duration_ms: int = MOTION.expressive
    fps: int = 60
    reduced_motion: Optional[bool] = None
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


_POOL_START = 0.285
_Contour = Tuple[Tuple[float, float], ...]


def _pool_surface(w: float, h: float, ox: float, p: float) -> Tuple[_Contour, float, float]:
    # --- 阶段 3 & 4：底部积聚与双波叠加液面上涨 ---
    wave_points: List[Tuple[float, float]] = []
    wave_mean_y = h + 24.0
    ripple_t = _clamp((p - 0.295) / 0.36, 0.0, 1.0)

    if p >= _POOL_START:
        # 0.285..0.44 底部积聚成池，0.44..0.97 平稳上涨越过顶边
        if p < 0.44:
            pool_u = _smoothstep(_POOL_START, 0.44, p)
            fill_ratio = 0.085 * pool_u
        else:
            rise_u = _clamp((p - 0.44) / (0.97 - 0.44), 0.0, 1.0)
            # 前慢后稳，末端顺滑收口覆盖顶边
            eased = 0.5 - 0.5 * math.cos(math.pi * rise_u)
            eased = 0.78 * eased + 0.22 * (rise_u ** 1.35)
            fill_ratio = 0.085 + 0.995 * eased

        wave_amp_scale = _smoothstep(_POOL_START, 0.40, p) * (1.0 - _smoothstep(0.87, 0.98, p))
        base_amp = max(7.0, min(18.0, h * 0.024 + w * 0.012)) * wave_amp_scale
        wave_mean_y = h - fill_ratio * (h + 26.0)

        # 池面水平摊开过程（触底初期从撞击点迅速向左右边缘铺满）
        spread_u = _smoothstep(_POOL_START, 0.42, p)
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
    return tuple(wave_points), wave_mean_y, surface_y_at_origin


def _falling_stream(
    w: float, h: float, ox: float, oy: float, p: float, surface_y_at_origin: float, base_r: float,
) -> Tuple[_Contour, _Contour, float]:
    # --- 阶段 1：细长液柱从按钮下方流出（自然摆动 + 粗细变化 + 头部垂坠） ---
    fall_t = _clamp(p / 0.31, 0.0, 1.0)
    fall_eased = 0.22 * fall_t + 0.78 * (fall_t ** 1.8)
    tip_y = oy + (h - oy + 6.0) * fall_eased

    tail_t = _smoothstep(0.45, 0.68, p)
    top_y = oy + max(0.0, surface_y_at_origin - oy) * (tail_t ** 1.55)
    bottom_y = min(tip_y, surface_y_at_origin + 16.0) if p >= _POOL_START else tip_y

    stream_left: List[Tuple[float, float]] = []
    stream_right: List[Tuple[float, float]] = []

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
            elif p >= _POOL_START and s > 0.78:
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
    return tuple(stream_left), tuple(stream_right), tip_y


def _detached_droplets(
    w: float, h: float, ox: float, oy: float, p: float, surface_y_at_origin: float, base_r: float,
) -> Tuple[LiquidDroplet, ...]:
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
    return tuple(droplets)


def _impact_splash(
    w: float, h: float, ox: float, p: float, surface_y_at_origin: float, base_r: float,
) -> Tuple[Tuple[_Contour, ...], Tuple[LiquidDroplet, ...]]:
    droplets: List[LiquidDroplet] = []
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
    return tuple(splash_lobes), tuple(droplets)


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

        # 先求撞击点液面，液柱收口、下落液滴和飞溅均依赖该高度。
        wave_points, wave_mean_y, surface_y = _pool_surface(w, h, ox, p)
        base_r = _clamp(w * 0.022, 4.2, 7.6)
        stream_left, stream_right, tip_y = _falling_stream(w, h, ox, oy, p, surface_y, base_r)
        detached = _detached_droplets(w, h, ox, oy, p, surface_y, base_r)
        splash_lobes, splash = _impact_splash(w, h, ox, p, surface_y, base_r)

        return LiquidFrameState(
            width=w,
            height=h,
            origin_x=ox,
            origin_y=oy,
            progress=p,
            stream_left=stream_left,
            stream_right=stream_right,
            stream_tip_y=tip_y,
            droplets=detached + splash,
            splash_lobes=splash_lobes,
            wave_points=wave_points,
            wave_mean_y=wave_mean_y,
            fully_covered=False,
        )

    @staticmethod
    def build_clip_path(state: LiquidFrameState) -> QPainterPath:
        """以统一顺时针绕序 + Qt.WindingFill 高性能合并液池、液柱、水花与液滴，重叠零反色空洞。"""
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)

        if state.fully_covered:
            path.addRect(QRectF(0.0, 0.0, state.width, state.height))
            return path

        # 1. 底部积聚与持续起伏波浪液面（顺时针 CW：左下 -> 左上 -> 右上 -> 右下）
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
            path.addPath(wave_p)

        # 2. 细长摆动液柱闭合轮廓（顺时针 CW：右侧向下 -> 底部垂坠弧 -> 左侧向上 -> 顶部微拱）
        if len(state.stream_left) >= 2 and len(state.stream_left) == len(state.stream_right):
            stream = QPainterPath()
            left = state.stream_left
            right = state.stream_right
            top_cx = (left[0][0] + right[0][0]) * 0.5
            top_r = max(1.5, abs(right[0][0] - left[0][0]) * 0.5)
            tip_cx = (left[-1][0] + right[-1][0]) * 0.5
            tip_r = max(1.5, abs(right[-1][0] - left[-1][0]) * 0.5)

            n = len(right)
            stream.moveTo(right[0][0], right[0][1])
            stream.lineTo((right[0][0] + right[1][0]) * 0.5, (right[0][1] + right[1][1]) * 0.5)
            for i in range(1, n - 1):
                px, py = right[i]
                nx, ny = right[i + 1]
                stream.quadTo(px, py, (px + nx) * 0.5, (py + ny) * 0.5)
            stream.lineTo(right[-1][0], right[-1][1])
            stream.quadTo(tip_cx, left[-1][1] + tip_r * 1.45, left[-1][0], left[-1][1])
            stream.lineTo((left[-2][0] + left[-1][0]) * 0.5, (left[-2][1] + left[-1][1]) * 0.5)
            for i in range(n - 2, 0, -1):
                px, py = left[i]
                nx, ny = left[i - 1]
                stream.quadTo(px, py, (px + nx) * 0.5, (py + ny) * 0.5)
            stream.lineTo(left[0][0], left[0][1])
            stream.quadTo(top_cx, right[0][1] - top_r * 0.75, right[0][0], right[0][1])
            stream.closeSubpath()
            path.addPath(stream)

        # 3. 贴底飞溅水花弧瓣（按屏幕有向面积强制统一顺时针 CW）
        for lobe in state.splash_lobes:
            if len(lobe) >= 5:
                pts5 = lobe[:5]
                area2 = sum(
                    pts5[i][0] * pts5[(i + 1) % 5][1] - pts5[(i + 1) % 5][0] * pts5[i][1]
                    for i in range(5)
                )
                lp = QPainterPath()
                if area2 >= 0.0:
                    lp.moveTo(pts5[0][0], pts5[0][1])
                    lp.quadTo(pts5[1][0], pts5[1][1], pts5[2][0], pts5[2][1])
                    lp.quadTo(pts5[3][0], pts5[3][1], pts5[4][0], pts5[4][1])
                else:
                    lp.moveTo(pts5[4][0], pts5[4][1])
                    lp.quadTo(pts5[3][0], pts5[3][1], pts5[2][0], pts5[2][1])
                    lp.quadTo(pts5[1][0], pts5[1][1], pts5[0][0], pts5[0][1])
                lp.closeSubpath()
                path.addPath(lp)

        # 4. 分离液滴与飞溅小液滴（Qt addEllipse 与屏幕角度递增采样均为顺时针 CW）
        for drop in state.droplets:
            if drop.rx < 0.6 or drop.ry < 0.6:
                continue
            if abs(drop.angle_deg) < 1.0:
                path.addEllipse(QPointF(drop.x, drop.y), drop.rx, drop.ry)
            else:
                dp = QPainterPath()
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
                path.addPath(dp)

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
