"""通用字段、单体图、工作台、铜皮及输出相关的数据契约。"""

from __future__ import annotations

from dataclasses import dataclass, make_dataclass
from typing import Optional, Tuple


# RPC 注册、类型提示解析和旧的序列化数据均依赖原模块名。
_CONTRACT_MODULE = __package__ + ".contracts"


def _record(name, *fields, **properties):
    """标准 dataclass 字段元组和只读属性。复杂计算保留显式类定义。"""
    return make_dataclass(name, fields, frozen=True, module=_CONTRACT_MODULE,
                          namespace=properties or None)


_JOB_STEP = (("job", str), ("step", str))
_STEPS = ("steps", "Tuple[str, ...]", ())
_LAYERS = ("layers", "Tuple[LayerMeta, ...]", ())
_MESSAGE = ("message", str, "")
_SORTED = ("sorted_paths", "Tuple[str, ...]", ())


LayerMeta = _record("LayerMeta",
    ("name", str), ("context", str, "misc"), ("layer_type", str, "document"), ("side", str, "none"),
)

MakeDwgContext = _record("MakeDwgContext", *_JOB_STEP, _LAYERS, _STEPS)
MakeDwgFrameConfig = _record("MakeDwgFrameConfig",
    ("enabled", bool, True), ("drawer", str, "冯威"), ("reviewer", str, "刘红军"),
    ("qae", str, "易娟娟"), ("approver", str, "郭辰升"), ("revision", str, "A0"),
    ("change_note", str, "首次打样"), ("max_fill_ratio", float, 0.99),
)
SmtBom = _record("SmtBom",
    ("rows", "Tuple[Tuple[str, ...], ...]", ()),
    ("merges", "Tuple[Tuple[int, int, int, int], ...]", ()),
    ("source", str, ""), ("reserve_pct", int, 0),
)

@dataclass(frozen=True)
class MakeDwgStandard:
    __module__ = _CONTRACT_MODULE
    names: str
    title: str
    side: str
    enabled: bool = True


@dataclass(frozen=True)
class MakeDwgMaterial:
    __module__ = _CONTRACT_MODULE
    title: str
    base: str
    top: str
    bottom: str
    enabled: bool = True


@dataclass(frozen=True)
class MakeDwgRules:
    __module__ = _CONTRACT_MODULE
    standard: Tuple[MakeDwgStandard, ...]
    materials: Tuple[MakeDwgMaterial, ...]
    top_title: str = "正面辅料"
    bottom_title: str = "反面辅料"


@dataclass(frozen=True)
class MakeDwgOverride:
    __module__ = _CONTRACT_MODULE
    key: str
    title: str = ""
    side: str = ""
    # 留空沿用配置。single 表示单独成图，material 表示并入指定面的辅料。
    kind: str = ""


@dataclass(frozen=True)
class MakeDwgUnit:
    __module__ = _CONTRACT_MODULE
    members: Tuple[str, ...]
    title: str
    side: str
    material: bool = False
    unknown: Tuple[str, ...] = ()

    @property
    def key(self):
        return ("@" + self.side) if self.material else self.members[0]

    @property
    def geometry(self):
        return self.members, self.side, self.material


