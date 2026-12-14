"""前后端共享数据契约与服务协议（零 GUI 依赖，兼容 Python 3.8+）。"""

from importlib import import_module

from dataclasses import dataclass, field
from typing import NamedTuple, Optional, Protocol, Tuple


@dataclass(frozen=True)
class LayerMeta:
    name: str
    context: str = "misc"
    layer_type: str = "document"
    side: str = "none"


@dataclass(frozen=True)
class MakeDwgContext:
    job: str
    step: str
    layers: Tuple[LayerMeta, ...] = ()
    steps: Tuple[str, ...] = ()


@dataclass(frozen=True)
class MakeDwgRequest:
    job: str
    step: str
    selected_layers: Tuple[str, ...]


@dataclass(frozen=True)
class MakeDwgResult:
    ok: bool
    output_layer: str = ""
    processed_layers: Tuple[str, ...] = ()
    message: str = ""
    rotated_90: bool = False


@dataclass(frozen=True)
class MakeDwgExportRequest:
    job: str
    step: str
    output_layer: str
    output_dir: str
    auto_sort: bool = True


@dataclass(frozen=True)
class MakeDwgExportResult:
    ok: bool
    output_dir: str = ""
    exported_file: str = ""
    sorted_paths: Tuple[str, ...] = ()
    message: str = ""


class MakeDwgServiceProtocol(Protocol):
    def load_context(self) -> MakeDwgContext: ...

    def run(self, request: MakeDwgRequest) -> MakeDwgResult: ...

    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult: ...


@dataclass(frozen=True)
class DockToolItem:
    tool_id: str
    name: str
    group: str
    keywords: Tuple[str, ...] = ()
    description: str = ""
    enabled: bool = True
    badge: str = ""


@dataclass(frozen=True)
class GenesisConnectionStatus:
    connected: bool
    session_id: str = ""
    message: str = ""


@dataclass(frozen=True)
class DockLaunchResult:
    ok: bool
    tool_id: str
    message: str = ""


class DockServiceProtocol(Protocol):
    def list_tools(self) -> Tuple[DockToolItem, ...]: ...

    def list_groups(self) -> Tuple[str, ...]: ...

    def check_connection(self) -> GenesisConnectionStatus: ...

    def create_tool_service(self, tool_id: str) -> object: ...


@dataclass(frozen=True)
class FengbianLayerStatus:
    source_layer: str
    temp_layer: str
    target_layer: str
    source_exists: bool = True
    target_exists: bool = True


@dataclass(frozen=True)
class FengbianContext:
    job: str
    step: str
    mode: str  # "2l" | "4l"
    title: str
    pairs: Tuple[FengbianLayerStatus, ...] = ()

    @property
    def missing_layers(self) -> Tuple[str, ...]:
        missing = []
        for pair in self.pairs:
            if not pair.source_exists and pair.source_layer not in missing:
                missing.append(pair.source_layer)
            if not pair.target_exists and pair.target_layer not in missing:
                missing.append(pair.target_layer)
        return tuple(missing)


@dataclass(frozen=True)
class FengbianRequest:
    job: str
    step: str
    mode: str


@dataclass(frozen=True)
class FengbianResult:
    ok: bool
    mode: str
    processed_targets: Tuple[str, ...] = ()
    message: str = ""


class FengbianServiceProtocol(Protocol):
    def load_context(self) -> FengbianContext: ...

    def run(self, request: FengbianRequest) -> FengbianResult: ...


@dataclass(frozen=True)
class OutputTgzContext:
    job: str
    step: str
    default_output_dir: str
    archive_filename: str


@dataclass(frozen=True)
class OutputTgzRequest:
    job: str
    output_dir: str
    overwrite: bool = True
    save_before_export: bool = False
    auto_sort: bool = False


@dataclass(frozen=True)
class OutputTgzResult:
    ok: bool
    output_dir: str = ""
    output_file: str = ""
    file_size_bytes: int = 0
    message: str = ""
    sorted_paths: Tuple[str, ...] = ()


