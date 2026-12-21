"""前后端共享数据契约与工具注册表（零 GUI 依赖，兼容 Python 3.8+）。"""

from __future__ import annotations

from importlib import import_module
from dataclasses import dataclass, field, make_dataclass
from typing import NamedTuple, Optional, Tuple

from xytd_cam.core.step_naming import PRESET_ORIG_EDIT, ROLE_SET, is_step_role


def _record(name, *fields, **properties):
    """标准 dataclass 字段元组和只读属性。复杂计算保留显式类定义。"""
    return make_dataclass(name, fields, frozen=True,
                          namespace={"__module__": __name__, **properties})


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
    ("change_note", str, "首次打样"), ("max_fill_ratio", float, 0.86),
)
SmtBom = _record("SmtBom",
    ("rows", "Tuple[Tuple[str, ...], ...]", ()),
    ("merges", "Tuple[Tuple[int, int, int, int], ...]", ()),
    ("source", str, ""), ("reserve_pct", int, 0),
)

@dataclass(frozen=True)
class MakeDwgStandard:
    names: str
    title: str
    side: str
    enabled: bool = True


@dataclass(frozen=True)
class MakeDwgMaterial:
    title: str
    base: str
    top: str
    bottom: str
    enabled: bool = True


@dataclass(frozen=True)
class MakeDwgRules:
    standard: Tuple[MakeDwgStandard, ...]
    materials: Tuple[MakeDwgMaterial, ...]
    top_title: str = "正面辅料"
    bottom_title: str = "反面辅料"


@dataclass(frozen=True)
class MakeDwgOverride:
    key: str
    title: str = ""
    side: str = ""
    # 留空沿用配置。single 表示单独成图，material 表示并入指定面的辅料。
    kind: str = ""


