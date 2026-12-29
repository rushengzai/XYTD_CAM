"""铜皮工具共享的候选层规则、参数校验与单层写回保护。"""

from __future__ import annotations

import logging
import math
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, TypedDict

from xytd_cam.contracts import (
    COPPER_TOOLS, DEFAULT_CHAMFER_RADIUS, DEFAULT_GAP_SIZE, DEFAULT_GRID_SPACING, DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD, DEFAULT_SMOOTH_MODE, DEFAULT_SUFFIX, DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE, LayerMeta,
)
from xytd_cam.modules.origin.common import (
    LayerDigest, LayerSnapshot, layer_digest_from_lines, layer_snapshot_from_lines, remaining_snapshot,
    snapshot_digest, snapshot_digest_chain,
)

if TYPE_CHECKING:
    from xytd_cam.core.genesis_client import GenesisClient

__all__ = [
    "BAD_COMMAND_CHARS",
    "BAD_SUFFIX_CHARS",
    "CHAMFER_RADIUS_MAX",
    "CONTOURIZE",
    "COPPER_TOOLS",
    "COPY_OTHER",
    "CROSS_FILL",
    "CopperLayer",
    "DEFAULT_CHAMFER_RADIUS",
    "DEFAULT_GAP_SIZE",
    "DEFAULT_GRID_SPACING",
    "DEFAULT_GRID_WIDTH",
    "DEFAULT_HOLE_THRESHOLD",
    "DEFAULT_SMOOTH_MODE",
    "DEFAULT_SUFFIX",
    "DEFAULT_TEARDROP_COPPER",
    "DEFAULT_TEARDROP_HOLE",
    "FILL_GAP_SIZE_MAX",
    "GRID_SPACING_MAX",
    "GRID_WIDTH_MAX",
    "HOLE_THRESHOLD_MAX",
    "INTERCHANGE_ACTIONS",
    "MODE_PARTIAL",
    "MODE_WHOLE",
    "MOVE_OTHER",
    "RAW_TEXT_LIMIT",
    "REF_FEAT_COVER_ALL",
    "REF_FEAT_COVER_LINE_ARC",
    "REF_FEAT_TOUCH",
    "SIGNAL_ACTIONS",
    "TEARDROP_HOLE_SPACING_MAX",
    "TEARDROP_SPACING_MAX",
    "TOOL_DEFS",
    "candidate_layer_names",
    "clean_suffix",
    "cleanup_command",
    "cleanup_layers",
    "clip_text",
    "copper_layer_names",
    "ensure_layers_absent",
    "get_select_count",
    "interchange_layer_names",
    "normalize_layers",
    "parse_positive_number",
    "pool_empty_message",
    "pool_label",
    "present_layers",
    "read_copper_layers",
    "remaining_snapshot",
    "require_copper_targets",
    "require_empty_steps",
    "require_selection_count",
    "same_snapshot",
    "select_features",
    "separation_suffix",
    "stop_on_cleanup",
    "surface_snapshot",
    "validate_command_tokens",
    "verify_active_context",
    "verify_write_scope",
]


MODE_WHOLE = "whole"
MODE_PARTIAL = "partial"
BAD_SUFFIX_CHARS = "/\\,=;()'\"\0"

HOLE_THRESHOLD_MAX = 50000.0
GRID_WIDTH_MAX = 10000.0
GRID_SPACING_MAX = 50000.0

# E105 工艺上限（单位 µm）：20 mil / 270 mil / 200 mil / 200 mil
TEARDROP_SPACING_MAX = 508.0
TEARDROP_HOLE_SPACING_MAX = 6858.0
FILL_GAP_SIZE_MAX = 5080.0
CHAMFER_RADIUS_MAX = 5080.0


class _ToolDefinition(TypedDict):
    title: str
    kind: str
    modes: Tuple[str, ...]
    pool: str


