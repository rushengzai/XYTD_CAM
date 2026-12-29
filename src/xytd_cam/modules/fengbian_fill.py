"""PNL 各样式的分组填充、图元外扩与 PROFILE 修剪、文字分流与排气槽开窗。"""

import re
from collections import Counter
from contextlib import contextmanager
from math import isfinite

from .copper.common import CONTOURIZE, get_select_count
from .origin.common import _groups, _raw_polarity, _records

_PAD_CONTOURIZE = dict(CONTOURIZE, clean_hole_size="8000", clean_hole_mode="x_and_y")


def _has_negative_polarity(text: str) -> bool:
    return any(_raw_polarity(group) == "N" for group in _groups(_records(text)))


class FillMixin:
    """复用封边事务的临时层、快照和活动 Step 保护。"""

    @contextmanager
    def _scope(self, layer: str):
        with self.client.isolated_layer_scope(layer, work_layer=layer, restore_state=False, errors=self.errors):
            self._confirm_affected((layer,))
            yield

    def _features_text(self, layer: str) -> str:
        entity = f"{self.context.job}/{self.context.step}/{layer}"
        return self.client.do_info_text(f"-t layer -e {entity} -d FEATURES", units="mm")

    def _count(self, layer: str) -> int:
        entity = f"{self.context.job}/{self.context.step}/{layer}"
        count = self.client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        if not str(count).isdecimal():
            raise RuntimeError(f"{layer} 图元计数不可用。")
        return int(count)

    def _select(self, types: str, expected: int | None = None) -> int:
        self.client.checked_com("sel_clear_feat")
        self.client.checked_com("sel_multi_feat", operation="select", feat_types=types, include_syms="")
        count = get_select_count(self.client)
        if expected is not None and count != expected:
            raise RuntimeError(f"{types} 选区数量 {count} 与预期 {expected} 不符，停止封边。")
        return count

    def _merge_active(self, source: str, dest: str, invert: str, before: int) -> None:
        self.client.checked_com("merge_layers", source_layer=source, dest_layer=dest, invert=invert)
        if self._count(dest) <= before:
            raise RuntimeError(f"{source} → {dest} 未确认合并结果，停止写回。")

    def _merge_checked(self, source: str, dest: str, invert: str = "no") -> None:
        with self._scope(dest):
            self._merge_active(source, dest, invert, self._count(dest))

    def _fill_stages(self, flattened: dict[str, str]) -> None:
        """网格、各排气槽角度、实心按组填充。最后保持实心参数供 PROFILE 使用。"""
        from .fengbian import (
            VENT_ANGLES, _MESH_MESH_FILL, _MESH_SOLID_FILL, _MESH_SOLID_SR_FILL, _MESH_SR_FILL,
            _sr_fill_params, _vent_fill_params,
        )

        com = self.client.checked_com
        groups = {}
        for target, stage in self.staged.items():
            groups.setdefault(self.styles[target], {})[stage] = flattened[target]
        solid_active = False
        for style in ("mesh", *("vent:" + angle for angle in VENT_ANGLES), "solid"):
            sources = groups.pop(style, {})
            stages = tuple(sources)
            if not stages:
                continue
            if style == "mesh":
                com("fill_params", **_MESH_MESH_FILL)
            elif style.startswith("vent:"):
                com("fill_params", **_vent_fill_params(style.split(":")[1]))
                solid_active = False
            elif not solid_active:
                com("fill_params", **_MESH_SOLID_FILL)
                solid_active = True
            params = _sr_fill_params(self.context.mode) if style == "solid" else _MESH_SR_FILL
            with self.client.isolated_layer_scope(stages, restore_state=False, errors=self.errors):
                self._confirm_affected(stages)
                com("sr_fill", **params)
                for stage in reversed(stages):
                    filled = self._count(stage)
                    if not filled:
                        raise RuntimeError(f"{stage} 未确认填充结果，停止写回。")
                    if style == "solid":
                        self.check_active()
                        self._merge_active(sources[stage], stage, "yes", filled)
            if style == "mesh":
                # 禁止在已有网格的 fs 上做第二遍 sr_fill，避免 Genesis 受现有图元影响。
                com("fill_params", **_MESH_SOLID_FILL)
                solid_active = True
                edge = self._new("fedge")
                with self._scope(edge):
                    com("sr_fill", **_MESH_SOLID_SR_FILL)
                if not self._count(edge):
                    raise RuntimeError(f"{edge} 四周实心铜填充为空，停止封边。")
                for stage in stages:
                    self._merge_checked(edge, stage)
        if groups:
            raise RuntimeError("封边填充样式与目标层不符，停止封边。")
        if not solid_active:
            com("fill_params", **_MESH_SOLID_FILL)

    def _resize(self, layer: str, size: str) -> str:
        with self._scope(layer):
            return self._resize_active(layer, size, self._snapshot(layer))

    def _resize_active(self, layer: str, size: str, before: bytes) -> str:
        if not before:
            raise RuntimeError(f"{layer} 轮廓为空，停止外扩。")
        self._select("line;pad;surface;arc", self._count(layer))
        self.client.checked_com("sel_resize", size=size, corner_ctl="no")
        text = self._features_text(layer)
        after = self._snapshot(layer, text)
        if not after or before == after:
            raise RuntimeError(f"{layer} 外扩 {size} µm 未生效，停止封边。")
        return text

    def _make_trim(self) -> str:
        """在独立空层取拼版 PROFILE 实心面，按总尺寸 +600 µm 生成单边 0.3 mm 修剪带。"""
        from .fengbian import _MESH_PROFILE_FILL, _MESH_TRIM_RESIZE

        fill, islands, trim = self._new("ff"), self._new("fi"), self._new("ft")
        with self._scope(fill):
            self.client.checked_com("sr_fill", **_MESH_PROFILE_FILL)
            if not self._snapshot(fill):
                raise RuntimeError("PROFILE 实心填充为空，无法生成修剪层。")
            self._select("pad;surface", self._count(fill))
            self.client.checked_com("sel_break_isl_hole", islands_layer=islands, holes_layer=trim)
        if _has_negative_polarity(self._resize(trim, _MESH_TRIM_RESIZE)):
            raise RuntimeError("PROFILE 修剪带并非纯正片，停止封边。")
        return trim

    def _clip_to_profile(self, layer: str, label: str, allow_empty: bool = False,
                         *, text_count: int = 0) -> bool:
        """原地反相裁剪；归一化必须消除修剪带的负极性图元。"""
        with self.client.isolated_layer_scope(layer, work_layer=layer, restore_state=False, errors=self.errors):
            self._confirm_affected((layer,))
            if text_count > 0:
                original = _records(self._flat_texts[layer])
                remaining = tuple(row for row in original if not row.startswith("T "))
                self._select("text", text_count)
                self.client.checked_com("sel_delete")
                if _records(self._features_text(layer)) != remaining:
                    raise RuntimeError(f"{layer} 未能独立移除全部文字，停止封边。")
            self._merge_active(self.trim, layer, "yes", self._count(layer))
            self.client.checked_com("contourize_layer", **CONTOURIZE)
            text = self._features_text(layer)
            after = self._snapshot(layer, text)
        if not after and not allow_empty:
            raise RuntimeError(f"{layer} {label} 修剪结果布尔归一化未生效，停止封边。")
        if _has_negative_polarity(text):
            raise RuntimeError(f"{layer} {label} 修剪结果仍含负极性图元，停止封边。")
        return bool(after)

    def _expand_group(self, source: str, types: str, count: int) -> str:
        """PAD 在 fc 清除内孔，其他指定图元在 fl 按原拓扑处理，随后原地外扩。"""
        from .fengbian import _MESH_PAD_RESIZE

        pad = types == "pad"
        work = self._new("fc" if pad else "fl")
        with self._scope(source):
            self._select(types, count)
            self.client.checked_com("sel_copy_other", dest="layer_name", target_layer=work, invert="no", size=0)
        with self._scope(work):
            before = self._snapshot(work)
            if not before or self._count(work) != count:
                raise RuntimeError(f"{work} {types} 复制数量或内容不符，停止封边。")
            self._select(types, count)
            self.client.checked_com("sel_contourize", **(_PAD_CONTOURIZE if pad else CONTOURIZE))
            after = self._snapshot(work)
            if not after or (pad and after == before):
                raise RuntimeError(f"{work} {types} 轮廓化未生效，停止封边。")
            self._resize_active(work, _MESH_PAD_RESIZE, after)
        return work

    def _expand_elements(self, source: str, stage: str, style: str, counts: Counter) -> None:
        from .fengbian import _MESH_OTHER_TYPES

        other_types = _MESH_OTHER_TYPES if style == "mesh" else "surface"
        others = counts["S"] + (counts["L"] + counts["A"] if style == "mesh" else 0)
        if not (counts["P"] or others):
            return
        groups = [self._expand_group(source, types, count)
                  for types, count in (("pad", counts["P"]), (other_types, others)) if count]
        expanded = groups[0]
        if len(groups) > 1:
            expanded = self._new("fe")
            for group in groups:
                self._merge_checked(group, expanded)
        self._clip_to_profile(expanded, "外扩图元")
        self._merge_checked(expanded, stage)

    def prepare_fill(self, flattened: dict[str, str]) -> None:
        self._fill_stages(flattened)
        if all(style == "solid" for style in self.styles.values()):
            return
        self.trim = self._make_trim()
        for target in reversed(self.staged):
            stage, source, style = self.staged[target], flattened[target], self.styles[target]
            if style == "solid":
                continue
            records = _records(self._flat_texts[source])
            counts = Counter(row.split(None, 1)[0] for row in records)
            rows = tuple("#" + row for row in records if row.startswith("T "))
            self._expand_elements(source, stage, style, counts)
            if rows:
                plain, direct, dynamic = self.split_flat_text(source, rows)
            if len(records) > len(rows) and self._clip_to_profile(
                source, f"{target} 负层原图", allow_empty=True, text_count=counts["T"],
            ):
                self._merge_checked(source, stage, invert="yes")
            if rows:
                self.prepare_text(target, rows, plain, direct, dynamic)


