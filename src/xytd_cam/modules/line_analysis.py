"""线宽线距的双路测量、证据核对与分级。"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import logging
import math

from .line_geometry import Finding, TOL, aperture, build_layer, profile_polygon, _rows, _xy
from shapely.errors import ShapelyError
from shapely.geometry import Point
from shapely.ops import nearest_points

from .line_width import analyze_width
from .line_spacing import analyze_spacing
from .origin_operations import OriginOperationsService
from .slot_add_one import parse_tool_rows
from ..ui.contracts import LineCheckPlace, LineCheckResult, LineFinding

logger = logging.getLogger(__name__)
LIMIT = 0.040
_ERRORS = (ValueError, KeyError, IndexError, TypeError, ArithmeticError, RuntimeError, OSError, ShapelyError)


def _column(matrix, name, key):
    names = matrix.get("gROWname", ())
    values = matrix.get("gROW" + key, ())
    if isinstance(names, list) and isinstance(values, list) and name in names:
        index = names.index(name)
        if index < len(values):
            return values[index].strip().lower()
    return ""


def _vias(client, job, step, drill, matrix, stack):
    path = f"-t layer -e {job}/{step}/{drill}"
    raw = client.do_info_text(path + " -d FEATURES", units="inch")
    if not raw.strip():
        return []
    tools = parse_tool_rows(client.do_info(path + " -d TOOL -o break_sr", units="mm"))
    lower = [n.lower() for n in stack]
    start = _column(matrix, drill, "drill_start")
    end = _column(matrix, drill, "drill_end")
    if not start and not end and len(stack) == 2:
        start, end = lower
    vias = []
    for kind, row in _rows(raw):
        if kind != "P" or row[4] != "P" or not row[3].startswith("r"):
            raise ValueError("有非圆孔或负片孔，跨层连接未确认")
        diameter = aperture(row[3])[1]
        types = {t.type.lower() for t in tools if any(
            abs(size - diameter * 1000) < 0.51 for size in (t.tool.finish_size_um, t.tool.drill_size_um))}
        if types and types <= {"nplate", "nplated", "non-plated", "nonplated"}:
            continue
        if not types or not types <= {"plate", "plated", "via"}:
            raise ValueError("金属化属性缺失或同径刀具冲突")
        if start not in lower or end not in lower or start == end:
            raise ValueError("钻孔起止层未确认")
        i, j = sorted((lower.index(start), lower.index(end)))
        vias.append((*_xy(row), diameter, stack[i:j+1]))
    return vias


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
        for name in stack:
            try:
                sign = _column(matrix, name, "polarity")
                if sign not in ("positive", "negative"):
                    self.errors.append(f"{name} 极性未确认，暂按正片分析")
                if sign == "negative":
                    self.negative.add(name)
                query = f"-t layer -e {job}/{step}/{name} -d FEATURES"
                if name not in self.raw:
                    self.raw[name] = client.do_info_text(query, units="inch")
                if self.raw[name] is None:
                    self.network_uncertain = True
                    continue
                board = build_layer(name, self.raw[name], self.profile, name in self.negative)
                self.boards[name] = board
                if board.copper.is_empty and name in self.selected:
                    self.empty.append(name)
            except _ERRORS as exc:
                self.errors.append(f"{name} 铜面读取失败（{exc}）")
                self.network_uncertain = True
        vias = []
        if len(stack) > 1:
            for m in matrix_layers:
                if m.context == "board" and m.layer_type == "drill":
                    try:
                        vias.extend(_vias(client, job, step, m.name, matrix, stack))
                    except _ERRORS as exc:
                        self.network_uncertain = True
                        self.errors.append(f"{m.name} 跨层网络未确认（{exc}）")
        if not any(f.net for board in self.boards.values() for f in board.features):
            self.notes.append("无独立网络名基准，按实际铜岛、可确认的金属化孔和原生分类核对连接")
        return vias

    def calculate(self, vias):
        grids = {}
        for name in self.selected:
            if name not in self.boards or name in self.empty:
                continue
            try:
                widths, grids[name], errors = analyze_width(self.boards[name])
                self.findings.extend(widths)
                self.errors.extend(f"{name} {e}" for e in errors)
            except _ERRORS as exc:
                logger.exception("线宽计算失败 %s", name)
                self.errors.append(f"{name} 线宽计算失败（{exc}）")
        try:
            gaps, errors = analyze_spacing(self.boards, self.selected, grids, vias)
            self.findings.extend(gaps)
            self.errors.extend(errors)
        except _ERRORS as exc:
            logger.exception("间距计算失败")
            self.errors.append(f"间距计算失败（{exc}）")

    def _recheck(self, item, fine):
        """从原始图元缩小弦高预算重建铜面，在测量点附近寻找两侧最近边界。"""
        if item.layer not in self.raw:
            return None
        if item.layer not in fine:
            fine[item.layer] = build_layer(item.layer, self.raw[item.layer], self.profile,
                                           item.layer in self.negative, tol=TOL / 16)
        copper = fine[item.layer].copper
        mid = Point(item.x, item.y)
        if copper.is_empty or copper.covers(mid):
            return None
        point = nearest_points(mid, copper)[1]
        mirror = Point(2 * mid.x - point.x, 2 * mid.y - point.y)
        opposite = nearest_points(mirror, copper.boundary)[1]
        if mirror.distance(opposite) > TOL * 6:
            return None
        return point.distance(opposite)

    @staticmethod
    def _paired(a, b):
        dx, dy = a.x - b.x, a.y - b.y
        if a.span and a.axis:
            ux, uy = a.axis
            return (abs(dx*ux+dy*uy) <= a.span/2 + 0.0002 and
                    abs(dx*uy-dy*ux) <= 0.0002)
        return math.hypot(dx, dy) <= 0.0002

    def reconcile(self):
        fine = {}
        paired = set()
        for native in self.dfm:
            # 快照只有中点，无图元 ID。要求同层、唯一且同位置，不能把邻近另一处合并。
            matches = [(i, f) for i, f in enumerate(self.findings)
                       if f.kind in ("spacing", "same") and f.layer == native.layer
                       and self._paired(f, native) and i not in paired]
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
            if abs(item.value - native.value) > TOL * 3 or (item.value < LIMIT) != (native.value < LIMIT):
                precise = self._recheck(item, fine)
                reason = f"原生 {native.value:.7f} mm，几何 {item.value:.7f} mm"
                if precise is None or abs(precise-item.value) > TOL * 4:
                    self.findings[i] = replace(item, kind="review", note=reason+"，复算未确认")
                    continue
                item = replace(item, value=precise, note=reason+f"，复算 {precise:.8f} mm")
            self.findings[i] = replace(item, category=native.category, source="Genesis + 几何验证",
                                       index=native.index, x=native.x, y=native.y)
        for i, f in enumerate(self.findings):
            if f.kind not in ("spacing", "same"):
                continue
            if self.network_uncertain and f.kind == "spacing" and not f.index:
                self.findings[i] = replace(f, kind="review", note="未确认跨层网络归属")
                continue
            if abs(f.value - LIMIT) <= TOL * 4:
                precise = self._recheck(f, fine)
                if precise is None or abs(precise-f.value) > TOL * 4 or (
                        1e-10 < abs(precise - LIMIT) <= TOL / 4):
                    self.findings[i] = replace(f, kind="review", note=f.note+" 临界值需复核")
                    continue
                f = replace(f, value=LIMIT if abs(precise-LIMIT) <= 1e-10 else precise)
            if f.value < LIMIT:
                f = replace(f, kind="limit" if f.kind == "spacing" else "same_limit")
            self.findings[i] = f

    def result(self, labels, threshold, raw=""):
        try:
            self.reconcile()
        except _ERRORS as exc:
            logger.exception("高精度核验失败")
            self.errors.append(f"高精度核验未完成（{exc}）")
            self.findings = [replace(f, kind="review") if f.kind in ("spacing", "same") else f
                             for f in self.findings]
        findings = []
        for item in sorted(self.findings, key=lambda f: (f.value, f.layer, f.x, f.y)):
            if not all(math.isfinite(v) for v in (item.value, item.x, item.y, item.span)):
                self.errors.append(f"{item.layer} 非有限测量数据")
                continue
            place = LineCheckPlace(labels.get(item.category, item.category), item.layer,
                                   f"{item.x:.7f}", f"{item.y:.7f}", item.index, self.job, self.step,
                                   f"{item.value:.9f}", f"{item.span:.7f}")
            findings.append(LineFinding(item.kind, item.category, place, item.source, item.note))
        kinds = {f.kind for f in findings}
        states = []
        if kinds & {"limit", "same_limit", "short"}:
            states.append("制程异常")
        if "short" in kinds:
            states.append("网络短路")
        if kinds & {"review", "acid"} or any(f.category == "unknown" and f.kind != "short" for f in findings):
            states.append("待复核")
        if self.errors or len(self.empty) == len(self.selected):
            states.append("检查不完整")
        if not states:
            states.append("检查通过")

        def minimum(kind):
            group = [f.place for f in findings if f.kind == kind]
            if not group:
                return "", 0, LineCheckPlace()
            value = float(group[0].size_mm)
            count = sum(abs(float(p.size_mm) - value) < 1e-8 for p in group)
            return (f"{value:.3f}" if value >= 0.001 else group[0].size_mm), count, group[0]

        spacing, sc, sp = minimum("spacing")
        width, wc, wp = minimum("width")
        banner = " · ".join(states)
        if self.empty:
            self.notes.append("空层：" + "、".join(self.empty))
        notes = tuple(dict.fromkeys(self.errors + self.notes))
        message = [f"{self.step}：{banner}", f"最小线宽 {width or '—'} mm，正常最小线距 {spacing or '—'} mm"]
        if raw:
            message.append(f"Genesis 回显：{raw}")
        message.extend(notes)
        no_trace = tuple(name for name in self.selected if name in self.boards and name not in self.empty
                         and not any(f.kind == "width" and f.layer == name for f in self.findings))
        return LineCheckResult(True, self.step, self.selected, spacing, sc, width, wc,
                               raw_text=raw, notes=notes, message="\n".join(message),
                               spacing_place=sp, width_place=wp, empty_layers=tuple(self.empty), no_trace_layers=no_trace,
                               spacing_threshold_mm=threshold, warning_banner=banner,
                               warning_level="danger" if self.errors or "制程异常" in states else
                               "warn" if "待复核" in states else "", findings=tuple(findings), states=tuple(states))
