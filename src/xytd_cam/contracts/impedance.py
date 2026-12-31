"""单片阻抗线工具的预选、调整与定位契约。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ImpedanceContext:
    job: str
    step: str
    work_layer: str = ""
    selection: str = ""
    selected_count: int = 0
    pair_count: int = 0
    error_message: str = ""


@dataclass(frozen=True)
class ImpedanceRequest:
    job: str
    step: str
    work_layer: str
    selection: str
    width_um: int
    gap_um: int


@dataclass(frozen=True)
class ImpedancePlace:
    job: str
    step: str
    work_layer: str
    x: float
    y: float
    reason: str


@dataclass(frozen=True)
class ImpedanceResult:
    ok: bool
    message: str
    places: tuple[ImpedancePlace, ...] = ()
