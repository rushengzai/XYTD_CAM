"""图层、单体图、原稿及图形编辑。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple

from xytd_cam.core.step_naming import ROLE_SET, is_step_role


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
class MakeDwgFrameConfig:
    enabled: bool = True
    drawer: str = "冯威"
    reviewer: str = "刘红军"
    qae: str = "易娟娟"
    approver: str = "郭辰升"
    revision: str = "A0"
    change_note: str = "首次打样"
    max_fill_ratio: float = 0.99


@dataclass(frozen=True)
class SmtBom:
    rows: Tuple[Tuple[str, ...], ...] = ()
    merges: Tuple[Tuple[int, int, int, int], ...] = ()
    source: str = ""
    reserve_pct: int = 0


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


@dataclass(frozen=True)
class MakeDwgLabel:
    text: str
    x: float
    y: float
    width: float
    height: float
    box_height: float


@dataclass(frozen=True)
class MakeDwgRequest:
    job: str
    step: str
    selected_layers: Tuple[str, ...]
    add_frame: bool = True
    frame_config: Optional[MakeDwgFrameConfig] = None
    col_gap_mm: float = 0.0
    row_gap_mm: float = 0.0
    max_cols: int = 0
    rotation_deg: int = -1
    clip_outside: bool = True
    mirror_mode: str = "mirror"
    frame_variant: str = "dwg"
    bom: Optional[SmtBom] = None
    rules: Optional[MakeDwgRules] = None
    overrides: Tuple[MakeDwgOverride, ...] = ()
    show_labels: bool = True
    label_height_mm: float = 0.0
    label_gap_mm: float = 0.0
    outline_source: str = "profile"
    bom_placement: str = "auto"

    def __post_init__(self):
        if self.bom_placement not in ("auto", "top", "right"):
            raise ValueError("BOM 位置必须为 auto、top 或 right。")


@dataclass(frozen=True)
class MakeDwgResult:
    ok: bool
    output_layer: str = ""
    processed_layers: Tuple[str, ...] = ()
    message: str = ""
    rotated_90: bool = False
    frame_applied: bool = False
    frame_scale: float = 0.0
    canvas_digest: str = ""
    frame_digest: str = ""
    created_layers: Tuple[str, ...] = ()
    units: Tuple[MakeDwgUnit, ...] = ()
    labels: Tuple[MakeDwgLabel, ...] = ()
    output_layers: Tuple[str, ...] = ()
    resolved_bom_placement: str = ""


@dataclass(frozen=True)
class MakeDwgPreviewCell:
    name: str
    x: float
    y: float
    width: float
    height: float
    rotated: bool = False
    mirrored: bool = False
    group: str = ""
    outline_x: float = 0.0
    outline_y: float = 0.0


@dataclass(frozen=True)
class MakeDwgLayoutPreview:
    ok: bool
    cells: Tuple[MakeDwgPreviewCell, ...] = ()
    width: float = 0.0
    height: float = 0.0
    outline_width: float = 0.0
    outline_height: float = 0.0
    rotation_deg: int = 0
    columns: int = 0
    rows: int = 0
    message: str = ""
    frame_applied: bool = False
    frame_scale: float = 0.0
    frame_outer_width: float = 0.0
    frame_outer_height: float = 0.0
    frame_segments: Tuple[Tuple[float, float, float, float], ...] = ()
    outline_segments: Tuple[Tuple[float, float, float, float], ...] = ()
    mirror_mode: str = "mirror"
    bom_text: Tuple[Tuple[float, float, float, float, str], ...] = ()
    units: Tuple[MakeDwgUnit, ...] = ()
    labels: Tuple[MakeDwgLabel, ...] = ()
    resolved_bom_placement: str = ""


@dataclass(frozen=True)
class MakeDwgExportRequest:
    job: str
    step: str
    output_layer: str
    output_dir: str
    auto_sort: bool = True
    add_frame: bool = False
    frame_config: Optional[MakeDwgFrameConfig] = None
    cleanup_after_export: bool = True
    canvas_digest: str = ""
    frame_digest: str = ""
    frame_variant: str = "dwg"
    created_layers: Tuple[str, ...] = ()
    bom: Optional[SmtBom] = None
    labels: Tuple[MakeDwgLabel, ...] = ()
    output_layers: Tuple[str, ...] = ()
    bom_placement: str = "auto"

    def __post_init__(self):
        if self.bom_placement not in ("auto", "top", "right"):
            raise ValueError("BOM 位置必须为 auto、top 或 right。")


@dataclass(frozen=True)
class MakeDwgExportResult:
    ok: bool
    output_dir: str = ""
    exported_file: str = ""
    sorted_paths: Tuple[str, ...] = ()
    message: str = ""
    cleaned: bool = False
    deleted_layers: Tuple[str, ...] = ()
    labels_stale: bool = False


@dataclass(frozen=True)
class LineCheckContext:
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
    check_job: bool = False
    spacing_limit_mm: Optional[float] = None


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
    x1: str = ""
    y1: str = ""
    x2: str = ""
    y2: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.layer and self.x and self.y)

    @property
    def has_ruler(self) -> bool:
        return bool(self.ready and self.x1 and self.y1 and self.x2 and self.y2)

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
    filtered = tuple(state for state in states if state != "同网提示")
    if {"制程异常", "网络短路", "检查不完整"}.intersection(filtered):
        return "danger"
    if "待复核" in filtered:
        return "warn"
    return "success" if filtered == ("检查通过",) else "warn"


@dataclass(frozen=True)
class LineCheckResult:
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
    findings: Tuple[LineFinding, ...] = ()
    states: Tuple[str, ...] = ()
    min_annular: str = ""
    min_annular_count: int = 0
    annular_place: LineCheckPlace = field(default_factory=LineCheckPlace)
    min_pth2c: str = ""
    pth2c_place: LineCheckPlace = field(default_factory=LineCheckPlace)
    spacing_limit_mm: Optional[float] = None


@dataclass(frozen=True)
class LineCheckLocateRequest:
    kind: str
    place: LineCheckPlace = field(default_factory=LineCheckPlace)
    index: int = 1
    job: str = ""
    step: str = ""
    ruler_layer: str = ""
    spacing_limit_mm: Optional[float] = None


@dataclass(frozen=True)
class LineCheckLocateResult:
    ok: bool
    message: str = ""
    ruler_layer: str = ""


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
    all_layer_count: int = 0
    frame_layers: Tuple[str, ...] = ()
    reference_layers: Tuple[str, ...] = ()
    profile_xmin: float = 0.0
    profile_xmax: float = 0.0
    template_width: float = 0.0
    template_xmax: float = 0.0
    delta_x: float = 0.0
    horizontal_line_count: int = 0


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
    delta_x: float = 0.0
    stretched_horizontal_lines: int = 0


@dataclass(frozen=True)
class MarkSmtCorner:
    corner: str
    label: str
    smt_x: float
    smt_y: float
    mark_x: float
    mark_y: float
    is_asymmetric: bool = False


@dataclass(frozen=True)
class MarkSmtLayerTarget:
    role: str
    layer_name: str
    exists: bool
    smt_symbol: str
    mark_symbol: str = ""
    add_labels: bool = False
    add_frame: bool = False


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


@dataclass(frozen=True)
class AddMarkSmtRequest:
    job: str
    step: str
    edge_side: str = "left_right"
    edge_x_mm: float = 2.5
    edge_y_mm: float = 2.5
    mark_spacing_mm: float = 5.0
    asymmetric_offset_mm: float = 5.0
    include_labels: bool = True
    add_gko_frame: bool = True


@dataclass(frozen=True)
class AddMarkSmtResult:
    ok: bool
    written_layers: Tuple[str, ...] = ()
    skipped_layers: Tuple[str, ...] = ()
    corners: Tuple[MarkSmtCorner, ...] = ()
    total_features: int = 0
    message: str = ""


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
    profile_source: str = ""
    ready: bool = False
    warning_message: str = ""
    error_message: str = ""


@dataclass(frozen=True)
class StretchEdgeRequest:
    job: str
    step: str
    work_layer: str
    mode: str = "auto_near"
    ref_type: str = "profile"
    ref_layer: str = ""
    direction: str = "out"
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


@dataclass(frozen=True)
class CharSelectionInfo:
    work_layer: str = ""
    selected_count: int = 0
    selection_token: str = ""
    changed: bool = True
    status: str = "empty"
    source_kind: str = ""
    char_count: int = 0
    group_count: int = 0
    height: Optional[float] = None
    dot_diameter: Optional[float] = None
    spacing: Optional[float] = None
    orientation_label: str = ""
    message: str = ""


@dataclass(frozen=True)
class CharEditContext:
    job: str
    step: str
    layers: Tuple[LayerMeta, ...] = ()
    steps: Tuple[str, ...] = ()
    work_layer: str = ""
    selected_count: int = 0
    selection: Optional[CharSelectionInfo] = None


@dataclass(frozen=True)
class CharEditRequest:
    job: str
    step: str
    work_layer: str = ""
    height: float = 0.8
    dot_diameter: float = 0.12
    spacing: float = 0.1
    direction: str = "AUTO"
    selected_count: int = 0


@dataclass(frozen=True)
class CharEditResult:
    ok: bool
    work_layer: str = ""
    processed_chars: int = 0
    symbol: str = ""
    message: str = ""
    cleanup_notes: Tuple[str, ...] = ()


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
