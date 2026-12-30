"""铜皮、封边与金面积。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Tuple

from .artwork import LayerMeta


DEFAULT_SUFFIX = "_cu"
DEFAULT_GRID_WIDTH = "200"
DEFAULT_GRID_SPACING = "400"
DEFAULT_HOLE_THRESHOLD = "500"
DEFAULT_TEARDROP_COPPER = "100"
DEFAULT_TEARDROP_HOLE = "100"
DEFAULT_GAP_SIZE = "100"
DEFAULT_CHAMFER_RADIUS = "300"
DEFAULT_SMOOTH_MODE = "small"


@dataclass(frozen=True)
class CopperContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    work_layer: str = ""
    copper_layers: Tuple[str, ...] = ()
    error_message: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.job and self.step and self.copper_layers and not self.error_message)


@dataclass(frozen=True)
class CopperRequest:
    job: str
    step: str
    action: str
    mode: str = "whole"
    work_layer: str = ""
    layers: Tuple[str, ...] = ()
    suffix: str = DEFAULT_SUFFIX
    outline: bool = False
    grid_width: str = DEFAULT_GRID_WIDTH
    grid_spacing: str = DEFAULT_GRID_SPACING
    hole_threshold: str = DEFAULT_HOLE_THRESHOLD
    teardrop_copper: str = DEFAULT_TEARDROP_COPPER
    teardrop_hole: str = DEFAULT_TEARDROP_HOLE
    gap_size: str = DEFAULT_GAP_SIZE
    chamfer_radius: str = DEFAULT_CHAMFER_RADIUS
    smooth_mode: str = DEFAULT_SMOOTH_MODE


@dataclass(frozen=True)
class CopperResult:
    ok: bool
    message: str = ""
    action: str = ""
    mode: str = ""
    work_layer: str = ""
    selected_count: int = 0
    cleanup_notes: Tuple[str, ...] = ()

COPPER_TOOLS = (
    "linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper",
    "fill_gap", "teardrop", "chamfer", "smooth_copper",
)

FENGBIAN_TITLES = {
    "pnl": "PNL封边", "mesh_pnl": "网格PNL封边", "vent_pnl": "排气槽PNL封边",
    "complex": "复杂产品封边", "set": "SET封边",
}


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
        names: Iterable[str]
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


@dataclass(frozen=True)
class FengbianRequest:
    job: str
    step: str
    mode: str
    fill_angles: Tuple[Tuple[str, str], ...] = ()
    only_selected: bool = False
    layer_styles: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class FengbianResult:
    ok: bool
    mode: str
    processed_targets: Tuple[str, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class GoldAreaContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()
    layers: Tuple[LayerMeta, ...] = ()
    pnl_available: bool = False
    missing_layers: Tuple[str, ...] = ()
    error_message: str = ""
    active_sides: Tuple[Tuple[str, str], ...] = ()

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