_TEXT = re.compile(r"^#T\s+([^']+?)\s+'((?:\\.|[^'\\])*)'\s*((?:\d+)?\s*(?:;.*)?)$")
_POLARITY = re.compile(r"^(#T\s+\S+\s+\S+\s+\S+\s+)[PN](?=\s)")
_MARGINS = (0.1, 0.05, 0.02, 0.005, 0.3, 0.5)
_Bounds = tuple[float, float, float, float]


def _box_groups(bounds: list[_Bounds]) -> list[list[_Bounds]]:
    """成面时保持字框间距，避免相交或近接的矩形互相改变轮廓。"""
    groups: list[list[_Bounds]] = []
    for box in bounds:
        x1, y1, x2, y2 = box
        for group in groups:
            if all(x2 + 0.01 < a or c + 0.01 < x1 or y2 + 0.01 < b or d + 0.01 < y1
                   for a, b, c, d in group):
                group.append(box)
                break
        else:
            groups.append([box])
    return groups


def _text_rows(text: str) -> tuple[str, ...]:
    """统一 #T、#15 T、#15 #T，保留文字内容、字宽和属性。"""
    return tuple("#" + row for row in _records(text) if row.startswith("T "))


def _text_spec(row: str) -> dict[str, str]:
    match = _TEXT.fullmatch(re.sub(r"^#\d+\s+#?", "#", row.strip()))
    if not match or len(fields := match[1].split()) not in (8, 9):
        raise RuntimeError(f"无法解析封边文字参数：{row}")
    x, y, font, polarity, angle, *mirror_field, xs, ys, width = fields
    try:
        if mirror_field:
            mirror = mirror_field[0].upper()
        else:
            orient = int(angle)
            if not 0 <= orient <= 7:
                raise ValueError
            angle, mirror = str((orient % 4) * 90), "Y" if orient >= 4 else "N"
        if polarity not in ("P", "N") or mirror not in ("N", "Y"):
            raise ValueError
        if not all(isfinite(float(value)) for value in (x, y, angle, xs, ys, width)):
            raise ValueError
    except ValueError as exc:
        raise RuntimeError(f"封边文字方向、尺寸或位置无效：{row}") from exc
    return dict(x=x, y=y, fontname=font, polarity=polarity, angle=angle, mirror=mirror,
                x_size=xs, y_size=ys, line_width=width, text=match[2], attributes=match[3])


