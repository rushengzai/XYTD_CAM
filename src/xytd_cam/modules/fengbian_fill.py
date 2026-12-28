"""PNL 各样式的分组填充、图元外扩与 PROFILE 修剪。"""

from collections import Counter
from contextlib import contextmanager
import re

from .copper_common import CONTOURIZE, get_select_count
from .fengbian_params import (
    VENT_ANGLES, _MESH_MESH_FILL, _MESH_OTHER_TYPES, _MESH_PAD_RESIZE, _MESH_PROFILE_FILL,
    _MESH_SOLID_FILL, _MESH_SOLID_SR_FILL, _MESH_SR_FILL, _MESH_TRIM_RESIZE,
    _sr_fill_params, _vent_fill_params,
)
from .origin_snapshots import _groups, _raw_polarity, _records

_PAD_CONTOURIZE = dict(CONTOURIZE, clean_hole_size="8000", clean_hole_mode="x_and_y")


def _has_negative_polarity(text: str) -> bool:
    return any(_raw_polarity(group) == "N" for group in _groups(_records(text)))


def _inverted_trim(text: str):
    """只改变图元头的极性字段，保留符号、属性和面边界，供删字后逐条核对。"""
    for header, *boundary in _groups(_records(text)):
        index = {"S": 1, "P": 4, "L": 6, "A": 8}.get(header.split(None, 1)[0])
        if index is None:
            raise RuntimeError("PROFILE 修剪带含未知图元。")
        inverted, count = re.subn(rf"^((?:\S+\s+){{{index}}})P(?=\s|;|$)", r"\1N", header)
        if not count:
            raise RuntimeError("PROFILE 修剪带并非纯正片，停止封边。")
        yield inverted
        yield from boundary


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
        fill, islands, trim = self._new("ff"), self._new("fi"), self._new("ft")
        with self._scope(fill):
            self.client.checked_com("sr_fill", **_MESH_PROFILE_FILL)
            if not self._snapshot(fill):
                raise RuntimeError("PROFILE 实心填充为空，无法生成修剪层。")
            self._select("pad;surface", self._count(fill))
            self.client.checked_com("sel_break_isl_hole", islands_layer=islands, holes_layer=trim)
        self._trim_rows = tuple(_inverted_trim(self._resize(trim, _MESH_TRIM_RESIZE)))
        return trim

    def _remove_text(self, layer: str, expected: int) -> None:
        """核对仅删除展平原图的文字，保留合入的修剪带。"""
        original = _records(self._flat_texts[layer])
        remaining = tuple(row for row in original if not row.startswith("T ")) + self._trim_rows
        self._select("text", expected)
        self.client.checked_com("sel_delete")
        if _records(self._features_text(layer)) != remaining:
            raise RuntimeError(f"{layer} 未能独立移除全部文字，停止封边。")

    def _clip_to_profile(self, layer: str, label: str, allow_empty: bool = False,
                         *, text_count: int = 0) -> bool:
        """原地反相裁剪；归一化必须消除修剪带的负极性图元。"""
        with self._scope(layer):
            self._merge_active(self.trim, layer, "yes", self._count(layer))
            if text_count:
                self._remove_text(layer, text_count)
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