MakeDwgLabel = _record("MakeDwgLabel",
    ("text", str), ("x", float), ("y", float), ("width", float), ("height", float), ("box_height", float),
)
MakeDwgRequest = _record("MakeDwgRequest",
    *_JOB_STEP, ("selected_layers", "Tuple[str, ...]"), ("add_frame", bool, True),
    ("frame_config", "Optional[MakeDwgFrameConfig]", None),
    ("col_gap_mm", float, 0.0), ("row_gap_mm", float, 0.0),
    ("max_cols", int, 0), ("rotation_deg", int, -1),
    ("clip_outside", bool, True), ("mirror_mode", str, "mirror"),
    ("frame_variant", str, "dwg"),
    ("bom", "Optional[SmtBom]", None),
    ("rules", "Optional[MakeDwgRules]", None), ("overrides", "Tuple[MakeDwgOverride, ...]", ()),
    ("show_labels", bool, True), ("label_height_mm", float, 0.0), ("label_gap_mm", float, 0.0),
    ("outline_source", str, "profile"),
)
MakeDwgResult = _record("MakeDwgResult",
    ("ok", bool), ("output_layer", str, ""), ("processed_layers", "Tuple[str, ...]", ()), _MESSAGE,
    ("rotated_90", bool, False), ("frame_applied", bool, False), ("frame_scale", float, 0.0),
    ("canvas_digest", str, ""), ("frame_digest", str, ""),
    ("created_layers", "Tuple[str, ...]", ()),
    ("units", "Tuple[MakeDwgUnit, ...]", ()), ("labels", "Tuple[MakeDwgLabel, ...]", ()),
    ("output_layers", "Tuple[str, ...]", ()),
)
MakeDwgPreviewCell = _record("MakeDwgPreviewCell",
    ("name", str), ("x", float), ("y", float), ("width", float), ("height", float),
    ("rotated", bool, False), ("mirrored", bool, False), ("group", str, ""),
    ("outline_x", float, 0.0), ("outline_y", float, 0.0),
)
MakeDwgLayoutPreview = _record("MakeDwgLayoutPreview",
    ("ok", bool), ("cells", "Tuple[MakeDwgPreviewCell, ...]", ()), ("width", float, 0.0),
    ("height", float, 0.0), ("outline_width", float, 0.0), ("outline_height", float, 0.0),
    ("rotation_deg", int, 0), ("columns", int, 0), ("rows", int, 0), _MESSAGE,
    ("frame_applied", bool, False), ("frame_scale", float, 0.0),
    ("frame_outer_width", float, 0.0), ("frame_outer_height", float, 0.0),
    ("frame_segments", "Tuple[Tuple[float, float, float, float], ...]", ()),
    ("outline_segments", "Tuple[Tuple[float, float, float, float], ...]", ()),
    ("mirror_mode", str, "mirror"),
    ("bom_text", "Tuple[Tuple[float, float, float, float, str], ...]", ()),
    ("units", "Tuple[MakeDwgUnit, ...]", ()), ("labels", "Tuple[MakeDwgLabel, ...]", ()),
)
MakeDwgExportRequest = _record("MakeDwgExportRequest",
    *_JOB_STEP, ("output_layer", str), ("output_dir", str), ("auto_sort", bool, True),
    ("add_frame", bool, False), ("frame_config", "Optional[MakeDwgFrameConfig]", None),
    ("cleanup_after_export", bool, True), ("canvas_digest", str, ""), ("frame_digest", str, ""),
    ("frame_variant", str, "dwg"),
    ("created_layers", "Tuple[str, ...]", ()),
    ("bom", "Optional[SmtBom]", None),
    ("labels", "Tuple[MakeDwgLabel, ...]", ()),
    ("output_layers", "Tuple[str, ...]", ()),
)
MakeDwgExportResult = _record("MakeDwgExportResult",
    ("ok", bool), ("output_dir", str, ""), ("exported_file", str, ""), _SORTED, _MESSAGE,
    ("cleaned", bool, False), ("deleted_layers", "Tuple[str, ...]", ()),
    ("labels_stale", bool, False),
)
DockToolItem = _record("DockToolItem",
    ("tool_id", str), ("name", str), ("group", str), ("keywords", "Tuple[str, ...]", ()),
    ("description", str, ""), ("enabled", bool, True), ("badge", str, ""),
)
GenesisConnectionStatus = _record("GenesisConnectionStatus", ("connected", bool), ("session_id", str, ""), _MESSAGE)
DockLaunchResult = _record("DockLaunchResult", ("ok", bool), ("tool_id", str), _MESSAGE)

DEFAULT_SUFFIX = "_cu"
DEFAULT_GRID_WIDTH = "200"
DEFAULT_GRID_SPACING = "400"
DEFAULT_HOLE_THRESHOLD = "500"
DEFAULT_TEARDROP_COPPER = "100"
DEFAULT_TEARDROP_HOLE = "100"
DEFAULT_GAP_SIZE = "100"
DEFAULT_CHAMFER_RADIUS = "300"
DEFAULT_SMOOTH_MODE = "small"

CopperContext = _record("CopperContext",
    ("job", str), ("step", str), _STEPS, _LAYERS,
    ("work_layer", str, ""), ("copper_layers", "Tuple[str, ...]", ()), ("error_message", str, ""),
    ready=property(lambda self: bool(self.job and self.step and self.copper_layers and not self.error_message)),
)
CopperRequest = _record("CopperRequest",
    *_JOB_STEP, ("action", str), ("mode", str, "whole"), ("work_layer", str, ""),
    ("layers", "Tuple[str, ...]", ()),
    ("suffix", str, DEFAULT_SUFFIX), ("outline", bool, False),
    ("grid_width", str, DEFAULT_GRID_WIDTH), ("grid_spacing", str, DEFAULT_GRID_SPACING),
    ("hole_threshold", str, DEFAULT_HOLE_THRESHOLD),
    ("teardrop_copper", str, DEFAULT_TEARDROP_COPPER), ("teardrop_hole", str, DEFAULT_TEARDROP_HOLE),
    ("gap_size", str, DEFAULT_GAP_SIZE),
    ("chamfer_radius", str, DEFAULT_CHAMFER_RADIUS), ("smooth_mode", str, DEFAULT_SMOOTH_MODE),
)
CopperResult = _record("CopperResult",
    ("ok", bool), _MESSAGE, ("action", str, ""), ("mode", str, ""), ("work_layer", str, ""),
    ("selected_count", int, 0), ("cleanup_notes", "Tuple[str, ...]", ()),
)