class OutputTgzServiceProtocol(Protocol):
    def load_context(self) -> OutputTgzContext: ...

    def run(self, request: OutputTgzRequest) -> OutputTgzResult: ...


@dataclass(frozen=True)
class DxfLayerOption:
    name: str
    mirror: bool = False


@dataclass(frozen=True)
class OutputDxfContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    default_output_dir: str = ""
    default_prefix: str = ""


@dataclass(frozen=True)
class OutputDxfRequest:
    job: str
    step: str
    output_dir: str
    layers: Tuple[DxfLayerOption, ...]
    prefix: str = ""
    output_files: str = "multiple"  # "multiple" | "single"
    x_scale: float = 1.0
    y_scale: float = 1.0
    outline_preprocess: bool = True
    auto_sort: bool = False


@dataclass(frozen=True)
class OutputDxfResult:
    ok: bool
    output_dir: str = ""
    exported_files: Tuple[str, ...] = ()
    message: str = ""
    sorted_paths: Tuple[str, ...] = ()


class OutputDxfServiceProtocol(Protocol):
    def load_context(self) -> OutputDxfContext: ...

    def run(self, request: OutputDxfRequest) -> OutputDxfResult: ...


@dataclass(frozen=True)
class GerberLayerOption:
    name: str
    mirror: bool = False
    polarity: str = "positive"  # "positive" | "negative"
    x_scale: float = 1.0
    y_scale: float = 1.0
    angle: int = 0


@dataclass(frozen=True)
class NetlistMismatchGroup:
    kind: str  # "short" | "broken"
    ref_nets: Tuple[str, ...] = ()
    target_nets: Tuple[str, ...] = ()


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


@dataclass(frozen=True)
class OutputGerberContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    default_output_dir: str = ""
    default_prefix: str = ""


@dataclass(frozen=True)
class OutputGerberRequest:
    job: str
    step: str
    output_dir: str
    layers: Tuple[GerberLayerOption, ...]
    prefix: str = ""
    suffix: str = ".gbr"
    netlist_check: bool = False
    netlist_ref_step: str = "orig"
    netlist_cur_step: str = "edit"
    auto_sort: bool = False


@dataclass(frozen=True)
class OutputGerberResult:
    ok: bool
    output_dir: str = ""
    exported_files: Tuple[str, ...] = ()
    message: str = ""
    netlist_report: Optional[NetlistCompareReport] = None
    sorted_paths: Tuple[str, ...] = ()


class OutputGerberServiceProtocol(Protocol):
    def load_context(self) -> OutputGerberContext: ...

    def run(self, request: OutputGerberRequest) -> OutputGerberResult: ...


@dataclass(frozen=True)
class OutputDrlContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    default_output_dir: str = ""
    default_machine: str = "lt_excellon"


@dataclass(frozen=True)
class OutputDrlRequest:
    job: str
    step: str
    output_dir: str
    layers: Tuple[str, ...]
    machine: str = "lt_excellon"
    x_scale: float = 1.0
    y_scale: float = 1.0
    mirror: bool = False
    angle: int = 0
    auto_sort: bool = False


@dataclass(frozen=True)
class OutputDrlResult:
    ok: bool
    output_dir: str = ""
    exported_files: Tuple[str, ...] = ()
    message: str = ""
    sorted_paths: Tuple[str, ...] = ()


class OutputDrlServiceProtocol(Protocol):
    def load_context(self) -> OutputDrlContext: ...

    def run(self, request: OutputDrlRequest) -> OutputDrlResult: ...


@dataclass(frozen=True)
class EndholePlacement:
    symbol: str
    diameter_um: float
    x: float
    y: float


@dataclass(frozen=True)
class EndholeContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    default_drill_layer: str = ""
    tool_sizes_um: Tuple[float, ...] = ()
    tools_by_layer: Tuple[Tuple[str, Tuple[float, ...]], ...] = ()