@dataclass(frozen=True)
class MakeDwgUnit:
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
)
MakeDwgResult = _record("MakeDwgResult",
    ("ok", bool), ("output_layer", str, ""), ("processed_layers", "Tuple[str, ...]", ()), _MESSAGE,
    ("rotated_90", bool, False), ("frame_applied", bool, False), ("frame_scale", float, 0.0),
    ("canvas_digest", str, ""), ("frame_digest", str, ""),
    ("created_layers", "Tuple[str, ...]", ()),
    ("units", "Tuple[MakeDwgUnit, ...]", ()), ("labels", "Tuple[MakeDwgLabel, ...]", ()),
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

FengbianLayerStatus = _record("FengbianLayerStatus",
    ("source_layer", str), ("temp_layer", str), ("target_layer", str), ("source_exists", bool, True),
    ("target_exists", bool, True),
)

@dataclass(frozen=True)
class FengbianContext:
    job: str
    step: str
    mode: str  # "pnl" | "set"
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
        if self.mode in ("pnl", "set"):
            names = [
                pair.target_layer if pair.source_exists else pair.source_layer
                for pair in self.partial_pairs
            ]
            return tuple(dict.fromkeys(names))
        names = (layer for pair in self.pairs for layer, exists in (
            (pair.source_layer, pair.source_exists), (pair.target_layer, pair.target_exists),
        ) if not exists)
        return tuple(dict.fromkeys(names))


FengbianRequest = _record("FengbianRequest", *_JOB_STEP, ("mode", str))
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
)
OutputDrlResult = _record("OutputDrlResult",
    ("ok", bool), ("output_dir", str, ""), ("exported_files", "Tuple[str, ...]", ()), _MESSAGE, _SORTED,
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

NetlistCompareContext = _record("NetlistCompareContext",
    *_JOB_STEP, _STEPS, ("missing_steps", "Tuple[str, ...]", ()), ("error_message", str, ""),
    ("orig_step", str, ""), ("edit_step", str, ""),
    ready=property(lambda self: bool(self.job and not self.missing_steps and not self.error_message)),
)
NetlistCompareRequest = _record("NetlistCompareRequest", ("job", str))
NetlistCompareResult = _record("NetlistCompareResult",
    ("ok", bool), ("job", str, ""), ("cleanup_notes", "Tuple[str, ...]", ()), _MESSAGE,
)
SlotLayerInfo = _record("SlotLayerInfo", ("name", str), ("tool_count", int, 0), ("slot_count", int, 0))

@dataclass(frozen=True)
class SlotTool:
    """单把刀的槽孔尾数改写预览（尺寸单位 µm）。"""

    number: int
    shape: str = "hole"
    finish_size_um: int = 0
    drill_size_um: int = 0
    new_drill_size_um: int = 0

    @property
    def changed(self) -> bool:
        return self.new_drill_size_um > 0 and self.new_drill_size_um != self.drill_size_um


SlotAddOneContext = _record("SlotAddOneContext",
    *_JOB_STEP, _STEPS, ("layers", "Tuple[SlotLayerInfo, ...]", ()), ("default_layers", "Tuple[str, ...]", ()),
    ("error_message", str, ""), ("tools_by_layer", "Tuple[Tuple[str, Tuple[SlotTool, ...]], ...]", ()),
    ready=property(lambda self: bool(self.job and self.step and not self.error_message)),
)
SlotAddOneRequest = _record("SlotAddOneRequest", *_JOB_STEP, ("layers", "Tuple[str, ...]", ()))
SlotAddOneResult = _record("SlotAddOneResult",
    ("ok", bool), ("step", str, ""), ("layers", "Tuple[str, ...]", ()), ("changed", int, 0),
    ("details", "Tuple[str, ...]", ()), ("skipped", "Tuple[str, ...]", ()), _MESSAGE,
)

DeleteDupHoleContext = _record("DeleteDupHoleContext",
    ("job", str), ("step", str), _STEPS, ("layers", "Tuple[str, ...]", ()), ("error_message", str, ""),
    ready=property(lambda self: bool(self.job and self.step and self.layers and not self.error_message)),
)
DeleteDupHoleRequest = _record("DeleteDupHoleRequest", *_JOB_STEP, ("layers", "Tuple[str, ...]", ()))
DeleteDupHoleResult = _record("DeleteDupHoleResult",
    ("ok", bool), ("step", str, ""), ("layers", "Tuple[str, ...]", ()), ("raw_text", str, ""),
    ("cleanup_notes", "Tuple[str, ...]", ()), _MESSAGE,
)

DrillBigSmallContext = _record("DrillBigSmallContext",
    ("job", str), ("step", str), _STEPS, ("layers", "Tuple[str, ...]", ()), ("error_message", str, ""),
    ready=property(lambda self: bool(self.job and self.step and self.layers and not self.error_message)),
)
DrillBigSmallRequest = _record("DrillBigSmallRequest", *_JOB_STEP, ("layers", "Tuple[str, ...]", ()))
DrillBigSmallResult = _record("DrillBigSmallResult",
    ("ok", bool), ("step", str, ""), ("layers", "Tuple[str, ...]", ()),
    ("max_um", int, 0), ("min_um", int, 0),
    ("max_layer", str, ""), ("max_tool", int, 0),
    ("min_layer", str, ""), ("min_tool", int, 0),
    ("tool_count", int, 0), ("details", "Tuple[str, ...]", ()),
    ("failed_layers", "Tuple[str, ...]", ()), _MESSAGE,
)

DrillResizeLayerInfo = _record("DrillResizeLayerInfo",
    ("name", str), ("tool_count", int, 0), ("drill_count", int, 0),
)
DrillClearance = _record("DrillClearance",
    ("first", "Tuple[str, int]"), ("second", "Tuple[str, int]"),
    ("gap_um", float), ("location", str),
)
DrillResizeContext = _record("DrillResizeContext",
    *_JOB_STEP, _STEPS, ("layers", "Tuple[DrillResizeLayerInfo, ...]", ()),
    ("tools_by_layer", "Tuple[Tuple[str, Tuple[SlotTool, ...]], ...]", ()),
    ("error_message", str, ""),
    ("unread_layers", "Tuple[str, ...]", ()),
    ("warning_message", str, ""),
    ("analysis", "Optional[DrillAnalysisResult]", None),
    ("clearances", "Tuple[DrillClearance, ...]", ()),
    ("counts", "Tuple[Tuple[str, int, int], ...]", ()),
    ("snapshot", str, ""),
    # 只读统计按矩阵层序保存实际在用的 (刀号, 刀径 µm)。None 表示读表失败，空元组表示空层。
    ("diameters", "Tuple[Tuple[str, Optional[Tuple[Tuple[int, int], ...]]], ...]", ()),
    ready=property(lambda self: bool(self.job and self.step and self.layers and not self.error_message
                                     and self.snapshot and not self.unread_layers and self.analysis
                                     and self.analysis.ok and not self.analysis.incomplete)),
)
DrillResizePick = _record("DrillResizePick", ("layer", str), ("tool_number", int))
DrillResizeRequest = _record("DrillResizeRequest",
    *_JOB_STEP, ("picks", "Tuple[DrillResizePick, ...]", ()), ("snapshot", str, ""),
)
DrillResizeResult = _record("DrillResizeResult",
    ("ok", bool), ("step", str, ""), ("layers", "Tuple[str, ...]", ()), ("changed", int, 0),
    ("details", "Tuple[str, ...]", ()), ("skipped", "Tuple[str, ...]", ()), _MESSAGE,
)

DrillSpacingFinding = _record("DrillSpacingFinding",
    ("category", str), ("screen", str, ""), ("layer", str, ""),
    ("x", str, ""), ("y", str, ""), ("distance_um", int, 0), ("index", int, 1),
)
DrillAnalysisContext = _record("DrillAnalysisContext",
    ("job", str), ("step", str), _STEPS, ("layers", "Tuple[str, ...]", ()), ("error_message", str, ""),
    ready=property(lambda self: bool(self.job and self.step and self.layers and not self.error_message)),
)
DrillAnalysisRequest = _record("DrillAnalysisRequest", *_JOB_STEP)
DrillAnalysisResult = _record("DrillAnalysisResult",
    ("ok", bool), ("step", str, ""), ("min_distance_um", int, 0),
    ("category", str, ""), ("screen", str, ""), ("layer", str, ""), ("x", str, ""), ("y", str, ""),
    ("finding_count", int, 0), ("findings", "Tuple[DrillSpacingFinding, ...]", ()),
    ("raw_text", str, ""), ("notes", "Tuple[str, ...]", ()),
    ("incomplete", bool, False), _MESSAGE,
)

LineCheckContext = _record("LineCheckContext",
    ("job", str), ("step", str), _STEPS, ("layers", "Tuple[str, ...]", ()), ("error_message", str, ""),
    ("empty_layers", "Tuple[str, ...]", ()),
    ready=property(lambda self: bool(self.job and self.step and self.layers and not self.error_message)),
)
LineCheckRequest = _record("LineCheckRequest", *_JOB_STEP, ("layers", "Tuple[str, ...]", ()), ("check_job", bool, False))

@dataclass(frozen=True)
class LineCheckPlace:
    """一处测量的具体位置（供「查看栏」显示与定位）。坐标单位 mm。"""

    category: str = ""          # 结果分类屏幕名 / D 码符号名
    layer: str = ""             # 所在层
    x: str = ""                 # mm 文本
    y: str = ""
    index: int = 1              # 结果窗口里的测量序号（goto_measure）
    job: str = ""
    step: str = ""
    size_mm: str = ""
    span_mm: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.layer and self.x and self.y)

    @property
    def text(self) -> str:
        if not self.ready:
            return "未取到位置"
        return f"{self.layer}  ({self.x}, {self.y}) mm"