TOOL_DEFS: Dict[str, _ToolDefinition] = {
    "linear_separate": {
        "title": "分离线性铜皮", "kind": "separate", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "surface_separate": {
        "title": "分离面铜", "kind": "separate", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "copper_to_mesh": {
        "title": "铜皮转网格", "kind": "mesh", "modes": (MODE_WHOLE, MODE_PARTIAL), "pool": "interchange",
    },
    "mesh_to_copper": {
        "title": "网格转铜皮", "kind": "mesh", "modes": (MODE_WHOLE, MODE_PARTIAL), "pool": "interchange",
    },
    "fill_gap": {
        "title": "填充网络间隙", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "teardrop": {
        "title": "加泪滴", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "chamfer": {
        "title": "倒角", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "smooth_copper": {
        "title": "铜皮平滑", "kind": "smooth", "modes": (MODE_WHOLE,), "pool": "signal",
    },
}

INTERCHANGE_ACTIONS = tuple(key for key in COPPER_TOOLS if TOOL_DEFS[key]["pool"] == "interchange")
SIGNAL_ACTIONS = tuple(key for key in COPPER_TOOLS if TOOL_DEFS[key]["pool"] == "signal")


def _board_layers(layers: Sequence[LayerMeta]) -> Iterator[Tuple[str, str]]:
    for layer in layers:
        name = layer.name.strip()
        if (name and layer.context.strip().lower() == "board"
                and not name.endswith("+++") and not name.lower().startswith("xytd_")):
            yield name, layer.layer_type.strip().lower()


def copper_layer_names(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(name for name, kind in _board_layers(layers) if kind in ("signal", "mixed"))


def interchange_layer_names(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(
        layer.name.strip()
        for layer in layers
        if layer.name.strip() and not layer.name.strip().lower().startswith("xytd_")
    )


def candidate_layer_names(action: str, layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    if action in INTERCHANGE_ACTIONS:
        return interchange_layer_names(layers)
    return copper_layer_names(layers) if action in SIGNAL_ACTIONS else ()


def pool_label(action: str) -> str:
    return "图层" if action in INTERCHANGE_ACTIONS else "信号层"


def pool_empty_message(action: str) -> str:
    if action in INTERCHANGE_ACTIONS:
        return "当前料号没有可用的图层，无法执行。"
    return "当前料号没有可用的信号/混合层，无法执行。"


def clean_suffix(value: str, *, default: str = DEFAULT_SUFFIX, max_len: int = 10) -> str:
    """校验铜皮层后缀：去空白、禁分隔符、限制长度（兼容 valor_dfm_fill_to_outline 上限）。"""
    suffix = (value or "").strip()
    if not suffix:
        return default
    if suffix.endswith("+++"):
        raise ValueError("铜皮层后缀不能以 DFM 备份层标记 +++ 结尾。")
    if any(ch.isspace() or ch in BAD_SUFFIX_CHARS for ch in suffix):
        raise ValueError(f"铜皮层后缀包含非法字符：{suffix}")
    if len(suffix) > max_len:
        raise ValueError(f"铜皮层后缀长度不能超过 {max_len} 个字符：{suffix}")
    return suffix


def separation_suffix(value: str, layers: Sequence[str]) -> str:
    suffix = clean_suffix(value)
    if any((layer + suffix).endswith("+++") for layer in layers):
        raise ValueError("输出层名称不能以保留的 +++ 结尾。")
    return suffix


logger = logging.getLogger(__name__)

RAW_TEXT_LIMIT = 400
BAD_COMMAND_CHARS = ",=/\r\n\0"
_DECIMAL_RE = re.compile(r"^\d+(?:\.\d+)?$")


# 互转与圆滑共用交叉填充的固定参数。两个入口各自保持录制时的参数顺序。
CROSS_FILL = {
    "type": "standard", "std_type": "cross", "std_angle": "45",
    "outline_draw": "yes", "outline_invert": "no",
    "origin_type": "datum", "solid_type": "surface",
    "min_brush": "25.4", "use_arcs": "yes", "symbol": "",
    "dx": "2.54", "dy": "2.54", "std_indent": "odd",
    "break_partial": "yes", "cut_prims": "no",
}
CONTOURIZE = {
    "accuracy": "6.35", "break_to_islands": "yes",
    "clean_hole_size": "76.2", "clean_hole_mode": "x_and_y",
}
MOVE_OTHER = {
    "invert": "no", "dx": "0", "dy": "0", "size": "0",
    "x_anchor": "0", "y_anchor": "0", "rotation": "0", "mirror": "none",
}
COPY_OTHER = {"dest": "layer_name", **MOVE_OTHER}
REF_FEAT_TOUCH = {
    "use": "filter", "mode": "touch", "pads_as": "shape",
    "f_types": "line;pad;surface;arc;text", "polarity": "positive;negative",
    "include_syms": "", "exclude_syms": "",
}
REF_FEAT_COVER_ALL = {**REF_FEAT_TOUCH, "mode": "cover"}
REF_FEAT_COVER_LINE_ARC = {
    **REF_FEAT_TOUCH, "mode": "cover", "f_types": "line;arc",
}


def clip_text(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


def validate_command_tokens(*values: str) -> None:
    if any(ch in part for part in values for ch in BAD_COMMAND_CHARS):
        raise ValueError("工单、Step 或图层名含无效的命令分隔符。")


def parse_positive_number(
    value: str, default: str, label: str, *, max_value: Optional[float] = None,
) -> Tuple[str, float]:
    """严格解析正十进制数值字符串（拒绝 NaN/Inf/科学计数法/越界），返回 (规范文本, 浮点值)。"""
    text = (value or "").strip()
    if not text:
        text = default
    if not _DECIMAL_RE.match(text):
        raise ValueError(f"{label} 必须是正数：{text}")
    number = float(text)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} 必须大于 0：{text}")
    if max_value is not None and number > max_value:
        limit_str = str(int(max_value)) if float(max_value).is_integer() else str(max_value)
        raise ValueError(f"{label} 不能超过 {limit_str} µm：{text}")
    return text, number


def read_copper_layers(client: GenesisClient, job: str) -> Tuple[LayerMeta, ...]:
    """严格读取矩阵，避免把缺失层型的钻孔层或外形层当成 document。"""
    layers = client.list_layers(job, strict_metadata=True)
    for layer in layers:
        if layer.context == "board" and not layer.layer_type:
            raise RuntimeError(f"矩阵板层 {layer.name} 的 layer_type 为空，无法确认图层类型。")
    return layers


def normalize_layers(layers: Sequence[str]) -> Tuple[str, ...]:
    """按首次出现的拼写去空白、去重。真实目标名称仍须匹配矩阵。"""
    names: Dict[str, str] = {}
    for value in layers:
        name = (value or "").strip()
        if name:
            names.setdefault(name.casefold(), name)
    return tuple(names.values())


def require_copper_targets(
    client: GenesisClient, job: str, action: str, targets: Sequence[str],
) -> Tuple[LayerMeta, ...]:
    """重新核对目标层归属，返回同一时点的矩阵供占用检查复用。"""
    matrix = read_copper_layers(client, job)
    pool = set(candidate_layer_names(action, matrix))
    unknown = [name for name in targets if name not in pool]
    if unknown:
        raise ValueError(f"目标层不是有效{pool_label(action)}：{'、'.join(unknown)}")
    return matrix


def get_select_count(client: GenesisClient) -> int:
    status, answer = client.com("get_select_count")
    if status != "0":
        raise RuntimeError(f"读取选区数量失败（状态码 {status}）：{clip_text(answer)}")
    count = (answer or "").strip()
    if not re.fullmatch(r"[0-9]+", count):
        raise RuntimeError(f"无法确认选区数量：{clip_text(count) or '回显为空'}。")
    return int(count)


def require_selection_count(client: GenesisClient, expected: int) -> None:
    """其他现场查询结束后紧贴选区写命令回读，禁止空选或选区变动时继续。"""
    if expected <= 0 or get_select_count(client) != expected:
        raise RuntimeError("选区数量已变化，已停止写入。")


def present_layers(
    client: GenesisClient, job: str, expected: Sequence[str], *, matrix: Optional[Sequence[LayerMeta]] = None,
) -> List[str]:
    if not expected:
        return []
    keys = {name.strip().casefold() for name in expected if name and name.strip()}
    if matrix is None:
        matrix = read_copper_layers(client, job)
    return [layer.name.strip() for layer in matrix if layer.name.strip().casefold() in keys]


def ensure_layers_absent(
    client: GenesisClient, job: str, expected: Sequence[str], label: str, *,
    matrix: Optional[Sequence[LayerMeta]] = None,
) -> None:
    occupied = present_layers(client, job, expected, matrix=matrix)
    if occupied:
        raise ValueError(f"{label}已存在：{'、'.join(occupied)}。请先核对图层归属或调整后缀。")


def cleanup_command(
    client: GenesisClient, errors: List[str], label: str, command: str, **params: object,
) -> bool:
    if client.communication_failed:
        errors.append(f"通信中断，未能{label}")
        return False
    try:
        client.checked_com(command, **params)
        return True
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        message = f"{label}失败：{str(exc).strip() or type(exc).__name__}"
        errors.append(message)
        logger.warning("%s", message)
        return False


@contextmanager
def stop_on_cleanup(errors: List[str]) -> Iterator[None]:
    """退出隔离作用域后检查收尾状态，已有异常优先向外传递。"""
    if errors:
        raise RuntimeError("上一步收尾失败，已停止后续处理。")
    yield
    if errors:
        raise RuntimeError("收尾失败，已停止后续处理。")


def require_empty_steps(
    client: GenesisClient, job: str, step: str, layer: str, *, include_current: bool = False,
) -> None:
    label = "输出层" if include_current else "临时层"
    # delete_layer 作用于整个工单。逐 Step 复查两遍，拒绝查询期间发生的变化。
    steps = client.list_steps(job, fresh=True)
    if step not in steps or len({s.casefold() for s in steps}) != len(steps):
        raise RuntimeError(f"无法确认完整 Step 列表，已保留{label} {layer}。")
    for _ in range(2):
        for name in steps:
            validate_command_tokens(name)
            if not name or any(ch.isspace() for ch in name):
                raise RuntimeError(f"Step 名称无效，已保留{label} {layer}。")
            if name == step and not include_current:
                continue
            hist = client.do_info(f"-t layer -e {job}/{name}/{layer} -d FEAT_HIST", units="mm")
            if hist.get("gFEAT_HISTtotal") != "0":
                raise RuntimeError(f"无法确认{label} {layer} 在 Step {name} 为空，已保留该层并停止处理。")
        if client.list_steps(job, fresh=True) != steps:
            raise RuntimeError(f"Step 列表已变化，已保留{label} {layer}。")


def cleanup_layers(
    client: GenesisClient, job: str, expected: Sequence[str],
    notes: List[str], errors: List[str], *, label: str = "临时层", step: str = "",
    snapshot: Optional[Sequence[LayerMeta]] = None,
    before_delete: Optional[Callable[[str], None]] = None,
) -> None:
    if not expected:
        return
    if client.communication_failed:
        errors.append(f"通信中断，未能核实或清理{label}：{'、'.join(expected)}")
        return
    removed: List[str] = []
    try:
        verify_active_context(client, job, step, check_step=True)
        matrix = client.list_layers(job, strict_metadata=True, fresh=True)
        if snapshot is not None and matrix != tuple(snapshot):
            raise RuntimeError("矩阵已变化，无法确认图层归属。")
        found = present_layers(client, job, expected, matrix=matrix)
        if any(name not in expected for name in found):
            raise RuntimeError(f"图层名称大小写不符：{'、'.join(found)}")
        for name in expected:
            if name in found:
                require_empty_steps(client, job, step, name)
            if before_delete is not None:
                before_delete(name)
            if name not in found:
                continue
            verify_active_context(client, job, step, check_step=True)
            if client.list_layers(job, strict_metadata=True, fresh=True) != matrix:
                raise RuntimeError("矩阵已变化，无法确认图层归属。")
            if not cleanup_command(client, errors, f"清理{label} {name}", "delete_layer", layer=name):
                break
            matrix = tuple(row for row in matrix if row.name != name)
            actual = client.list_layers(job, strict_metadata=True, fresh=True)
            if actual != matrix:
                if present_layers(client, job, (name,), matrix=actual):
                    raise RuntimeError(f"{label}删除后仍存在：{name}")
                raise RuntimeError(f"清理 {name} 后矩阵出现非预期变化。")
            removed.append(name)
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        detail = str(exc).strip() or type(exc).__name__
        errors.append(f"未能核实或清理{label}（{'、'.join(expected)}）：{detail}")
    if removed:
        notes.append(f"已清理{label}：{'、'.join(removed)}")


def verify_active_context(
    client: GenesisClient, job: str, step: str, *, check_step: bool = False,
) -> Tuple[str, str]:
    active_job, active_step = client.get_active_context(live=True)
    if active_job.casefold() != job.casefold():
        raise ValueError(f"当前料号为 {active_job}，未处理 {job}。请刷新后重新选层。")
    if check_step and active_step.casefold() != step.casefold():
        raise RuntimeError(f"未确认当前编辑页为 {job}/{step}（当前为 {active_job}/{active_step}），已停止操作。")
    return active_job, active_step


def verify_write_scope(
    client: GenesisClient, job: str, step: str, layers: Sequence[str], *, work: str = "",
) -> None:
    """在有损操作前核对编辑页和实际影响层，防止隔离期间切页或选层改变。"""
    verify_active_context(client, job, step, check_step=True)
    if work and client.checked_com("get_work_layer").strip().casefold() != work.casefold():
        raise RuntimeError(f"工作层已变化，已停止处理 {work}。")
    affected = client.checked_com("get_affect_layer").split()
    if {name.casefold() for name in affected} != {name.casefold() for name in layers}:
        raise RuntimeError(f"影响层与预期图层 {'、'.join(layers)} 不一致，已停止处理。")


def select_features(client: GenesisClient, types: str) -> int:
    client.checked_com("sel_multi_feat", operation="select", feat_types=types, include_syms="")
    return get_select_count(client)


def same_snapshot(left: LayerSnapshot, right: LayerSnapshot) -> bool:
    # 顺序未变时直接比较完整图元，换序时仍须保持连续同极性分组。
    return left == right or left.digest() == right.digest()


def surface_snapshot(original: LayerSnapshot) -> LayerSnapshot:
    surfaces = tuple(item for item in original.geometry if item[0][0][0] == "S")
    return LayerSnapshot(len(surfaces), surfaces)


@dataclass
class CopperLayer:
    """隔离加工期间按原图、选区、保留图元和产物依次核验写入范围。"""

    client: GenesisClient
    job: str
    step: str
    work: str
    action: str
    notes: List[str]
    errors: List[str]
    temps: List[str] = field(default_factory=list, init=False)
    count: int = field(default=0, init=False)
    attempted: bool = field(default=False, init=False)
    releasable: Optional[LayerSnapshot] = field(default=None, init=False)

    def _active(self) -> None:
        verify_active_context(self.client, self.job, self.step, check_step=True)

    def _guard(self, layer: str) -> None:
        verify_write_scope(self.client, self.job, self.step, (layer,), work=layer)

    def _snapshot(self, layer: str, *, selection_count: Optional[int] = None) -> LayerSnapshot:
        entity = f"{self.job}/{self.step}/{layer}"
        args = f"-t layer -e {entity} -d FEATURES" + (" -o select" if selection_count is not None else "")
        from xytd_cam.core.genesis_client import info_lines

        with info_lines(self.client, args, units="mm") as lines:
            snapshot = layer_snapshot_from_lines(lines, entity)
        if selection_count is not None:
            count = selection_count
        else:
            hist = self.client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
            count = hist.get("gFEAT_HISTtotal")
        if str(snapshot.count) != str(count):
            raise RuntimeError(f"{layer} 图元数量与回读不一致，已停止处理。")
        return snapshot

    def _digest(self, layer: str, *, selection_count: Optional[int] = None) -> LayerDigest:
        entity = f"{self.job}/{self.step}/{layer}"
        args = f"-t layer -e {entity} -d FEATURES" + (" -o select" if selection_count is not None else "")
        from xytd_cam.core.genesis_client import info_lines

        with info_lines(self.client, args, units="mm") as lines:
            digest = layer_digest_from_lines(lines, entity)
        if selection_count is not None:
            count = selection_count
        else:
            hist = self.client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
            count = hist.get("gFEAT_HISTtotal")
        if str(digest.count) != str(count):
            raise RuntimeError(f"{layer} 图元数量与回读不一致，已停止处理。")
        return digest

    def _check_absent(self, label: str, *names: str) -> None:
        self._active()
        matrix = self.client.list_layers(self.job, strict_metadata=True, fresh=True)
        ensure_layers_absent(self.client, self.job, names, label, matrix=matrix)

    def _check_backup(self, name: str, expected: LayerSnapshot) -> None:
        if self.client.communication_failed:
            raise RuntimeError("通信中断，未复核备份")
        self._active()
        matrix = self.client.list_layers(self.job, strict_metadata=True, fresh=True)
        found = present_layers(self.client, self.job, (name,), matrix=matrix)
        if not found:
            raise RuntimeError(f"未找到备份层 {name}")
        if found != [name]:
            raise RuntimeError(f"备份层 {name} 名称不符：{'、'.join(found)}")
        if not same_snapshot(self._snapshot(name), expected):
            raise RuntimeError(f"备份层 {name} 图元复核不一致")

    def _cleanup(self, backup: str) -> None:
        # 只有允许释放的备份才进入清理范围，且须在前面各临时层删除后重新确认。
        def check(name: str) -> None:
            if name == backup and self.releasable is not None:
                self._check_backup(name, self.releasable)

        names = [*self.temps, backup] if self.releasable is not None else self.temps
        cleanup_layers(self.client, self.job, names, self.notes, self.errors, step=self.step, before_delete=check)

    def _recovery_note(self, name: str, expected: LayerSnapshot) -> str:
        try:
            self._check_backup(name, expected)
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            detail = str(exc).strip() or type(exc).__name__
            status = f"备份 {name} 未确认（{detail}），请勿直接据此恢复"
        else:
            status = f"备份 {name} 图元复核一致，请核对现场后人工恢复"
        self.notes.append(f"{self.job}/{self.step}/{self.work} 写回未确认，{status}。")
        return status

    def _check_source(self, original: LayerSnapshot) -> None:
        self._active()
        require_copper_targets(self.client, self.job, self.action, (self.work,))
        if self._digest(self.work) != snapshot_digest(original):
            raise RuntimeError(f"原层 {self.work} 图元已变化，已停止写回。")

    def _check_selection(self, selected: LayerSnapshot, *, partial: bool = False) -> None:
        """紧邻删除或移出前复核原选区。局部模式必须沿用现场选择。"""
        count = get_select_count(self.client) if partial else select_features(self.client, "surface")
        self._guard(self.work)
        actual = self._digest(self.work, selection_count=count)
        if actual != snapshot_digest(selected):
            raise RuntimeError(
                f"原层 {self.work} 选区已变化（预期 {selected.count} 处，当前 {actual.count} 处），已中止写回。"
            )
        require_selection_count(self.client, count)

    def _append_product(self, output: str, types: str, retained: LayerSnapshot,
                        product: LayerSnapshot, *, failure: str) -> None:
        with stop_on_cleanup(self.errors), self.client.isolated_layer_scope(
            output, work_layer=output, clear_selection=True, restore_state=True,
            strict_snapshot=True, errors=self.errors,
        ):
            self._check_source(retained)
            count = select_features(self.client, types)
            self._guard(output)
            if self._digest(output, selection_count=count) != snapshot_digest(product):
                raise RuntimeError(failure)
            require_selection_count(self.client, count)
            self.client.checked_com("sel_copy_other", target_layer=self.work, **COPY_OTHER)

    def _verify_result(self, retained: LayerSnapshot, product: LayerSnapshot, *, failure: str) -> None:
        self._active()
        if self._digest(self.work) != snapshot_digest_chain(retained, product):
            raise RuntimeError(failure)