@dataclass(frozen=True)
class EndholeRequest:
    job: str
    step: str
    drill_layer: str
    start_x: float = 20.0
    start_y: float = -10.0
    gap_mm: float = 1.0
    direction: str = "horizontal"  # "horizontal" | "vertical"


@dataclass(frozen=True)
class EndholeResult:
    ok: bool
    drill_layer: str = ""
    placements: Tuple[EndholePlacement, ...] = ()
    message: str = ""


class EndholeServiceProtocol(Protocol):
    def load_context(self) -> EndholeContext: ...

    def load_tools(self, job: str, step: str, drill_layer: str) -> Tuple[float, ...]: ...

    def apply(self, request: EndholeRequest) -> EndholeResult: ...


@dataclass(frozen=True)
class GoldAreaContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    pnl_available: bool = False
    missing_layers: Tuple[str, ...] = ()
    error_message: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.job and self.step and not self.missing_layers and not self.error_message)


@dataclass(frozen=True)
class GoldAreaRequest:
    job: str
    step: str


@dataclass(frozen=True)
class GoldAreaResult:
    ok: bool
    step: str = ""
    area_mm2: float = 0.0
    area_dm2: float = 0.0
    unit_hint: str = ""
    raw_text: str = ""
    cleanup_notes: Tuple[str, ...] = ()
    message: str = ""


class GoldAreaServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> GoldAreaContext: ...

    def compute(self, request: GoldAreaRequest) -> GoldAreaResult: ...


@dataclass(frozen=True)
class NetlistCompareContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    missing_steps: Tuple[str, ...] = ()
    error_message: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.job and not self.missing_steps and not self.error_message)


@dataclass(frozen=True)
class NetlistCompareRequest:
    job: str


@dataclass(frozen=True)
class NetlistCompareResult:
    ok: bool
    job: str = ""
    cleanup_notes: Tuple[str, ...] = ()
    message: str = ""


class NetlistCompareServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> NetlistCompareContext: ...

    def run(self, request: NetlistCompareRequest) -> NetlistCompareResult: ...


@dataclass(frozen=True)
class SlotLayerInfo:
    """钻孔层的刀具概况（仅钻孔处理用，含槽孔刀计数）。"""

    name: str
    tool_count: int = 0
    slot_count: int = 0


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


@dataclass(frozen=True)
class SlotAddOneContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[SlotLayerInfo, ...] = ()
    default_layers: Tuple[str, ...] = ()
    error_message: str = ""
    tools_by_layer: Tuple[Tuple[str, Tuple[SlotTool, ...]], ...] = ()

    @property
    def ready(self) -> bool:
        return bool(self.job and self.step and not self.error_message)


@dataclass(frozen=True)
class SlotAddOneRequest:
    job: str
    step: str
    layers: Tuple[str, ...] = ()


@dataclass(frozen=True)
class SlotAddOneResult:
    ok: bool
    step: str = ""
    layers: Tuple[str, ...] = ()
    changed: int = 0
    details: Tuple[str, ...] = ()
    skipped: Tuple[str, ...] = ()
    message: str = ""


class SlotAddOneServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> SlotAddOneContext: ...

    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]: ...

    def apply(self, request: SlotAddOneRequest) -> SlotAddOneResult: ...


@dataclass(frozen=True)
class DeleteDupHoleContext:
    """删除重孔上下文：当前工单/Step + 参与检查的钻孔层。"""

    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[str, ...] = ()
    error_message: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.job and self.step and self.layers and not self.error_message)


@dataclass(frozen=True)
class DeleteDupHoleRequest:
    job: str
    step: str
    layers: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DeleteDupHoleResult:
    ok: bool
    step: str = ""
    layers: Tuple[str, ...] = ()
    raw_text: str = ""
    cleanup_notes: Tuple[str, ...] = ()
    message: str = ""


class DeleteDupHoleServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> DeleteDupHoleContext: ...

    def run(self, request: DeleteDupHoleRequest) -> DeleteDupHoleResult: ...