@dataclass(frozen=True)
class LineFinding:
    kind: str
    category: str
    place: LineCheckPlace
    source: str
    note: str = ""
    count: int = 1


def line_check_level(states: Tuple[str, ...]) -> str:
    """原稿和单只线检共用的状态优先级。未知状态保守提示复核。"""
    if {"制程异常", "网络短路", "检查不完整"}.intersection(states):
        return "danger"
    if "待复核" in states:
        return "warn"
    if "同网提示" in states:
        return "info"
    return "success" if states == ("检查通过",) else "warn"


LineCheckResult = _record("LineCheckResult",
    ("ok", bool), ("step", str, ""), ("layers", "Tuple[str, ...]", ()), ("min_spacing", str, ""),
    ("min_spacing_count", int, 0), ("min_width", str, ""), ("min_width_count", int, 0), ("raw_text", str, ""),
    ("notes", "Tuple[str, ...]", ()), _MESSAGE,
    ("spacing_place", LineCheckPlace, field(default_factory=LineCheckPlace)),
    ("width_place", LineCheckPlace, field(default_factory=LineCheckPlace)),
    ("empty_layers", "Tuple[str, ...]", ()), ("no_trace_layers", "Tuple[str, ...]", ()),
    ("spacing_threshold_mm", str, ""), ("warning_banner", str, ""), ("warning_level", str, ""),
    ("findings", "Tuple[LineFinding, ...]", ()), ("states", "Tuple[str, ...]", ()),
)
LineCheckLocateRequest = _record("LineCheckLocateRequest",
    ("kind", str), ("place", LineCheckPlace, field(default_factory=LineCheckPlace)), ("index", int, 1),
    ("job", str, ""), ("step", str, ""),
)
LineCheckLocateResult = _record("LineCheckLocateResult", ("ok", bool), _MESSAGE)

