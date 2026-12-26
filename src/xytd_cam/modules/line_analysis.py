"""线宽线距的双路测量、证据核对与分级。"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import lru_cache
import logging
import math
import re
from time import perf_counter
from typing import Optional

from .line_geometry import (
    TOL, WINDOW_SOURCE_LIMIT, FeatureWindows, build_layer, compress_feature_source,
    decompress_feature_source, feature_nets, profile_polygon, _symbol_layer as symbol_outline, valid_net,
)
from shapely.errors import ShapelyError
from shapely.geometry import LineString, Point
from shapely.ops import linemerge, nearest_points

from .line_width import analyze_width
from .line_spacing import SlotVia, analyze_spacing
from .spacing_edges import _column, _drill_span, _linked_layers, _reachable_copper, _reachable_spans, _selected_labels, _vias
from .origin_operations import OriginOperationsService
from ..ui.contracts import LineCheckPlace, LineCheckResult, LineFinding, line_check_level

logger = logging.getLogger(__name__)
LIMIT = 0.040
_ERRORS = (ValueError, KeyError, IndexError, TypeError, ArithmeticError, RuntimeError, OSError, ShapelyError)


@contextmanager
def timed(stats, phase):
    """按本次检查收集阶段耗时，异常退出也保留已用时间。"""
    start = perf_counter()
    try:
        yield
    finally:
        stats[phase + "_ms"] = round((perf_counter() - start) * 1000, 3)


@dataclass
class Inspection:
    job: str
    step: str
    selected: tuple
    boards: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)
    negative: set = field(default_factory=set)
    findings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    empty: list = field(default_factory=list)
    dfm: list = field(default_factory=list)
    profile: object = None
    no_profile: bool = False
    network_uncertain: bool = False
    annular: list = field(default_factory=list)
    annular_count_capped: bool = False
    pth2c: list = field(default_factory=list)
    spacing_limit_mm: Optional[float] = None
    stats: dict = field(default_factory=dict, init=False, repr=False, compare=False)
    _symbols: dict = field(default_factory=dict, init=False, repr=False, compare=False)
    _recheck_src: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def layer_stats(self, name):
        return self.stats.setdefault("layers", {}).setdefault(name, {"selected": name in self.selected})

    def _budget(self, layer):
        board = self.boards.get(layer)
        return max(TOL, getattr(board, "arc_tol", TOL))

    def _build(self, name, client=None, tol=TOL, raw_text=None):
        # 同次检查只读一次实时符号。临界复算从同一份原始轮廓重建，不复用粗算弦线。
        outlines = {}

        def outline(symbol):
            if symbol not in self._symbols:
                if client is None or not re.fullmatch(r"[a-zA-Z0-9_+][a-zA-Z0-9_.+-]*", symbol):
                    raise ValueError(f"自定义焊盘 {symbol} 无法确认轮廓")
                try:
                    with client.command_scope(self.errors):
                        self._symbols[symbol] = client.do_info_text(
                            f"-t symbol -e {self.job}/{symbol} -d FEATURES", units="inch")
                except (RuntimeError, OSError) as exc:
                    raise ValueError(f"自定义焊盘 {symbol} 的实时轮廓读取失败（{exc}）") from exc
            if symbol not in outlines:
                outlines[symbol] = symbol_outline(symbol, self._symbols[symbol], tol)
            return outlines[symbol].copper

        text = self.raw[name] if raw_text is None else raw_text
        board = build_layer(name, text, self.profile, name in self.negative, tol, outline=outline)
        # 旋转、镜像、平移和负片扣除均保留子轮廓的弦高误差。
        budget = max((layer.arc_tol for layer in outlines.values()), default=0.)
        return replace(board, arc_tol=budget) if budget > board.arc_tol else board

    def read(self, client, matrix_layers):
        job, step = self.job, self.step
        try:
            info = client.do_info(f"-t step -e {job}/{step} -d PROF_LENGTH", units="mm")
            length = float(info["gPROF_LENGTH"])
            if not math.isfinite(length) or length < 0:
                raise ValueError("Profile 长度无效")
            if length:
                with client.metric_units(self.errors):
                    edges = OriginOperationsService(client)._profile_geometry(job, step)
                self.profile = profile_polygon(edges)
            else:
                self.no_profile = True
                self.notes.append("未建立 Profile，按整层图形检查")
        except _ERRORS as exc:
            self.errors.append(f"Profile 未确认，整层结果仅供参考（{exc}）")
        try:
            matrix = client.do_info(f"-t matrix -e {job}/matrix -d ROW", units="mm")
        except _ERRORS as exc:
            matrix = {}
            self.errors.append(f"矩阵极性未取得（{exc}）")
        stack = tuple(m.name for m in matrix_layers if m.context == "board" and
                      m.layer_type in ("signal", "mixed", "power_ground") and not m.name.endswith("+++"))
        drills = [m for m in matrix_layers if len(stack) >= 2 and m.context == "board" and m.layer_type == "drill"]
        selected_set = set(self.selected)
        # 预读仅沿矩阵中可能与选层相连的孔跨传播。起止层未知时保守纳入全栈。
        spans = (_drill_span(matrix, m.name, stack) or stack for m in drills)
        candidates, _ = _reachable_spans(selected_set, spans)
        pending = {}

        def load(name, *, defer=False, match_net=None, keep=False):
            layer_stats = self.layer_stats(name)
            try:
                if name in pending:
                    text = pending.pop(name)
                elif name in self.raw:
                    text = self.raw.pop(name)
                else:
                    query = f"-t layer -e {job}/{step}/{name} -d FEATURES"
                    with timed(layer_stats, "features"):
                        text = client.do_info_text(query, units="inch")
                if not isinstance(text, str):
                    raise ValueError("未取得图元原文")
                if defer:
                    pending[name] = text
                    return
                if match_net is not None and not any(map(match_net, feature_nets(text))):
                    if keep:
                        pending[name] = text
                    layer_stats.update(copper_features=0, build_ms=0.0)
                    return
                sign = _column(matrix, name, "polarity")
                if sign not in ("positive", "negative"):
                    self.errors.append(f"{name} 极性未确认，暂按正片分析")
                if sign == "negative":
                    self.negative.add(name)
                with timed(layer_stats, "build"):
                    board = self._build(name, client, raw_text=text)
                layer_stats["copper_features"] = len(board.features)
                self.boards[name] = board
                if name in selected_set:
                    if board.copper.is_empty:
                        self.empty.append(name)
                    else:
                        self._recheck_src[name] = compress_feature_source(text)
            except _ERRORS as exc:
                self.errors.append(f"{name} 铜面读取失败（{exc}）")
                self.network_uncertain = True

        for name in stack:
            if name in candidates:
                load(name, defer=name not in selected_set)
        vias, drill_failed = [], False
        with timed(self.stats, "vias"):
            for m in drills:
                issues = set()
                try:
                    vias.extend(_vias(client, job, step, m.name, matrix, stack, issues=issues))
                except _ERRORS as exc:
                    issues.add(str(exc))
                if issues:
                    drill_failed = True
                    self.network_uncertain = True
                    self.errors.append(f"{m.name} 跨层网络未确认（{'、'.join(sorted(issues))}）")
        # 过孔可达层与选层使用同一精度。单孔末端仅在可能带网络名时参与核对。
        reachable, via_hits = _reachable_copper(selected_set, vias)
        for name in tuple(pending):
            if drill_failed or name in reachable:
                load(name, match_net=valid_net if not drill_failed and via_hits[name] < 2 else None)
            else:
                self.layer_stats(name).update(copper_features=0, build_ms=0.0)
        # 同名只触发建铜。命中层也可能通过未标名的内层相连，需再沿实际孔跨核对。
        omitted = [name for name in stack if name in pending or name not in candidates]
        if omitted:
            try:
                labels = _selected_labels(self.boards, selected_set, vias)
            except _ERRORS as exc:
                self.errors.append(f"跨层网络名未确认（{exc}）")
                self.network_uncertain = True
                labels = set()
            for name in omitted:
                if labels:
                    load(name, match_net=labels.__contains__, keep=bool(via_hits[name]))
                else:
                    self.raw.pop(name, None)
            if labels and pending:
                linked = _linked_layers(self.boards, omitted, labels, vias)
                for name in [n for n in pending if n in linked]:
                    load(name, match_net=valid_net if via_hits[name] < 2 else None)
        # 按矩阵顺序选择网络参照岛，避免建层先后改变同名网络的复核数量或定位。
        self.boards = {name: self.boards[name] for name in stack if name in self.boards}
        self.stats["via_count"] = len(vias)
        if not any(f.net for board in self.boards.values() for f in board.features):
            self.notes.append("无独立网络名基准，按实际铜岛、可确认的金属化孔和原生分类核对连接")
        return vias

    def calculate(self, vias):
        grids = {}
        for name in self.selected:
            if name not in self.boards or name in self.empty:
                continue
            try:
                with timed(self.layer_stats(name), "width"):
                    widths, grids[name], errors = analyze_width(self.boards[name])
                self.findings.extend(widths)
                self.errors.extend(f"{name} {e}" for e in errors)
            except _ERRORS as exc:
                logger.exception("线宽计算失败 %s", name)
                self.errors.append(f"{name} 线宽计算失败（{exc}）")
        try:
            with timed(self.stats, "spacing"):
                gaps, errors = analyze_spacing(self.boards, self.selected, grids, vias, spacing_limit_mm=self.spacing_limit_mm)
            self.findings.extend(gaps)
            self.errors.extend(errors)
        except _ERRORS as exc:
            logger.exception("间距计算失败")
            self.errors.append(f"间距计算失败（{exc}）")

    def _recheck_source(self, layer):
        text = self.raw.get(layer)
        if text is None:
            packed = self._recheck_src.get(layer)
            if packed is None:
                return None
            text = decompress_feature_source(packed)
        if len(text) > WINDOW_SOURCE_LIMIT:
            return FeatureWindows(text)
        return self._build(layer, tol=TOL / 16, raw_text=text).copper

    def _recheck(self, item, fine, location=None):
        """从原始图元缩小弦高预算重建铜面，在测量点附近寻找两侧最近边界。"""
        source = fine(item.layer)
        if source is None:
            return None
        if isinstance(source, FeatureWindows):
            window = source.select(item.x, item.y, max(item.value * 2.0, 0.5))
            copper = self._build(item.layer, tol=TOL / 16, raw_text=window).copper
        else:
            copper = source
        mid = Point(item.x, item.y)
        if copper.is_empty or copper.covers(mid):
            return None
        point = nearest_points(mid, copper)[1]
        mirror = Point(2 * mid.x - point.x, 2 * mid.y - point.y)
        boundary = copper.boundary
        opposite = nearest_points(mirror, boundary)[1]
        if mirror.distance(opposite) > self._budget(item.layer) * 6:
            return None
        gap = point.distance(opposite)
        if gap <= 2*TOL:
            return None
        if item.span:
            return gap
        # 粗算弧边可能有一整段等距弦，旧中点未必仍在精算的最短连线上。
        # 镜像只定位两侧，各取间距 1/4 范围内的原铜边，避免跨到别处的间距。
        reach = gap / 4

        def local_edge(anchor):
            window = anchor.buffer(reach)
            if self.profile is not None:
                window = window.intersection(self.profile)
            edge = boundary.intersection(window)
            if edge.geom_type == "MultiLineString":
                edge = linemerge(edge)
            if edge.geom_type == "LineString" and not edge.is_empty and edge.distance(anchor) < 1e-8:
                return edge

        left, right = local_edge(point), local_edge(opposite)
        if left is None or right is None:
            return None
        p, q = nearest_points(left, right)
        precise = p.distance(q)
        if abs(precise-gap) <= 1e-10:
            return gap
        # 窗口截断最小值，或新连线跨过 Profile 缺口、其他实铜时，不能确认。
        if max(point.distance(p), opposite.distance(q)) >= reach - TOL:
            return None
        connector = LineString([p, q])
        if self.profile is not None and not self.profile.covers(connector):
            return None
        if copper.intersects(LineString([connector.interpolate(1e-8), connector.interpolate(-1e-8)])):
            return None
        if location is not None and not item.index:
            location.update(x=(p.x + q.x)/2, y=(p.y + q.y)/2, p1=(p.x, p.y), p2=(q.x, q.y))
        return precise

    @staticmethod
    def _paired(a, b):
        dx, dy = a.x - b.x, a.y - b.y
        if a.span and a.axis:
            ux, uy = a.axis
            return (abs(dx*ux+dy*uy) <= a.span/2 + 0.0002 and
                    abs(dx*uy-dy*ux) <= 0.0002)
        return math.hypot(dx, dy) <= 0.0002

    def _round_pad_matches(self, native, paired):
        """圆弧离散弦可能使中点横移。只用同一对完整焊盘的解析最近点核实，不放宽位置容差。"""
        board = self.boards.get(native.layer)
        if board is None or native.category != "p2p" or native.value <= 2*TOL:
            return []
        point = Point(native.x, native.y)
        pads = [f for f in board.features if f.geom.distance(point) <= native.value/2 + 3*TOL]
        if len(pads) != 2 or any(f.kind != "P" for f in pads):
            return []
        cores = []
        for pad in pads:
            g = pad.geom
            if g.geom_type != "Polygon" or not g.equals(g.convex_hull):
                return []
            if re.fullmatch(r"r\d+(?:\.\d+)?", pad.symbol, re.I):
                center = g.centroid
                radius = pad.width / 2
                xy = center.coords[0]
                if any(abs(math.dist(xy, p) - radius) > 1e-8 for p in g.exterior.coords):
                    return []
                cores.append((center, radius))
            elif len(g.exterior.coords) == 5:
                cores.append((g, 0.))
            else:
                return []
        (a, r), (b, s) = cores
        if not (r or s):
            return []
        axis = LineString(nearest_points(a, b))
        gap = axis.length - r - s
        if gap <= 0 or abs(gap - native.value) > 3*TOL:
            return []
        mid = axis.interpolate(r + gap / 2)
        if not self._paired(replace(native, x=mid.x, y=mid.y), native):
            return []
        segment = LineString([axis.interpolate(r), axis.interpolate(r + gap)])
        if board.profile is not None and not board.profile.covers(segment):
            return []
        if board.copper.intersects(LineString([segment.interpolate(1e-8), segment.interpolate(-1e-8)])):
            return []
        # 两个中点必须均由这对焊盘支撑，且尺寸差在两侧弦高预算内。
        matches = []
        for i, f in enumerate(self.findings):
            if (i in paired or f.layer != native.layer or f.category != "p2p" or f.span or
                    f.kind not in ("spacing", "same") or abs(f.value-gap) > 2*TOL):
                continue
            probe = Point(f.x, f.y)
            if all(abs(pad.geom.distance(probe)-f.value/2) <= 1e-8 for pad in pads):
                matches.append((i, replace(f, value=gap, x=mid.x, y=mid.y,
                                           p1=segment.coords[0], p2=segment.coords[-1])))
        return matches

    def reconcile(self):
        # 原生核对与门禁复算共用最近两层，避免多层板同时持有所有解压文本或索引。
        fine = lru_cache(maxsize=2)(self._recheck_source)
        limit, paired = self.spacing_limit_mm, set()
        for native in self.dfm:
            # 快照只有中点，无图元 ID。要求同层、唯一且同位置，不能把邻近另一处合并。
            matches = [(i, f) for i, f in enumerate(self.findings)
                       if f.kind in ("spacing", "same") and f.layer == native.layer
                       and self._paired(f, native) and i not in paired]
            if not matches:
                matches = self._round_pad_matches(native, paired)
            if len(matches) != 1:
                board = self.boards.get(native.layer)
                point = Point(native.x, native.y)
                if board and board.copper.contains(point) and board.copper.boundary.distance(point) > TOL * 3:
                    self.notes.append(f"{native.layer} {native.category} 测量点位于实铜内部，已排除")
                    continue
                self.findings.append(replace(native, kind="review", note="原生测量未能与唯一铜面间距配对"))
                continue
            i, item = matches[0]
            paired.add(i)
            if item.kind == "same":
                self.findings.append(replace(native, kind="review", note="原生异网与几何同网判定冲突"))
                continue
            budget = self._budget(item.layer)
            if abs(item.value - native.value) > budget * 3 or (
                    limit is not None and (item.value < limit) != (native.value < limit)):
                precise = self._recheck(item, fine)
                reason = f"原生 {native.value:.7f} mm，几何 {item.value:.7f} mm"
                if precise is None or abs(precise-item.value) > budget * 4:
                    self.findings[i] = replace(item, kind="review", note=reason+"，复算未确认")
                    continue
                item = replace(item, value=precise, note=reason+f"，复算 {precise:.8f} mm")
            p = ([tuple(c + d for c, d in zip(pt, (native.x - item.x, native.y - item.y)))
                  for pt in (item.p1, item.p2)] if item.p1 and item.p2 else [(), ()])
            self.findings[i] = replace(item, category=native.category, source="Genesis + 几何验证",
                                       index=native.index, x=native.x, y=native.y, p1=p[0], p2=p[1])
        for i, f in enumerate(self.findings):
            if f.kind not in ("spacing", "same"):
                continue
            if self.network_uncertain and f.kind == "spacing" and not f.index:
                self.findings[i] = replace(f, kind="review", note="未确认跨层网络归属")
                continue
            budget = self._budget(f.layer)
            if limit is not None and abs(f.value - limit) <= budget * 4:
                location = {}
                precise = self._recheck(f, fine, location)
                if precise is None or abs(precise-f.value) > budget * 4 or (
                        1e-10 < abs(precise - limit) <= TOL / 4):
                    self.findings[i] = replace(f, kind="review", note=f.note+" 临界值需复核")
                    continue
                f = replace(f, value=limit if abs(precise-limit) <= 1e-10 else precise, **location)
            if limit is not None and f.value < limit:
                f = replace(f, kind="limit" if f.kind == "spacing" else "same_limit")
            self.findings[i] = f
        self._recheck_src.clear()

    def result(self, labels, threshold, raw=""):
        try:
            with timed(self.stats, "reconcile"):
                self.reconcile()
        except _ERRORS as exc:
            logger.exception("高精度核验失败")
            self.errors.append(f"高精度核验未完成（{exc}）")
            self.findings = [replace(f, kind="review") if f.kind in ("spacing", "same") else f
                             for f in self.findings]

        def finite(item):
            return all(math.isfinite(v) for v in (item.value, item.x, item.y, item.span))

        def order(item):
            return item.value, item.layer, item.x, item.y

        def place_of(item):
            ok = (len(item.p1) == 2 and len(item.p2) == 2
                  and all(math.isfinite(v) for v in (*item.p1, *item.p2))
                  and math.dist(item.p1, item.p2) > 1e-9)
            ends = tuple(f"{v:.7f}" for v in (*item.p1, *item.p2)) if ok else ("", "", "", "")
            return LineCheckPlace(labels.get(item.category, item.category), item.layer,
                                  f"{item.x:.7f}", f"{item.y:.7f}", item.index, self.job, self.step,
                                  f"{item.value:.9f}", f"{item.span:.7f}", *ends)

        findings = []
        for item in sorted(self.findings, key=order):
            if not finite(item):
                self.errors.append(f"{item.layer} 非有限测量数据")
                continue
            findings.append(LineFinding(item.kind, item.category, place_of(item), item.source, item.note))
        kinds = {f.kind for f in findings}
        states = []
        if kinds & {"limit", "short"}:
            states.append("制程异常")
        if "short" in kinds:
            states.append("网络短路")
        if kinds & {"review", "acid"} or any(f.category == "unknown" and f.kind != "short" for f in findings):
            states.append("待复核")
        if self.errors or len(self.empty) == len(self.selected):
            states.append("检查不完整")
        states = tuple(states) or ("检查通过",)

        def _summarize_places(places):
            if not places:
                return "", 0, LineCheckPlace()
            value = float(places[0].size_mm)
            # 位置尺寸固定九位小数，排除二进制相减使恰好 1e-8 的差值落入同值范围。
            count = sum(round(abs(float(p.size_mm) - value), 9) < 1e-8 for p in places)
            return (f"{value:.3f}" if value >= 0.001 else places[0].size_mm), count, places[0]

        spacing, sc, sp = _summarize_places([f.place for f in findings if f.kind in ("spacing", "limit")])
        width, wc, wp = _summarize_places([f.place for f in findings if f.kind == "width"])
        valid = (f for f in self.annular if finite(f) and f.value > 0)
        annular, ac, ap = _summarize_places([place_of(f) for f in sorted(valid, key=order)])
        if self.annular_count_capped and annular:
            ac = 0
        valid_pth2c = (f for f in self.pth2c if finite(f) and f.value > 0)
        pth2c, _, pp = _summarize_places([place_of(f) for f in sorted(valid_pth2c, key=order)])
        banner = " · ".join(states)
        if self.empty:
            self.notes.append("空层：" + "、".join(self.empty))
        notes = tuple(dict.fromkeys(self.errors + self.notes))
        message = [f"{self.step}：{banner}", f"最小线宽 {width or '—'} mm，最小线距 {spacing or '—'} mm"]
        if annular:
            message.append(f"最小孔环尺寸 {annular} mm")
        if pth2c:
            message.append(f"PTH to Copper {pth2c} mm")
        if raw:
            message.append(f"Genesis 回显：{raw}")
        message.extend(notes)
        no_trace = tuple(name for name in self.selected if name in self.boards and name not in self.empty
                         and not any(f.kind == "width" and f.layer == name for f in self.findings))
        return LineCheckResult(True, self.step, self.selected, spacing, sc, width, wc,
                               raw_text=raw, notes=notes, message="\n".join(message),
                               spacing_place=sp, width_place=wp, empty_layers=tuple(self.empty), no_trace_layers=no_trace,
                               spacing_threshold_mm=threshold, warning_banner=banner,
                               warning_level=line_check_level(states), findings=tuple(findings), states=states,
                               min_annular=annular, min_annular_count=ac, annular_place=ap,
                               min_pth2c=pth2c, pth2c_place=pp, spacing_limit_mm=self.spacing_limit_mm)