@dataclass(frozen=True)
class LineCheckContext:
    """线宽线距检查上下文：当前工单/Step + 可选线路层（只列 GTL/GBL/L2~L11）。"""

    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[str, ...] = ()
    error_message: str = ""
    empty_layers: Tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return bool(self.job and self.step and self.layers and not self.error_message)


@dataclass(frozen=True)
class LineCheckRequest:
    job: str
    step: str
    layers: Tuple[str, ...] = ()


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
class LineCheckResult:
    """检查结果：最小线距/最小线宽及其出现数量，均带单位文本。"""

    ok: bool
    step: str = ""
    layers: Tuple[str, ...] = ()
    min_spacing: str = ""
    min_spacing_count: int = 0
    min_width: str = ""
    min_width_count: int = 0
    raw_text: str = ""
    notes: Tuple[str, ...] = ()
    message: str = ""
    spacing_place: LineCheckPlace = field(default_factory=LineCheckPlace)
    width_place: LineCheckPlace = field(default_factory=LineCheckPlace)
    empty_layers: Tuple[str, ...] = ()
    no_trace_layers: Tuple[str, ...] = ()
    spacing_threshold_mm: str = ""
    warning_banner: str = ""
    warning_level: str = ""


@dataclass(frozen=True)
class LineCheckLocateRequest:
    """把 Genesis 图形窗口定位到某一处测量，在对应线路层上显示具体位置。"""

    kind: str                       # "spacing" | "width"
    place: LineCheckPlace = field(default_factory=LineCheckPlace)
    index: int = 1                  # 结果窗口里的测量序号（预留翻看同分类其它位置）
    job: str = ""
    step: str = ""


@dataclass(frozen=True)
class LineCheckLocateResult:
    ok: bool
    message: str = ""


class LineCheckServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> LineCheckContext: ...

    def run(self, request: LineCheckRequest) -> LineCheckResult: ...

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult: ...

    def close_results(self, job: str = "", step: str = "") -> None: ...


@dataclass(frozen=True)
class InstallerContext:
    app_name: str
    version: str
    default_install_dir: str
    detected_genesis_dir: str = ""
    detected_genesis_dirs: Tuple[str, ...] = ()
    hotkey: str = "F10"
    existing_f10_script: str = ""
    already_installed: bool = False


@dataclass(frozen=True)
class InstallRequest:
    install_dir: str
    genesis_dir: str
    hotkey: str = "F10"


@dataclass(frozen=True)
class InstallResult:
    ok: bool
    install_dir: str = ""
    genesis_dir: str = ""
    csh_path: str = ""
    bindings_path: str = ""
    backup_path: str = ""
    message: str = ""


class InstallerServiceProtocol(Protocol):
    def load_context(self) -> InstallerContext: ...

    def inspect_genesis_dir(self, genesis_dir: str) -> Tuple[bool, str]: ...

    def install(self, request: InstallRequest, on_progress=None) -> InstallResult: ...

    def uninstall(self, request: InstallRequest, on_progress=None) -> InstallResult: ...


@dataclass(frozen=True)
class RecorderContext:
    default_log_dir: str
    default_output_dir: str
    detected_log_count: int = 0
    log_dir_valid: bool = True
    status_message: str = ""


@dataclass(frozen=True)
class RecorderNote:
    timestamp: str
    elapsed_seconds: int
    text: str


@dataclass(frozen=True)
class RecorderSnapshot:
    recording: bool
    elapsed_seconds: int = 0
    command_count: int = 0
    clean_command_count: int = 0
    note_count: int = 0
    active_jobs: Tuple[str, ...] = ()
    recent_commands: Tuple[str, ...] = ()


@dataclass(frozen=True)
class RecorderExportRequest:
    feature_name: str
    description: str
    output_dir: str
    log_dir: str


@dataclass(frozen=True)
class RecorderExportResult:
    ok: bool
    zip_path: str = ""
    output_dir: str = ""
    command_count: int = 0
    clean_command_count: int = 0
    note_count: int = 0
    jobs: Tuple[str, ...] = ()
    steps: Tuple[str, ...] = ()
    message: str = ""