InstallerContext = _record("InstallerContext",
    ("app_name", str), ("version", str), ("default_install_dir", str), ("detected_genesis_dir", str, ""),
    ("detected_genesis_dirs", "Tuple[str, ...]", ()), ("hotkey", str, "F10"), ("existing_f10_script", str, ""),
    ("already_installed", bool, False), ("step_naming_preset", str, PRESET_ORIG_EDIT),
)
InstallRequest = _record("InstallRequest",
    ("install_dir", str), ("genesis_dir", str), ("hotkey", str, "F10"),
    ("step_naming_preset", str, PRESET_ORIG_EDIT), ("password", str, ""),
)
InstallResult = _record("InstallResult",
    ("ok", bool), ("install_dir", str, ""), ("genesis_dir", str, ""), ("csh_path", str, ""),
    ("bindings_path", str, ""), ("backup_path", str, ""), _MESSAGE, ("warning", str, ""),
)

RecorderContext = _record("RecorderContext",
    ("default_log_dir", str), ("default_output_dir", str), ("detected_log_count", int, 0),
    ("log_dir_valid", bool, True), ("status_message", str, ""),
)
RecorderNote = _record("RecorderNote", ("timestamp", str), ("elapsed_seconds", int), ("text", str))

RecorderSnapshot = _record("RecorderSnapshot",
    ("recording", bool), ("elapsed_seconds", int, 0), ("command_count", int, 0),
    ("clean_command_count", int, 0), ("note_count", int, 0), ("active_jobs", "Tuple[str, ...]", ()),
    ("recent_commands", "Tuple[str, ...]", ()),
)
RecorderExportRequest = _record("RecorderExportRequest",
    ("feature_name", str), ("description", str), ("output_dir", str), ("log_dir", str),
)
RecorderExportResult = _record("RecorderExportResult",
    ("ok", bool), ("zip_path", str, ""), ("output_dir", str, ""), ("command_count", int, 0),
    ("clean_command_count", int, 0), ("note_count", int, 0), ("jobs", "Tuple[str, ...]", ()), _STEPS, _MESSAGE,
)
AlignFrameLine = _record("AlignFrameLine",
    ("index", int), ("x", float), ("y_bottom", float), ("y_top", float), ("start_at_top", bool),
)

AlignFrameContext = _record("AlignFrameContext",
    *_JOB_STEP, ("frame_layer", str, "mk"), ("frame_layer_exists", bool, False), ("profile_width", float, 0.0),
    ("profile_height", float, 0.0), ("profile_ymin", float, 0.0), ("profile_ymax", float, 0.0),
    ("template_height", float, 0.0), ("template_ymax", float, 0.0), ("delta_y", float, 0.0),
    ("board_layer_count", int, 0), ("vertical_lines", "Tuple[AlignFrameLine, ...]", ()),
    ("ready", bool, False), ("already_aligned", bool, False), ("warning_message", str, ""),
    ("error_message", str, ""), ("detected_pcs", int, 0), ("spec_text_layers", "Tuple[str, ...]", ()),
    ("break_text_layers", "Tuple[str, ...]", ()), ("current_spec_sample", str, ""), _STEPS,
    ("all_layer_count", int, 0), ("frame_layers", "Tuple[str, ...]", ()),
    ("reference_layers", "Tuple[str, ...]", ()),
)
AlignFrameRequest = _record("AlignFrameRequest",
    *_JOB_STEP, ("frame_layer", str, "mk"), ("update_spec_text", bool, True),
    ("pcs_count", "Optional[int]", None), ("break_top_text", bool, True),
)
AlignFrameResult = _record("AlignFrameResult",
    ("ok", bool), ("delta_y", float, 0.0), ("stretched_lines", int, 0), _MESSAGE,
    ("updated_text_layers", "Tuple[str, ...]", ()), ("broken_text_layers", "Tuple[str, ...]", ()),
    ("spec_text", str, ""),
)

MarkSmtCorner = _record("MarkSmtCorner",
    ("corner", str), ("label", str), ("smt_x", float), ("smt_y", float), ("mark_x", float), ("mark_y", float),
    ("is_asymmetric", bool, False),
)
MarkSmtLayerTarget = _record("MarkSmtLayerTarget",
    ("role", str), ("layer_name", str), ("exists", bool), ("smt_symbol", str), ("mark_symbol", str, ""),
    ("add_labels", bool, False),
)

