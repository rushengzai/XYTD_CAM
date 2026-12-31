"""Char edit fake."""

from __future__ import annotations

import copy
import re
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.char_geometry import rotate_coords_cw
from xytd_cam.contracts import LayerMeta


@dataclass
class _SimFeature:
    kind: str  # "T" | "L" | "P" | "S" | "A"
    coords: Tuple[float, ...]  # L: (xs, ys, xe, ye); T/P: (x, y); S: (x0, y0, x1, y1, ...)
    symbol: str
    broken: bool = False
    tag: str = ""  # 标识来源字符或背景丝印
    text_angle: float = 0.0
    text: str = "TXT"
    x_size: float = 1.0
    y_size: float = 1.0
    w_factor: float = 1.0

    def points(self) -> Tuple[Tuple[float, float], ...]:
        if self.kind in ("L", "S"):
            return tuple((self.coords[i], self.coords[i + 1]) for i in range(0, len(self.coords) - 1, 2))
        return ((self.coords[0], self.coords[1]),)

    def inside_rect(self, x1: float, y1: float, x2: float, y2: float) -> bool:
        xmin, xmax = min(x1, x2), max(x1, x2)
        ymin, ymax = min(y1, y2), max(y1, y2)
        if self.kind == "S":
            radius = 0.0
        else:
            match = re.fullmatch(r"[rs]([0-9]+(?:\.[0-9]+)?)", self.symbol)
            radius = float(match.group(1)) / 2000.0 if match else 0.0
        # 消除十进制边界转为浮点后的舍入误差，远小于命令的 6 位小数精度。
        eps = 1e-12
        return all(
            xmin - eps <= px - radius and px + radius <= xmax + eps
            and ymin - eps <= py - radius and py + radius <= ymax + eps
            for px, py in self.points()
        )

    def to_feature_line(self, index: int) -> str:
        if self.kind == "A":
            coords = " ".join(f"{value:.6f}" for value in self.coords)
            return f"#{index} #A {coords} {self.symbol} P 0 Y"
        if self.kind == "L":
            xs, ys, xe, ye = self.coords
            return f"#{index} #L {xs:.6f} {ys:.6f} {xe:.6f} {ye:.6f} {self.symbol} P 0"
        if self.kind == "S":
            pts = self.points()
            lines = [f"#{index} #S P 0", f"#OB {pts[0][0]:.6f} {pts[0][1]:.6f} I"]
            for px, py in pts[1:]:
                lines.append(f"#OS {px:.6f} {py:.6f}")
            if pts[-1] != pts[0]:
                lines.append(f"#OS {pts[0][0]:.6f} {pts[0][1]:.6f}")
            lines.extend(["#OE", "#SE"])
            return "\n".join(lines)
        if self.kind == "T":
            x, y = self.coords
            return (
                f"#{index} #T {x:.6f} {y:.6f} {self.symbol} P {self.text_angle:g} N "
                f"{self.x_size:g} {self.y_size:g} {self.w_factor:g} '{self.text}' 1"
            )
        x, y = self.coords
        return f"#{index} #{self.kind} {x:.6f} {y:.6f} {self.symbol} P 0"


def _make_surface_char(
    xmin: float, ymin: float, width: float, height: float, tag: str = "",
) -> _SimFeature:
    """用单个闭合矩形面模拟 surface 属性字符。"""
    xmax = xmin + width
    ymax = ymin + height
    return _SimFeature("S", (xmin, ymin, xmax, ymin, xmax, ymax, xmin, ymax), "", broken=True, tag=tag)


def _make_rect_char_lines(
    xmin: float, ymin: float, width: float, height: float, symbol: str = "r100", tag: str = "",
) -> List[_SimFeature]:
    """用 4 条闭合连通线段模拟打散后的单个字符（如 '0'/'口'）。"""
    xmax = xmin + width
    ymax = ymin + height
    return [
        _SimFeature("L", (xmin, ymin, xmax, ymin), symbol, broken=True, tag=tag),
        _SimFeature("L", (xmax, ymin, xmax, ymax), symbol, broken=True, tag=tag),
        _SimFeature("L", (xmax, ymax, xmin, ymax), symbol, broken=True, tag=tag),
        _SimFeature("L", (xmin, ymax, xmin, ymin), symbol, broken=True, tag=tag),
    ]