COPPER_TOOLS = (
    "linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper",
    "fill_gap", "teardrop", "chamfer", "smooth_copper",
)

FENGBIAN_TITLES = {
    "pnl": "PNL封边", "mesh_pnl": "网格PNL封边", "vent_pnl": "排气槽PNL封边",
    "complex": "复杂产品封边", "set": "SET封边",
}

FengbianLayerStatus = _record("FengbianLayerStatus",
    ("source_layer", str), ("temp_layer", str), ("target_layer", str), ("source_exists", bool, True),
    ("target_exists", bool, True),
)

@dataclass(frozen=True)
class FengbianContext:
    __module__ = _CONTRACT_MODULE
    job: str
    step: str
    mode: str  # FENGBIAN_TITLES 中的模式
    title: str
    pairs: Tuple[FengbianLayerStatus, ...] = ()

    @property
    def active_pairs(self) -> Tuple[FengbianLayerStatus, ...]:
        """源层与目标层均存在、实际参与执行的层对。"""
        return tuple(pair for pair in self.pairs if pair.source_exists and pair.target_exists)

    @property
    def skipped_pairs(self) -> Tuple[FengbianLayerStatus, ...]:
        """源层与目标层均不存在、PNL/SET 模式下自动跳过的层对。"""
        return tuple(pair for pair in self.pairs if not pair.source_exists and not pair.target_exists)

    @property
    def partial_pairs(self) -> Tuple[FengbianLayerStatus, ...]:
        """仅源层或仅目标层存在的不成对异常层对。"""
        return tuple(pair for pair in self.pairs if pair.source_exists != pair.target_exists)

    @property
    def missing_layers(self) -> Tuple[str, ...]:
        if self.mode in FENGBIAN_TITLES:
            names = [
                pair.target_layer if pair.source_exists else pair.source_layer
                for pair in self.partial_pairs
            ]
            return tuple(dict.fromkeys(names))
        names = (layer for pair in self.pairs for layer, exists in (
            (pair.source_layer, pair.source_exists), (pair.target_layer, pair.target_exists),
        ) if not exists)
        return tuple(dict.fromkeys(names))


FengbianRequest = _record("FengbianRequest", *_JOB_STEP, ("mode", str),
    ("fill_angles", Tuple[Tuple[str, str], ...], ()), ("only_selected", bool, False),
    ("layer_styles", Tuple[Tuple[str, str], ...], ()),
)
FengbianResult = _record("FengbianResult",
    ("ok", bool), ("mode", str), ("processed_targets", "Tuple[str, ...]", ()), _MESSAGE,
)

OutputTgzContext = _record("OutputTgzContext", *_JOB_STEP, ("default_output_dir", str), ("archive_filename", str))
OutputTgzRequest = _record("OutputTgzRequest",
    ("job", str), ("output_dir", str), ("overwrite", bool, True), ("save_before_export", bool, False),
    ("auto_sort", bool, False),
)
OutputTgzResult = _record("OutputTgzResult",
    ("ok", bool), ("output_dir", str, ""), ("output_file", str, ""), ("file_size_bytes", int, 0), _MESSAGE,
    _SORTED,
)

DxfLayerOption = _record("DxfLayerOption", ("name", str), ("mirror", bool, False))

OutputDxfContext = _record("OutputDxfContext",
    *_JOB_STEP, _STEPS, _LAYERS, ("default_output_dir", str, ""), ("default_prefix", str, ""),
)
OutputDxfRequest = _record("OutputDxfRequest",
    *_JOB_STEP, ("output_dir", str), ("layers", "Tuple[DxfLayerOption, ...]"), ("prefix", str, ""),
    ("output_files", str, "multiple"), ("x_scale", float, 1.0), ("y_scale", float, 1.0),
    ("outline_preprocess", bool, True), ("auto_sort", bool, False),
)
OutputDxfResult = _record("OutputDxfResult",
    ("ok", bool), ("output_dir", str, ""), ("exported_files", "Tuple[str, ...]", ()), _MESSAGE, _SORTED,
)

GerberLayerOption = _record("GerberLayerOption",
    ("name", str), ("mirror", bool, False), ("polarity", str, "positive"), ("x_scale", float, 1.0),
    ("y_scale", float, 1.0), ("angle", int, 0),
)