@dataclass(frozen=True)
class AddMarkSmtContext:
    job: str
    step: str
    profile_xmin: float = 0.0
    profile_ymin: float = 0.0
    profile_xmax: float = 0.0
    profile_ymax: float = 0.0
    targets: Tuple[MarkSmtLayerTarget, ...] = ()
    ready: bool = False
    warning_message: str = ""
    error_message: str = ""
    steps: Tuple[str, ...] = ()

    @property
    def profile_width(self) -> float:
        return max(0.0, round(self.profile_xmax - self.profile_xmin, 6))

    @property
    def profile_height(self) -> float:
        return max(0.0, round(self.profile_ymax - self.profile_ymin, 6))

    @property
    def is_set_step(self) -> bool:
        return is_step_role(self.step, ROLE_SET)

    @property
    def matched_layers(self) -> Tuple[str, ...]:
        return tuple(item.layer_name for item in self.targets if item.exists)

    @property
    def missing_layers(self) -> Tuple[str, ...]:
        return tuple(item.layer_name for item in self.targets if not item.exists)


AddMarkSmtRequest = _record("AddMarkSmtRequest",
    *_JOB_STEP, ("edge_side", str, "left_right"), ("edge_x_mm", float, 2.5), ("edge_y_mm", float, 2.5),
    ("mark_spacing_mm", float, 5.0), ("asymmetric_offset_mm", float, 5.0), ("include_labels", bool, True),
)
AddMarkSmtResult = _record("AddMarkSmtResult",
    ("ok", bool), ("written_layers", "Tuple[str, ...]", ()), ("skipped_layers", "Tuple[str, ...]", ()),
    ("corners", "Tuple[MarkSmtCorner, ...]", ()), ("total_features", int, 0), _MESSAGE,
)

StretchEdgeContext = _record("StretchEdgeContext",
    *_JOB_STEP, ("work_layer", str, ""), ("selected_feature_count", int, 0), ("selected_box_count", int, 0),
    _LAYERS, _STEPS, ("profile_available", bool, False), ("profile_source", str, ""), ("ready", bool, False),
    ("warning_message", str, ""), ("error_message", str, ""),
)
StretchEdgeRequest = _record("StretchEdgeRequest",
    *_JOB_STEP, ("work_layer", str), ("mode", str, "auto_near"), ("ref_type", str, "profile"),
    ("ref_layer", str, ""), ("direction", str, "out"), ("offset_mm", float, 0.3),
    ("near_threshold_mm", float, 1.0), ("edges", "Tuple[str, ...]", ()),
)
StretchEdgeResult = _record("StretchEdgeResult",
    ("ok", bool), ("work_layer", str, ""), ("processed_boxes", int, 0), ("modified_boxes", int, 0),
    ("unchanged_boxes", int, 0), ("moved_edges", int, 0), _MESSAGE,
)

CharEditContext = _record("CharEditContext",
    *_JOB_STEP, _LAYERS, _STEPS, ("work_layer", str, ""), ("selected_count", int, 0),
)
CharEditRequest = _record("CharEditRequest",
    *_JOB_STEP, ("work_layer", str, ""), ("height", float, 0.8), ("dot_diameter", float, 0.12),
    ("spacing", float, 0.1), ("direction", str, "X"), ("selected_count", int, 0),
)
CharEditResult = _record("CharEditResult",
    ("ok", bool), ("work_layer", str, ""), ("processed_chars", int, 0), ("symbol", str, ""),
    _MESSAGE, ("cleanup_notes", "Tuple[str, ...]", ()),
)


@dataclass(frozen=True)
class OriginContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    outline: str = ""
    target: str = ""
    target_exists: bool = False
    work_layer: str = ""
    error_message: str = ""

    @property
    def ready(self):
        return bool(self.job and self.step and not self.error_message)


@dataclass(frozen=True)
class OriginRequest:
    job: str
    step: str
    action: str
    outline: str = ""
    layers: Tuple[str, ...] = ()
    target: str = ""
    stages: Tuple[str, ...] = ()
    token: str = ""
    confirmed: bool = False
    index: int = 0
    completed: Tuple[str, ...] = ()


@dataclass(frozen=True)
class OriginResult:
    ok: bool
    message: str = ""
    token: str = ""
    stale: bool = False
    requires_confirmation: bool = False
    completed: Tuple[str, ...] = ()
    issues: Tuple[str, ...] = ()
    points: Tuple[Tuple[float, float], ...] = ()
    segments: Tuple[Tuple[float, float, float, float], ...] = ()
    old_segments: Tuple[Tuple[float, float, float, float], ...] = ()
    profile: Tuple[Tuple[float, float], ...] = ()
    dx: float = 0.0
    dy: float = 0.0
    count: int = 0
    added_pads: int = 0