class _SimGenesisClient(GenesisClient):
    """高保真 Genesis 几何选区模拟器：真实维护选区累加、缩放、平移与层复制。"""

    def __init__(
        self,
        *,
        job: str = "job1",
        step: str = "edit",
        work_layer: str = "gto",
        layers: Tuple[str, ...] = ("gto", "gbo", "gko"),
        selected_source_features: Optional[List[_SimFeature]] = None,
        broken_features: Optional[List[_SimFeature]] = None,
        extra_unselected_features: Optional[List[_SimFeature]] = None,
    ) -> None:
        self.calls: List[Tuple[str, dict]] = []
        self.active_job = job
        self.active_step = step
        self.work_layer = work_layer
        self.layers: Dict[str, List[_SimFeature]] = {name: [] for name in layers}
        self.affected: List[str] = [work_layer] if work_layer else []
        self.displayed: List[str] = [work_layer] if work_layer else []
        self.units = "mm"

        # 原始未打散文字（位于 work_layer 中，初始处于用户框选状态）
        if selected_source_features is None:
            selected_source_features = [
                _SimFeature("T", (1.0, 1.0), "standard", broken=False, tag="orig_text"),
            ]
        # 模拟 sel_break 打散 src 后的连通笔画（默认 3 个 X 方向密排 0.2mm 字距字符，原高 0.4mm）
        if broken_features is None:
            broken_features = (
                _make_rect_char_lines(1.0, 1.0, 0.3, 0.4, "r50", tag="C1")
                + _make_rect_char_lines(1.5, 1.0, 0.3, 0.4, "r50", tag="C2")
                + _make_rect_char_lines(2.0, 1.0, 0.3, 0.4, "r50", tag="C3")
            )
        self._broken_template = broken_features

        if work_layer and work_layer in self.layers:
            self.layers[work_layer].extend(copy.deepcopy(selected_source_features))
            if extra_unselected_features:
                self.layers[work_layer].extend(copy.deepcopy(extra_unselected_features))

        # selected_ids: {(layer_name, index)}，初始仅选中原始文字
        self._selected: List[Tuple[str, int]] = [
            (work_layer, idx)
            for idx in range(len(selected_source_features))
        ] if work_layer else []

        self._area_points: List[Tuple[float, float]] = []
        self._filter_types: Optional[set] = None
        self.fail_delete_layers: bool = False
        self.fail_ref_match: bool = False
        self.fail_metric_restore: bool = False
        self.units_restored: bool = False

    def _active_targets(self) -> List[str]:
        if self.affected:
            return list(self.affected)
        return [self.work_layer] if self.work_layer else []

    def get_active_context(self, *, live: bool = False) -> Tuple[str, str]:
        self.calls.append(("get_active_context", {"live": live}))
        return self.active_job, self.active_step

    def resolve_context(self, job=None, step=None, **kwargs):
        return (job or self.active_job, step or self.active_step)

    def list_steps(self, job):
        return ("orig", "edit", "pnl")

    def list_layers(self, job, **kwargs):
        return tuple(LayerMeta(name, "board", "silk_screen", "top") for name in self.layers)

    @contextmanager
    def metric_units(self, errors=None, *, guard=None):
        if guard:
            guard()
        self.calls.append(("metric_units_enter", {}))
        try:
            yield
        finally:
            if guard:
                guard()
            self.units_restored = True
            self.calls.append(("metric_units_exit", {}))
            if self.fail_metric_restore and errors is not None:
                errors.append("恢复 Genesis 单位 inch 失败：模拟错误")

    @contextmanager
    def preserve_editor_state(self, errors=None, **kwargs):
        snap_work = self.work_layer
        snap_affected = list(self.affected)
        snap_displayed = list(self.displayed)
        self.calls.append(("preserve_editor_state_enter", {"work": snap_work}))
        try:
            yield
        finally:
            self.work_layer = snap_work
            self.affected = snap_affected
            self.displayed = snap_displayed
            self.calls.append(("preserve_editor_state_exit", {"work": snap_work}))

    @contextmanager
    def isolated_layer_scope(self, layers, *, work_layer=None, clear_selection=True, restore_state=True, errors=None, **kwargs):
        targets = (layers,) if isinstance(layers, str) else tuple(layers)
        self.calls.append(("isolated_layer_scope_enter", {"layers": targets, "work_layer": work_layer}))
        self.affected = list(targets)
        if work_layer:
            self.work_layer = work_layer
        if clear_selection:
            self._selected.clear()
        try:
            yield
        finally:
            if clear_selection:
                self._selected.clear()
            if not restore_state:
                self.affected = []
            self.calls.append(("isolated_layer_scope_exit", {"layers": targets}))

    def delete_layers_quietly(self, layers, *, known_existing=None):
        names = [name for name in layers if name]
        if known_existing is not None:
            existing = set(known_existing)
            names = [name for name in names if name in existing]
        self.calls.append(("delete_layers_quietly", {"layers": tuple(names)}))
        if self.fail_delete_layers:
            return [f"删除图层 {names[0]}：模拟锁定失败"] if names else []
        for name in names:
            self.layers.pop(name, None)
        return []

    def do_info_text(self, args: str, units: Optional[str] = "mm") -> str:
        self.calls.append(("do_info_text", {"args": args, "units": units}))
        layer_name = args.split("-e", 1)[1].strip().split()[0].rsplit("/", 1)[-1]
        feats = self.layers.get(layer_name, [])
        if "-o select" in args:
            feats = [feats[idx] for layer, idx in self._selected if layer == layer_name]
        return "\n".join(feat.to_feature_line(idx + 1) for idx, feat in enumerate(feats))

    def do_info(self, args, units="mm"):
        if "-d FEAT_HIST" not in args:
            raise AssertionError(args)
        layer = args.split("-e ", 1)[1].split()[0].rsplit("/", 1)[1]
        return {"gFEAT_HISTtotal": str(len(self.layers[layer]))}

    def com(self, command: str, **params):
        self.calls.append((command, dict(params)))

        if command == "get_work_layer":
            return "0", self.work_layer

        if command == "get_affect_layer":
            return "0", " ".join(self.affected)

        if command == "get_select_count":
            return "0", str(len(self._selected))

        if command == "get_units":
            return "0", self.units

        if command == "clear_layers":
            self._selected.clear()
            self.affected.clear()
            return "0", ""

        if command == "display_layer":
            name = str(params.get("name", ""))
            if name and name not in self.displayed:
                self.displayed.append(name)
            return "0", ""

        if command == "work_layer":
            self.work_layer = str(params.get("name", ""))
            return "0", ""

        if command == "affected_layer":
            mode = params.get("mode")
            affected = params.get("affected")
            name = str(params.get("name", ""))
            if mode == "all" and affected == "no":
                self.affected.clear()
            elif mode == "single" and name:
                if affected == "yes" and name not in self.affected:
                    self.affected.append(name)
                elif affected == "no" and name in self.affected:
                    self.affected.remove(name)
            return "0", ""

        if command == "create_layer":
            name = str(params.get("layer", ""))
            if name in self.layers:
                return "133001", "exists"
            self.layers[name] = []
            return "0", ""

        if command.startswith("filter_"):
            return self._filter_command(command, params)
        if command in ("sel_transform", "sel_move"):
            return self._transform_command(command, params)
        return self._selection_command(command, params)

    def _filter_command(self, command, params):
        if command == "filter_reset":
            self._filter_types = None
            return "0", ""

        if command == "filter_set":
            raw_types = str(params.get("feat_types", "")).strip().lower()
            if raw_types:
                mapping = {"line": "L", "pad": "P", "arc": "A", "surface": "S", "text": "T"}
                self._filter_types = {mapping[t] for t in raw_types.split(";") if t in mapping}
            return "0", ""

        if command == "filter_area_strt":
            self._area_points = []
            return "0", ""

        if command == "filter_area_xy":
            self._area_points.append((float(params["x"]), float(params["y"])))
            return "0", ""

        if command == "filter_area_end":
            area_type = str(params.get("area_type", "rectangle")).lower()
            if area_type == "none":
                for layer in self._active_targets():
                    for idx, feat in enumerate(self.layers.get(layer, [])):
                        if self._filter_types is not None and feat.kind not in self._filter_types:
                            continue
                        pair = (layer, idx)
                        if pair not in self._selected:
                            self._selected.append(pair)
            elif len(self._area_points) >= 2:
                (x1, y1), (x2, y2) = self._area_points[0], self._area_points[1]
                # 真实模拟 Genesis：不主动清旧选区，把新命中图元累加进 self._selected！
                for layer in self._active_targets():
                    for idx, feat in enumerate(self.layers.get(layer, [])):
                        if self._filter_types is not None and feat.kind not in self._filter_types:
                            continue
                        if feat.inside_rect(x1, y1, x2, y2):
                            pair = (layer, idx)
                            if pair not in self._selected:
                                self._selected.append(pair)
            return "0", ""

        return "0", ""

    def _transform_command(self, command, params):
        if command == "sel_transform" and params.get("oper") == "scale":
            ax = float(params["x_anchor"])
            ay = float(params["y_anchor"])
            sx = float(params["x_scale"])
            sy = float(params["y_scale"])
            for layer, idx in self._selected:
                feat = self.layers[layer][idx]
                feat.coords = tuple(
                    (ay + (v - ay) * sy) if i % 2 else (ax + (v - ax) * sx)
                    for i, v in enumerate(feat.coords)
                )
            return "0", ""

        if command == "sel_transform" and params.get("oper") == "rotate":
            ax = float(params["x_anchor"])
            ay = float(params["y_anchor"])
            angle = float(params["angle"])
            if angle < 0.0 or angle > 360.0:
                return "8003", f"illegal rotate angle {angle}"
            for layer, idx in self._selected:
                feat = self.layers[layer][idx]
                feat.coords = rotate_coords_cw(feat.coords, ax, ay, angle)
            return "0", ""

        if command == "sel_move":
            dx = float(params.get("dx", 0.0))
            dy = float(params.get("dy", 0.0))
            for layer, idx in self._selected:
                feat = self.layers[layer][idx]
                feat.coords = tuple(
                    (v + dy) if i % 2 else (v + dx)
                    for i, v in enumerate(feat.coords)
                )
            return "0", ""

        return "0", ""

    def _selection_command(self, command, params):
        if command == "sel_clear_feat":
            self._selected.clear()
            return "0", ""

        if command == "sel_copy_other":
            target = str(params.get("target_layer", ""))
            if target not in self.layers:
                return "133009", "target missing"
            if self._selected:
                copied = [copy.deepcopy(self.layers[layer][idx]) for layer, idx in self._selected]
            else:
                # 当无显式选区但存在受影响层时，Genesis 复制受影响层全部图元
                copied = []
                for layer in self._active_targets():
                    copied.extend(copy.deepcopy(self.layers.get(layer, [])))
            if not copied:
                return "133009", "nothing to copy"
            self.layers[target].extend(copied)
            return "0", ""

        if command == "sel_break":
            for layer in self._active_targets():
                feats = self.layers.get(layer, [])
                if any(f.kind == "T" for f in feats):
                    self.layers[layer] = copy.deepcopy(self._broken_template)
            return "0", ""

        if command == "sel_change_sym":
            sym = str(params.get("symbol", ""))
            targets = self._active_targets()
            if self._selected:
                for layer, idx in self._selected:
                    if self.layers[layer][idx].kind != "S":
                        self.layers[layer][idx].symbol = sym
            else:
                for layer in targets:
                    for feat in self.layers.get(layer, []):
                        if feat.kind != "S":
                            feat.symbol = sym
            return "0", ""

        if command == "sel_ref_feat":
            self._selected.clear()
            if self.fail_ref_match:
                return "0", ""
            ref_layer = str(params.get("layers", ""))
            ref_tags = {f.tag for f in self.layers.get(ref_layer, [])}
            for layer in self._active_targets():
                for idx, feat in enumerate(self.layers.get(layer, [])):
                    if feat.tag in ref_tags:
                        self._selected.append((layer, idx))
            return "0", ""

        if command == "sel_reverse":
            current = set(self._selected)
            self._selected = [
                (layer, idx)
                for layer in self._active_targets()
                for idx in range(len(self.layers.get(layer, [])))
                if (layer, idx) not in current
            ]
            return "0", ""

        if command == "sel_delete":
            by_layer: Dict[str, set] = {}
            for layer, idx in self._selected:
                by_layer.setdefault(layer, set()).add(idx)
            for layer, indices in by_layer.items():
                self.layers[layer] = [
                    feat for idx, feat in enumerate(self.layers.get(layer, []))
                    if idx not in indices
                ]
            self._selected.clear()
            return "0", ""

        return "0", ""

    def checked_com(self, command: str, **params) -> str:
        status, answer = self.com(command, **params)
        if status != "0":
            raise RuntimeError(f"Genesis 命令 {command} 失败，状态码 {status}：{answer}")
        return answer