NetlistMismatchGroup = _record("NetlistMismatchGroup",
    ("kind", str), ("ref_nets", "Tuple[str, ...]", ()), ("target_nets", "Tuple[str, ...]", ()),
)

@dataclass(frozen=True)
class NetlistCompareReport:
    __module__ = _CONTRACT_MODULE
    ref_step: str
    target_step: str
    short_count: int = 0
    broken_count: int = 0
    mismatches: Tuple[NetlistMismatchGroup, ...] = ()
    raw_summary: str = ""
    genesis_page_opened: bool = False

    @property
    def has_defects(self) -> bool:
        return self.short_count > 0 or self.broken_count > 0


OutputGerberContext = _record("OutputGerberContext",
    *_JOB_STEP, _STEPS, _LAYERS, ("default_output_dir", str, ""), ("default_prefix", str, ""),
)
OutputGerberRequest = _record("OutputGerberRequest",
    *_JOB_STEP, ("output_dir", str), ("layers", "Tuple[GerberLayerOption, ...]"), ("prefix", str, ""),
    ("suffix", str, ".gbr"), ("netlist_check", bool, False), ("netlist_ref_step", str, "orig"),
    ("netlist_cur_step", str, "edit"), ("auto_sort", bool, False),
)
OutputGerberResult = _record("OutputGerberResult",
    ("ok", bool), ("output_dir", str, ""), ("exported_files", "Tuple[str, ...]", ()), _MESSAGE,
    ("netlist_report", "Optional[NetlistCompareReport]", None), _SORTED,
)

OutputDrlContext = _record("OutputDrlContext",
    *_JOB_STEP, _STEPS, _LAYERS, ("default_output_dir", str, ""), ("default_machine", str, "lt_excellon"),
)
OutputDrlRequest = _record("OutputDrlRequest",
    *_JOB_STEP, ("output_dir", str), ("layers", "Tuple[str, ...]"), ("machine", str, "lt_excellon"),
    ("x_scale", float, 1.0), ("y_scale", float, 1.0), ("mirror", bool, False), ("angle", int, 0),
    ("auto_sort", bool, False),
    # 快捷选择保存完整板钻层清单。明确只选主钻、手动取消的层不作为自动排除的空层。
    ("board_layers", "Tuple[str, ...]", ()),
    ("manual_omissions", "Tuple[str, ...]", ()),
)
OutputDrlResult = _record("OutputDrlResult",
    ("ok", bool), ("output_dir", str, ""), ("exported_files", "Tuple[str, ...]", ()), _MESSAGE, _SORTED,
    # 沿用既有回执字段。「未执行删除重孔」允许改参数重试，清孔已开始或结果不明须先刷新。
    requires_refresh=property(lambda self: not self.ok and (bool(self.exported_files) or any(
        flag in self.message for flag in ("删除重孔可能已修改工单", "已执行删除重孔", "已删除重孔", "结果未知",
                                         "未回滚", "收尾失败", "已交付", "未确认当前编辑页", "切页未确认", "已尝试清孔")
    ))),
)

EndholePlacement = _record("EndholePlacement", ("symbol", str), ("diameter_um", float), ("x", float), ("y", float))

EndholeContext = _record("EndholeContext",
    *_JOB_STEP, _STEPS, _LAYERS, ("default_drill_layer", str, ""), ("tool_sizes_um", "Tuple[float, ...]", ()),
    ("tools_by_layer", "Tuple[Tuple[str, Tuple[float, ...]], ...]", ()),
)
EndholeRequest = _record("EndholeRequest",
    *_JOB_STEP, ("drill_layer", str), ("start_x", float, 20.0), ("start_y", float, -10.0),
    ("gap_mm", float, 1.0), ("direction", str, "horizontal"),
)
EndholeResult = _record("EndholeResult",
    ("ok", bool), ("drill_layer", str, ""), ("placements", "Tuple[EndholePlacement, ...]", ()), _MESSAGE,
)

GoldAreaContext = _record("GoldAreaContext",
    *_JOB_STEP, _STEPS, _LAYERS, ("pnl_available", bool, False), ("missing_layers", "Tuple[str, ...]", ()),
    ("error_message", str, ""),
    ("active_sides", "Tuple[Tuple[str, str], ...]", ()),
    ready=property(lambda self: bool(self.job and self.step and not self.missing_layers and not self.error_message)),
)
GoldAreaRequest = _record("GoldAreaRequest", ("job", str), ("step", str))
GoldAreaResult = _record("GoldAreaResult",
    ("ok", bool), ("step", str, ""), ("area_mm2", float, 0.0), ("area_dm2", float, 0.0),
    ("unit_hint", str, ""), ("raw_text", str, ""), ("cleanup_notes", "Tuple[str, ...]", ()), _MESSAGE,
)