class ToolSpec(NamedTuple):
    module: str
    class_name: str
    actions: Tuple[str, ...]
    options: Optional[dict] = None

    @property
    def service(self):
        return getattr(import_module(self.module), self.class_name)


_RUN_ACTIONS = ("load_context", "run")
_TOOL_ACTIONS = ("load_context", "load_tools", "apply")
GEOMETRY_TOOLS = ("prepare_origin", "zero_point", "tidy_outline", "build_profile")
OPERATION_TOOLS = ("construct_pads", "select_pad", "delete_plus_layers", "copy_edit")
_ORIGIN_ACTIONS = ("load_context", "preview", "run", "locate")
TOOL_SPECS = {
    **{name: ToolSpec("xytd_cam.modules.origin_geometry", "OriginGeometryService",
                      _ORIGIN_ACTIONS, {"action": name}) for name in GEOMETRY_TOOLS},
    **{name: ToolSpec("xytd_cam.modules.origin_operations", "OriginOperationsService",
                      _ORIGIN_ACTIONS, {"action": name}) for name in OPERATION_TOOLS},
    "analyze_width_spacing": ToolSpec("xytd_cam.modules.line_check", "LineCheckService",
                                     (*_RUN_ACTIONS, "locate", "close_results"), {"origin": True}),
    "makedwg": ToolSpec("xytd_cam.modules.makedwg", "MakeDwgService", (*_RUN_ACTIONS, "export_dwg", "preview_layout")),
    "makedwg_smt": ToolSpec("xytd_cam.modules.makedwg", "MakeDwgService",
                            (*_RUN_ACTIONS, "export_dwg", "preview_layout"), {"frame_variant": "smt"}),
    "fengbian_pnl": ToolSpec("xytd_cam.modules.fengbian",
                             "FengbianService", (*_RUN_ACTIONS, "run_if_ready"), {"mode": "pnl"}),
    "fengbian_set": ToolSpec("xytd_cam.modules.fengbian",
                             "FengbianService", (*_RUN_ACTIONS, "run_if_ready"), {"mode": "set"}),
    "output_tgz": ToolSpec("xytd_cam.modules.output_tgz", "OutputTgzService", _RUN_ACTIONS),
    "output_dxf": ToolSpec("xytd_cam.modules.output_dxf", "OutputDxfService", _RUN_ACTIONS),
    "output_gerber": ToolSpec("xytd_cam.modules.output_gerber", "OutputGerberService", _RUN_ACTIONS),
    "output_drl": ToolSpec("xytd_cam.modules.output_drl", "OutputDrlService", _RUN_ACTIONS),
    "endhole": ToolSpec("xytd_cam.modules.endhole", "EndholeService", _TOOL_ACTIONS),
    "align_frame": ToolSpec("xytd_cam.modules.align_frame", "AlignFrameService", _RUN_ACTIONS),
    "add_mark_smt": ToolSpec("xytd_cam.modules.add_mark_smt", "AddMarkSmtService", _RUN_ACTIONS),
    "stretch_edge": ToolSpec("xytd_cam.modules.stretch_edge", "StretchEdgeService", _RUN_ACTIONS),
    "char_edit": ToolSpec("xytd_cam.modules.char_edit", "CharEditService", _RUN_ACTIONS),
    "gold_area": ToolSpec("xytd_cam.modules.gold_area", "GoldAreaService", ("load_context", "compute")),
    "netlist_compare": ToolSpec("xytd_cam.modules.netlist_compare", "NetlistCompareService", _RUN_ACTIONS),
    "slot_add_one": ToolSpec("xytd_cam.modules.slot_add_one", "SlotAddOneService", _TOOL_ACTIONS),
    "delete_dup_hole": ToolSpec("xytd_cam.modules.delete_dup_hole", "DeleteDupHoleService", _RUN_ACTIONS),
    "drill_resize": ToolSpec("xytd_cam.modules.drill_resize", "DrillResizeService", _TOOL_ACTIONS),
    "line_check": ToolSpec("xytd_cam.modules.line_check", "LineCheckService",
                           (*_RUN_ACTIONS, "locate", "close_results")),
    **{name: ToolSpec("xytd_cam.modules.copper_script", "CopperScriptService",
                      _RUN_ACTIONS, {"action": name}) for name in COPPER_TOOLS},
}
