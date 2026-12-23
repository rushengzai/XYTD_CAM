"""Char edit fake."""

from __future__ import annotations

import copy
import re
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.char_edit import CharEditService, _char_boxes_from_features
from xytd_cam.ui.contracts import CharEditRequest, LayerMeta


@dataclass
class _SimFeature:
    kind: str  # "T" | "L" | "P"
    coords: Tuple[float, ...]  # L: (xs, ys, xe, ye); T/P: (x, y)
    symbol: str
    broken: bool = False
    tag: str = ""  # 标识来源字符或背景丝印

    def points(self) -> Tuple[Tuple[float, float], ...]:
        if self.kind == "L":
            return ((self.coords[0], self.coords[1]), (self.coords[2], self.coords[3]))
        return ((self.coords[0], self.coords[1]),)

    def inside_rect(self, x1: float, y1: float, x2: float, y2: float) -> bool:
        xmin, xmax = min(x1, x2), max(x1, x2)
        ymin, ymax = min(y1, y2), max(y1, y2)
        match = re.fullmatch(r"r([0-9]+)", self.symbol)
        radius = int(match.group(1)) / 2000.0 if match else 0.0
        # 消除十进制边界转为浮点后的舍入误差，远小于命令的 6 位小数精度。
        eps = 1e-12
        return all(
            xmin - eps <= px - radius and px + radius <= xmax + eps
            and ymin - eps <= py - radius and py + radius <= ymax + eps
            for px, py in self.points()
        )

    def to_feature_line(self, index: int) -> str:
        if self.kind == "L":
            xs, ys, xe, ye = self.coords
            return f"#{index} #L {xs:.6f} {ys:.6f} {xe:.6f} {ye:.6f} {self.symbol} P 0"
        x, y = self.coords
        return f"#{index} #{self.kind} {x:.6f} {y:.6f} {self.symbol} P 0"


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
    def metric_units(self, errors=None):
        self.calls.append(("metric_units_enter", {}))
        try:
            yield
        finally:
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
                self.layers[layer] = copy.deepcopy(self._broken_template)
            return "0", ""

        if command == "sel_change_sym":
            sym = str(params.get("symbol", ""))
            targets = self._active_targets()
            if self._selected:
                for layer, idx in self._selected:
                    self.layers[layer][idx].symbol = sym
            else:
                for layer in targets:
                    for feat in self.layers.get(layer, []):
                        feat.symbol = sym
            return "0", ""

        if command == "filter_area_strt":
            self._area_points = []
            return "0", ""

        if command == "filter_area_xy":
            self._area_points.append((float(params["x"]), float(params["y"])))
            return "0", ""

        if command == "filter_area_end":
            if len(self._area_points) >= 2:
                (x1, y1), (x2, y2) = self._area_points[0], self._area_points[1]
                # 真实模拟 Genesis：不主动清旧选区，把新命中图元累加进 self._selected！
                for layer in self._active_targets():
                    for idx, feat in enumerate(self.layers.get(layer, [])):
                        if feat.inside_rect(x1, y1, x2, y2):
                            pair = (layer, idx)
                            if pair not in self._selected:
                                self._selected.append(pair)
            return "0", ""

        if command == "sel_transform" and params.get("oper") == "scale":
            ax = float(params["x_anchor"])
            ay = float(params["y_anchor"])
            sx = float(params["x_scale"])
            sy = float(params["y_scale"])
            for layer, idx in self._selected:
                feat = self.layers[layer][idx]
                if feat.kind == "L":
                    xs, ys, xe, ye = feat.coords
                    feat.coords = (
                        ax + (xs - ax) * sx,
                        ay + (ys - ay) * sy,
                        ax + (xe - ax) * sx,
                        ay + (ye - ay) * sy,
                    )
                else:
                    x, y = feat.coords
                    feat.coords = (ax + (x - ax) * sx, ay + (y - ay) * sy)
            return "0", ""

        if command == "sel_move":
            dx = float(params.get("dx", 0.0))
            dy = float(params.get("dy", 0.0))
            for layer, idx in self._selected:
                feat = self.layers[layer][idx]
                if feat.kind == "L":
                    xs, ys, xe, ye = feat.coords
                    feat.coords = (xs + dx, ys + dy, xe + dx, ye + dy)
                else:
                    x, y = feat.coords
                    feat.coords = (x + dx, y + dy)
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


class InkGeometryCases:
    """由字符编辑测试类加载的油墨轮廓与仿真用例。"""

    def test_surface_and_mixed_ink_bounds(self):
        surface = "#S P 0\n#OB 0 0 I\n#OS 1 0\n#OS 1 1\n#OS 0 1\n#OS 0 0\n#OE\n#SE"
        box, = _char_boxes_from_features(surface)
        self.assertEqual((box.ink_height, box.ink_width), (1.0, 1.0))
        self.assertEqual(box.height, box.ink_height)
        mixed, = _char_boxes_from_features(surface + "\n#P 0.98 1 r120 P 0")
        self.assertEqual((mixed.pad_left, mixed.pad_bottom), (0, 0))
        self.assertAlmostEqual(mixed.pad_right, 0.04)
        self.assertAlmostEqual(mixed.pad_top, 0.06)

    def test_inside_rect_requires_entire_round_symbol(self):
        point = _SimFeature("P", (0, 0), "r120")
        self.assertFalse(point.inside_rect(-0.06, -0.06, 0.059, 0.06))
        self.assertTrue(point.inside_rect(-0.06, -0.06, 0.06, 0.06))
        self.assertTrue(_SimFeature("T", (0, 0), "standard").inside_rect(0, 0, 0, 0))

    def test_dot_matrix_ink_height_and_gap_on_both_axes(self):
        for direction in ("X", "Y"):
            with self.subTest(direction=direction):
                dots = [
                    _SimFeature("P", (col * 0.1 + (i if direction == "X" else 0),
                                      row * 0.1 + (i if direction == "Y" else 0)),
                                "r50", broken=True, tag=str(i))
                    for i in range(3) for col in range(3) for row in range(4)
                ]
                client = _SimGenesisClient(broken_features=dots)
                result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto", direction=direction))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.processed_chars, 3)
                for i in range(3):
                    features = [f for f in client.layers["gto"] if f.tag == str(i)]
                    self.assertTrue(all(f.symbol == "r120" for f in features))
                    self.assertEqual(len({f.coords for f in features}), 12)
                    xs, ys = zip(*(f.coords for f in features))
                    self.assertAlmostEqual(max(ys) - min(ys), 0.68, places=5)
                    self.assertAlmostEqual(max(ys) + 0.06 - (min(ys) - 0.06), 0.8, places=5)
                    axis = xs if direction == "X" else ys
                    if i:
                        self.assertAlmostEqual(min(axis) - prev_max, 0.22, places=5)
                        self.assertAlmostEqual(min(axis) - 0.06 - (prev_max + 0.06), 0.1, places=5)
                    prev_max = max(axis)

    def test_zero_height_point_and_horizontal_line_keep_size_and_ink_gap(self):
        features = [_SimFeature("P", (0, 0), "r50", broken=True),
                    _SimFeature("L", (1, 0, 1.4, 0), "r50", broken=True)]
        client = _SimGenesisClient(broken_features=features)
        result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_chars, 2)
        self.assertFalse(any(cmd == "sel_transform" for cmd, _ in client.calls))
        point, line = client.layers["gto"]
        self.assertEqual(point.coords, (0, 0))
        self.assertAlmostEqual(line.coords[2] - line.coords[0], 0.4)
        self.assertAlmostEqual(line.coords[0] - point.coords[0] - 0.12, 0.1)