def _dynamic_text_rows(text: str) -> tuple[str, ...]:
    return tuple(row for row in _text_rows(text) if "$$" in _text_spec(row)["text"])


def _with_polarity(row: str, polarity: str) -> str:
    return _POLARITY.sub(lambda m: m[1] + polarity, row, count=1)


def _has_holes(text: str) -> bool:
    return any(row.startswith("OB ") and row.partition(";")[0].split()[-1] == "H" for row in _records(text))


class TextMixin:
    """所有几何操作仅针对临时层，写回时只叠加已核对的变量原文。"""

    def _check_text_layer(self, layer: str, rows: Counter) -> None:
        if self._count(layer) != rows.total() or Counter(_text_rows(self._features_text(layer))) != rows:
            raise RuntimeError(f"{layer} 文字与展平原图不符或混入其他图元。")

    def _copy_text(self, source: str, dest: str, rows: Counter) -> None:
        with self._scope(source):
            self._select("text", rows.total())
            self.client.checked_com("sel_copy_other", dest="layer_name", target_layer=dest, invert="no", size=0)
        self._check_text_layer(dest, rows)

    def _erase_scratch(self, layer: str, *, box=None) -> None:
        with self.client.isolated_layer_scope(layer, work_layer=layer, restore_state=False, errors=self.errors):
            self._confirm_affected((layer,))
            self.client.checked_com("sel_clear_feat")
            if box:
                spec, margin, count = box
                if not count or self._select_box(spec, margin) != count:
                    raise RuntimeError(f"{layer} 文字选区已变化。")
            self.client.checked_com("sel_delete")
            if not box and self._count(layer):
                raise RuntimeError(f"{layer} 临时层清空未确认。")

    @contextmanager
    def _text_filter(self):
        try:
            yield
        finally:
            if not self.client.communication_failed:
                self.client.checked_com("filter_reset", filter_name="popup")
                self.client.checked_com("sel_clear_feat")

    def _select_box(self, spec: dict[str, str], margin: float) -> int:
        com = self.client.checked_com
        com("sel_clear_feat")
        com("filter_reset", filter_name="popup")
        com("filter_set", filter_name="popup", update_popup="no", feat_types="text")
        com("filter_area_strt")
        for delta in (-margin, margin):
            com("filter_area_xy", x=f"{float(spec['x']) + delta:.7f}", y=f"{float(spec['y']) + delta:.7f}")
        com("filter_area_end", layer="", filter_name="popup", operation="select",
            area_type="rectangle", inside_area="yes", intersect_area="yes")
        return get_select_count(self.client)

    def _take_group(self, pool: str, probe: str, pending: Counter, dynamic: Counter) -> Counter:
        """只接受同类子集。相交框带出邻字时缩框，再尝试从相反类别一侧分离。"""
        com = self.client.checked_com
        for row in pending:
            spec = _text_spec(row)
            for margin in _MARGINS:
                with self._scope(pool):
                    count = self._select_box(spec, margin)
                    if not count or count == pending.total():
                        continue
                    com("sel_copy_other", dest="layer_name", target_layer=probe, invert="no", size=0)
                hits = Counter(_text_rows(self._features_text(probe)))
                if hits.total() != count or not hits <= pending or self._count(probe) != count:
                    raise RuntimeError(f"{probe} 框选文字回读不符。")
                if not (hits <= dynamic or not hits & dynamic):
                    self._erase_scratch(probe)
                    continue
                self._erase_scratch(pool, box=(spec, margin, count))
                self._check_text_layer(pool, pending - hits)
                return hits
        raise RuntimeError(f"{pool} 静态与动态文字无法可靠分离，停止封边。")

    def _split_text(self, source: str, rows: Counter, dynamic: Counter) -> tuple[str, str]:
        static = rows - dynamic
        plain = self._new("ftxt") if static else ""
        direct = self._new("fx") if dynamic else ""
        if not (plain and direct):
            self._copy_text(source, plain or direct, rows)
            return plain, direct
        pool, probe = self._new("fpool"), self._new("ftest")
        self._copy_text(source, pool, rows)
        pending = rows.copy()
        with self._text_filter():
            while pending & dynamic and pending & static:
                hits = self._take_group(pool, probe, pending, dynamic)
                self._merge_checked(probe, direct if hits <= dynamic else plain)
                self._erase_scratch(probe)
                pending -= hits
            self._merge_checked(pool, direct if pending <= dynamic else plain)
        self._check_text_layer(plain, static)
        self._check_text_layer(direct, dynamic)
        return plain, direct

    def _render_spec(self, target: str, spec: dict[str, str]) -> dict[str, str]:
        if any(c in value for value in spec.values() for c in "\r\n\0"):
            raise RuntimeError(f"{target} 文字参数含无效控制符。")
        value = spec["text"]
        if "," in value or "," in spec["fontname"]:
            raise RuntimeError(f"{target} 文字参数含 Genesis 命令分隔符。")
        if "$$" in value:
            value = self.client.checked_com("get_dynamic_text_value", text=value, layer=target,
                                            x=spec["x"], y=spec["y"])
            if not value.strip() or "$$" in value or any(c in value for c in ",\r\n\0"):
                raise RuntimeError(f"{target} 动态变量文字求值失败：{spec['text']}")
        return dict(spec, text=value)

    def _copy_static(self, plain: str, layer: str, row: str, spec: dict[str, str]) -> bool:
        """优先从原 #T 副本测量，拥挤到无法单选时仅重建测量用的临时字。"""
        if self._count(plain) == 1:
            self._copy_text(plain, layer, Counter([row]))
            return True
        com = self.client.checked_com
        with self._text_filter():
            for margin in _MARGINS:
                with self._scope(plain):
                    if self._select_box(spec, margin) != 1:
                        continue
                    com("sel_copy_other", dest="layer_name", target_layer=layer, invert="no", size=0)
                if self._count(layer) == 1 and _text_rows(self._features_text(layer)) == (row,):
                    return True
                self._erase_scratch(layer)
        return False

    def _render_surfaces(self, layer: str, specs: list[dict[str, str]]) -> None:
        """空列表表示临时层已有一条静态文字原件的副本，无需重建。"""
        com = self.client.checked_com
        with self._scope(layer):
            for spec in specs:
                com("add_text", attributes="no", type="string", x=spec["x"], y=spec["y"], text=spec["text"],
                    x_size=spec["x_size"], y_size=spec["y_size"], w_factor=spec["line_width"],
                    polarity="positive", angle=spec["angle"], mirror="yes" if spec["mirror"] == "Y" else "no",
                    fontname=spec["fontname"], ver="1")
            self._select("text", len(specs) or 1)
            com("sel_contourize", **CONTOURIZE)
            text = self._features_text(layer)
            if not self._snapshot(layer, text) or _text_rows(text):
                raise RuntimeError(f"{layer} 文字打散未生效。")
            self._select("surface", self._count(layer))
            com("sel_clear_feat")

    def _text_limits(self, layer: str) -> tuple[float, float, float, float]:
        entity = f"{self.context.job}/{self.context.step}/{layer}"
        info = self.client.do_info(f"-t layer -e {entity} -d LIMITS", units="mm")
        try:
            bounds = [float(info["gLIMITS" + field]) for field in ("xmin", "ymin", "xmax", "ymax")]
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"{layer} 文字范围缺失。") from exc
        x1, y1, x2, y2 = bounds
        if not all(map(isfinite, bounds)) or x1 >= x2 or y1 >= y2:
            raise RuntimeError(f"{layer} 文字范围无效。")
        return x1 - 0.25, y1 - 0.25, x2 + 0.25, y2 + 0.25

    def _solid_boxes(self, layer: str, group: list[_Bounds]) -> str:
        com = self.client.checked_com
        with self._scope(layer):
            for x1, y1, x2, y2 in group:
                points = ((x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1))
                for (xs, ys), (xe, ye) in zip(points, points[1:]):
                    com("add_line", attributes="no", xs=f"{xs:.7f}", ys=f"{ys:.7f}",
                        xe=f"{xe:.7f}", ye=f"{ye:.7f}", symbol="r1", polarity="positive")
            self._select("line", 4 * len(group))
            com("sel_contourize", **_PAD_CONTOURIZE)
            text = self._features_text(layer)
            if not self._snapshot(layer, text):
                raise RuntimeError(f"{layer} 文字铜底轮廓为空。")
            self._select("surface", self._count(layer))
            com("sel_clear_feat")
        if not _has_holes(text):
            return layer
        # 长字框内孔可能超过清孔阈值。各框互不相交，拆分后仅取外岛。
        islands, holes = self._new("fbox"), self._new("fhole")
        with self._scope(layer):
            self._select("surface", self._count(layer))
            com("sel_break_isl_hole", islands_layer=islands, holes_layer=holes)
        text = self._features_text(islands)
        if not self._snapshot(islands, text) or _has_holes(text):
            raise RuntimeError(f"{layer} 文字铜底未形成实心面。")
        return islands

    def _text_base(self, target: str, plain: str, items: list[tuple[str, dict[str, str]]]) -> None:
        scratch = ""
        bounds = []
        for row, spec in items:
            rendered = spec if row else self._render_spec(target, spec)
            key = (spec["fontname"], spec["angle"], spec["mirror"], spec["x_size"], spec["y_size"],
                   spec["line_width"], spec["attributes"].partition(";")[0].strip(), rendered["text"])
            x, y = float(spec["x"]), float(spec["y"])
            if key in self._text_bounds_cache:
                dx1, dy1, dx2, dy2 = self._text_bounds_cache[key]
                bounds.append((x + dx1, y + dy1, x + dx2, y + dy2))
                continue
            scratch = scratch or self._new("fcu")
            copied = row and self._copy_static(plain, scratch, row, spec)
            if row and not copied:
                rendered = self._render_spec(target, spec)
            self._render_surfaces(scratch, [] if copied else [rendered])
            x1, y1, x2, y2 = self._text_limits(scratch)
            self._text_bounds_cache[key] = x1 - x, y1 - y, x2 - x, y2 - y
            bounds.append((x1, y1, x2, y2))
            self._erase_scratch(scratch)
        groups = _box_groups(bounds)
        copper = self._new("fbase")
        if len(groups) == 1:
            copper = self._solid_boxes(copper, groups[0])
        else:
            scratch = scratch or self._new("fcu")
            for index, group in enumerate(groups):
                if index and self._count(scratch):
                    self._erase_scratch(scratch)
                self._merge_checked(self._solid_boxes(scratch, group), copper)
        if self._clip_to_profile(copper, "文字铜底", allow_empty=True):
            self._merge_checked(copper, self.staged[target])

    def split_flat_text(self, source: str, rows: tuple[str, ...]) -> tuple[str, str, Counter]:
        dynamic = Counter(row for row in rows if "$$" in _text_spec(row)["text"])
        plain, direct = self._split_text(source, Counter(rows), dynamic)
        return plain, direct, dynamic

    def prepare_text(self, target: str, rows: tuple[str, ...], plain: str, direct: str, dynamic: Counter) -> None:
        specs = {row: _text_spec(row) for row in set(rows)}
        stage = self.staged[target]
        vent = self.styles[target].startswith("vent:")
        base, windows = [], []
        for row in rows:
            spec = specs[row]
            if row in dynamic and spec["polarity"] != "P":
                raise RuntimeError(f"{target} 动态文字原极性异常，停止写回。")
            if vent and row in dynamic:
                windows.append(self._render_spec(target, spec))
            else:
                base.append(("" if row in dynamic else row, spec))
        if base:
            self._text_base(target, plain, base)
        if windows:
            enlarged = self._new("fz")
            self._render_surfaces(enlarged, windows)
            self._resize(enlarged, "3000")
            self._merge_checked(enlarged, stage, invert="yes")
        if plain:
            self._merge_checked(plain, stage, invert="yes")
        self._static_rows[target] = Counter(_with_polarity(row, "N" if specs[row]["polarity"] == "P" else "P")
                                            for row in rows if row not in dynamic)
        if direct:
            self.dynamic[target] = (direct, dynamic, vent)

    def verify_static(self, target: str, text: str) -> None:
        if Counter(_text_rows(text)) != self._static_rows.get(target, Counter()):
            raise RuntimeError(f"{self.staged[target]} 静态文字反相复核失败。")

    def restore_text(self, target: str, before_text: str) -> bytes:
        """核对变更只包含预期的变量文字，不能把并发新增的图元确认为本次写入。"""
        if target not in self.dynamic:
            return self.incoming[target]
        direct, rows, vent = self.dynamic[target]
        self._check_text_layer(direct, rows)
        self._merge_checked(direct, target, invert="no" if vent else "yes")
        after = self._features_text(target)
        expected = Counter(_with_polarity(row, "P" if vent else "N") for row in rows.elements())
        records = _records(after)
        actual = Counter(_dynamic_text_rows(after))
        unchanged = tuple(row for row in records if "#" + row not in actual)
        if actual != expected or unchanged != _records(before_text):
            raise RuntimeError(f"{target} 写回后动态变量文字或其他图元不符。")
        return self._snapshot(target, after)
