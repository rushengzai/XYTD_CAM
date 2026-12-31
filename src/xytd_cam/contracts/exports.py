"""TGZ、DXF、Gerber 和钻带输出。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from .artwork import LayerMeta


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
    save_before_export: bool = True
    auto_sort: bool = False


@dataclass(frozen=True)
class OutputTgzResult:
    ok: bool
    output_dir: str = ""
    output_file: str = ""
    file_size_bytes: int = 0
    message: str = ""
    sorted_paths: Tuple[str, ...] = ()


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
    output_files: str = "multiple"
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


@dataclass(frozen=True)
class GerberLayerOption:
    name: str
    mirror: bool = False
    polarity: str = "positive"
    x_scale: float = 1.0
    y_scale: float = 1.0
    angle: int = 0


@dataclass(frozen=True)
class NetlistMismatchGroup:
    kind: str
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


@dataclass(frozen=True)
class NetlistCompareContext:
    job: str
    step: str
    steps: Tuple[str, ...] = ()


@dataclass(frozen=True)
class NetlistCompareRequest:
    job: str
    ref_step: str = "orig"
    target_step: str = "edit"


@dataclass(frozen=True)
class NetlistCompareResult:
    ok: bool
    ref_step: str = ""
    target_step: str = ""
    message: str = ""
    report: Optional[NetlistCompareReport] = None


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
    # 快捷选择保存完整板钻层清单。明确只选主钻、手动取消的层不作为自动排除的空层。
    board_layers: Tuple[str, ...] = ()
    manual_omissions: Tuple[str, ...] = ()


@dataclass(frozen=True)
class OutputDrlResult:
    ok: bool
    output_dir: str = ""
    exported_files: Tuple[str, ...] = ()
    message: str = ""
    sorted_paths: Tuple[str, ...] = ()

    @property
    def requires_refresh(self) -> bool:
        # 沿用既有回执字段。「未执行删除重孔」允许改参数重试，清孔已开始或结果不明须先刷新。
        return not self.ok and (bool(self.exported_files) or any(
            flag in self.message for flag in ("删除重孔可能已修改工单", "已执行删除重孔", "已删除重孔", "结果未知",
                                             "未回滚", "收尾失败", "已交付", "未确认当前编辑页", "切页未确认", "已尝试清孔")
        ))