class RecorderServiceProtocol(Protocol):
    def load_context(self) -> RecorderContext: ...

    def inspect_log_dir(self, log_dir: str) -> Tuple[bool, str]: ...

    def start_recording(self, log_dir: str) -> None: ...

    def poll_snapshot(self) -> RecorderSnapshot: ...

    def add_note(self, text: str) -> RecorderNote: ...

    def stop_and_export(self, request: RecorderExportRequest) -> RecorderExportResult: ...

    def cancel_recording(self) -> None: ...


@dataclass(frozen=True)
class AlignFrameLine:
    index: int
    x: float
    y_bottom: float
    y_top: float
    start_at_top: bool


@dataclass(frozen=True)
class AlignFrameContext:
    job: str
    step: str
    frame_layer: str = "mk"
    frame_layer_exists: bool = False
    profile_width: float = 0.0
    profile_height: float = 0.0
    profile_ymin: float = 0.0
    profile_ymax: float = 0.0
    template_height: float = 0.0
    template_ymax: float = 0.0
    delta_y: float = 0.0
    board_layer_count: int = 0
    vertical_lines: Tuple[AlignFrameLine, ...] = ()
    ready: bool = False
    already_aligned: bool = False
    warning_message: str = ""
    error_message: str = ""
    detected_pcs: int = 0
    spec_text_layers: Tuple[str, ...] = ()
    break_text_layers: Tuple[str, ...] = ()
    current_spec_sample: str = ""
    steps: Tuple[str, ...] = ()


@dataclass(frozen=True)
class AlignFrameRequest:
    job: str
    step: str
    frame_layer: str = "mk"
    update_spec_text: bool = True
    pcs_count: Optional[int] = None
    break_top_text: bool = True


@dataclass(frozen=True)
class AlignFrameResult:
    ok: bool
    delta_y: float = 0.0
    stretched_lines: int = 0
    message: str = ""
    updated_text_layers: Tuple[str, ...] = ()
    broken_text_layers: Tuple[str, ...] = ()
    spec_text: str = ""


class AlignFrameServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> AlignFrameContext: ...

    def run(self, request: AlignFrameRequest) -> AlignFrameResult: ...


@dataclass(frozen=True)
class MarkSmtCorner:
    corner: str  # "BL" | "TL" | "TR" | "BR"
    label: str
    smt_x: float
    smt_y: float
    mark_x: float
    mark_y: float
    is_asymmetric: bool = False


@dataclass(frozen=True)
class MarkSmtLayerTarget:
    role: str  # "drill" | "copper" | "solder_mask" | "emi" | "outline"
    layer_name: str
    exists: bool
    smt_symbol: str
    mark_symbol: str = ""
    add_labels: bool = False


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
        return self.step.strip().lower() == "set"

    @property
    def matched_layers(self) -> Tuple[str, ...]:
        return tuple(item.layer_name for item in self.targets if item.exists)

    @property
    def missing_layers(self) -> Tuple[str, ...]:
        return tuple(item.layer_name for item in self.targets if not item.exists)


@dataclass(frozen=True)
class AddMarkSmtRequest:
    job: str
    step: str
    edge_side: str = "left_right"  # "left_right" | "top_bottom"
    edge_x_mm: float = 2.5
    edge_y_mm: float = 2.5
    mark_spacing_mm: float = 5.0
    asymmetric_offset_mm: float = 5.0
    include_labels: bool = True


@dataclass(frozen=True)
class AddMarkSmtResult:
    ok: bool
    written_layers: Tuple[str, ...] = ()
    skipped_layers: Tuple[str, ...] = ()
    corners: Tuple[MarkSmtCorner, ...] = ()
    total_features: int = 0
    message: str = ""


class AddMarkSmtServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> AddMarkSmtContext: ...

    def run(self, request: AddMarkSmtRequest) -> AddMarkSmtResult: ...


