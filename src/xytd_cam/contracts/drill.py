"""钻孔、槽孔与尾孔。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from .artwork import LayerMeta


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
    direction: str = "horizontal"


@dataclass(frozen=True)
class EndholeResult:
    ok: bool
    drill_layer: str = ""
    placements: Tuple[EndholePlacement, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class SlotLayerInfo:
    name: str
    tool_count: int = 0
    slot_count: int = 0


@dataclass(frozen=True)
class SlotTool:
    """单把刀的槽孔尾数改写预览（尺寸单位 µm）。"""

    number: int
    shape: str = "hole"
    finish_size_um: float = 0
    drill_size_um: float = 0
    new_drill_size_um: float = 0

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


@dataclass(frozen=True)
class DeleteDupHoleContext:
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


@dataclass(frozen=True)
class DrillResizeLayerInfo:
    name: str
    tool_count: int = 0
    drill_count: int = 0


@dataclass(frozen=True)
class DrillClearance:
    first: Tuple[str, int]
    second: Tuple[str, int]
    gap_um: float
    location: str


@dataclass(frozen=True)
class DrillGapPlace:
    layer: str = ""
    layer2: str = ""
    x1: str = ""
    y1: str = ""
    x2: str = ""
    y2: str = ""
    gap_um: float = 0.0

    @property
    def has_ruler(self) -> bool:
        return bool(self.layer and self.x1 and self.y1 and self.x2 and self.y2)


@dataclass(frozen=True)
class DrillResizeContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[DrillResizeLayerInfo, ...] = ()
    tools_by_layer: Tuple[Tuple[str, Tuple[SlotTool, ...]], ...] = ()
    error_message: str = ""
    unread_layers: Tuple[str, ...] = ()
    warning_message: str = ""
    analysis: Optional[DrillAnalysisResult] = None
    clearances: Tuple[DrillClearance, ...] = ()
    counts: Tuple[Tuple[str, int, int], ...] = ()
    snapshot: str = ""
    # 只读统计按矩阵层序保存实际在用的 (刀号, 刀径 µm)。None 表示读表失败，空元组表示空层。
    diameters: Tuple[Tuple[str, Optional[Tuple[Tuple[int, float], ...]]], ...] = ()
    min_gap_place: Optional[DrillGapPlace] = None
    clearance_margin_um: int = 1000

    @property
    def ready(self) -> bool:
        return bool(self.job and self.step and self.layers and not self.error_message
                    and self.snapshot and not self.unread_layers and self.analysis
                    and self.analysis.ok and not self.analysis.incomplete)


@dataclass(frozen=True)
class DrillResizePick:
    layer: str
    tool_number: int
    target_um: int = 0


@dataclass(frozen=True)
class DrillResizeRequest:
    job: str
    step: str
    picks: Tuple[DrillResizePick, ...] = ()
    snapshot: str = ""


@dataclass(frozen=True)
class DrillResizeResult:
    ok: bool
    step: str = ""
    layers: Tuple[str, ...] = ()
    changed: int = 0
    details: Tuple[str, ...] = ()
    skipped: Tuple[str, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class DrillSpacingFinding:
    category: str
    screen: str = ""
    layer: str = ""
    x: str = ""
    y: str = ""
    distance_um: int = 0
    index: int = 1


@dataclass(frozen=True)
class DrillAnalysisContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[str, ...] = ()
    error_message: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.job and self.step and self.layers and not self.error_message)


@dataclass(frozen=True)
class DrillAnalysisRequest:
    job: str
    step: str
    layer: str = ""
    layer2: str = ""
    x: str = ""
    y: str = ""
    x1: str = ""
    y1: str = ""
    x2: str = ""
    y2: str = ""
    size_mm: str = ""
    ruler_layer: str = ""


@dataclass(frozen=True)
class DrillAnalysisResult:
    ok: bool
    step: str = ""
    min_distance_um: int = 0
    category: str = ""
    screen: str = ""
    layer: str = ""
    x: str = ""
    y: str = ""
    finding_count: int = 0
    findings: Tuple[DrillSpacingFinding, ...] = ()
    raw_text: str = ""
    notes: Tuple[str, ...] = ()
    incomplete: bool = False
    message: str = ""
    ruler_layer: str = ""