@dataclass(frozen=True)
class StretchEdgeContext:
    job: str
    step: str
    work_layer: str = ""
    selected_feature_count: int = 0
    selected_box_count: int = 0
    layers: Tuple[LayerMeta, ...] = ()
    steps: Tuple[str, ...] = ()
    profile_available: bool = False
    profile_source: str = ""  # "disk_profile" | "prof_limits" | ""
    ready: bool = False
    warning_message: str = ""
    error_message: str = ""


@dataclass(frozen=True)
class StretchEdgeRequest:
    job: str
    step: str
    work_layer: str
    mode: str = "auto_near"  # "auto_near" | "manual_edges"
    ref_type: str = "profile"  # "profile" | "layer" | "none"
    ref_layer: str = ""
    direction: str = "out"  # "out" | "in"
    offset_mm: float = 0.3
    near_threshold_mm: float = 1.0
    edges: Tuple[str, ...] = ()


@dataclass(frozen=True)
class StretchEdgeResult:
    ok: bool
    work_layer: str = ""
    processed_boxes: int = 0
    modified_boxes: int = 0
    unchanged_boxes: int = 0
    moved_edges: int = 0
    message: str = ""


class StretchEdgeServiceProtocol(Protocol):
    def load_context(self, step: Optional[str] = None) -> StretchEdgeContext: ...

    def run(self, request: StretchEdgeRequest) -> StretchEdgeResult: ...


class ToolSpec(NamedTuple):
    module: str
    class_name: str
    actions: Tuple[str, ...]
    options: Optional[dict] = None

    @property
    def service(self):
        return getattr(import_module(self.module), self.class_name)


_RUN_ACTIONS = ("load_context", "run")
TOOL_SPECS = {
    "makedwg": ToolSpec("xytd_cam.modules.makedwg", "MakeDwgService", (*_RUN_ACTIONS, "export_dwg")),
    "fengbian_2l": ToolSpec("xytd_cam.modules.fengbian", "FengbianService", (*_RUN_ACTIONS, "run_if_ready"), {"mode": "2l"}),
    "fengbian_4l": ToolSpec("xytd_cam.modules.fengbian", "FengbianService", (*_RUN_ACTIONS, "run_if_ready"), {"mode": "4l"}),
    "output_tgz": ToolSpec("xytd_cam.modules.output_tgz", "OutputTgzService", _RUN_ACTIONS),
    "output_dxf": ToolSpec("xytd_cam.modules.output_dxf", "OutputDxfService", _RUN_ACTIONS),
    "output_gerber": ToolSpec("xytd_cam.modules.output_gerber", "OutputGerberService", _RUN_ACTIONS),
    "output_drl": ToolSpec("xytd_cam.modules.output_drl", "OutputDrlService", _RUN_ACTIONS),
    "endhole": ToolSpec("xytd_cam.modules.endhole", "EndholeService", ("load_context", "load_tools", "apply")),
    "align_frame": ToolSpec("xytd_cam.modules.align_frame", "AlignFrameService", _RUN_ACTIONS),
    "add_mark_smt": ToolSpec("xytd_cam.modules.add_mark_smt", "AddMarkSmtService", _RUN_ACTIONS),
    "stretch_edge": ToolSpec("xytd_cam.modules.stretch_edge", "StretchEdgeService", _RUN_ACTIONS),
    "gold_area": ToolSpec("xytd_cam.modules.gold_area", "GoldAreaService", ("load_context", "compute")),
    "netlist_compare": ToolSpec("xytd_cam.modules.netlist_compare", "NetlistCompareService", _RUN_ACTIONS),
    "slot_add_one": ToolSpec("xytd_cam.modules.slot_add_one", "SlotAddOneService", ("load_context", "load_tools", "apply")),
    "delete_dup_hole": ToolSpec("xytd_cam.modules.delete_dup_hole", "DeleteDupHoleService", _RUN_ACTIONS),
    "line_check": ToolSpec("xytd_cam.modules.line_check", "LineCheckService", (*_RUN_ACTIONS, "locate", "close_results")),
}
