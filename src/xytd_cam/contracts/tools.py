"""工作台、安装、录制与工具注册。"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import NamedTuple, Optional, Tuple

from xytd_cam.core.step_naming import PRESET_ORIG_EDIT

from .copper import COPPER_TOOLS, FENGBIAN_TITLES


APP_VERSION = "V3.70"
RECORDER_VERSION = "V1.10"
MODULE_VERSIONS = {
    "prepare_origin": "V1.1",
    "zero_point": "V1.1",
    "tidy_outline": "V1.1",
    "build_profile": "V1.1",
    "construct_pads": "V1.1",
    "select_pad": "V1.11",
    "analyze_width_spacing": "V1.7",
    "delete_plus_layers": "V1.21",
    "copy_edit": "V1.1",
    "makedwg": "V1.37",
    "makedwg_smt": "V1.63",
    "output_tgz": "V1.10",
    "output_dxf": "V1.18",
    "output_gerber": "V2.43",
    "output_drl": "V1.37",
    "fengbian_pnl": "V1.5",
    "fengbian_mesh_pnl": "V1.1",
    "fengbian_vent_pnl": "V1.1",
    "fengbian_complex": "V1.1",
    "fengbian_set": "V1.4",
    "align_frame": "V1.20",
    "add_mark_smt": "V1.13",
    "stretch_edge": "V1.8",
    "endhole": "V1.11",
    "gold_area": "V1.16",
    "slot_add_one": "V1.54",
    "delete_dup_hole": "V1.8",
    "drill_resize": "V1.6",
    "line_check": "V1.25",
    "linear_separate": "V1.11",
    "surface_separate": "V1.1",
    "copper_to_mesh": "V1.43",
    "mesh_to_copper": "V1.43",
    "fill_gap": "V1.1",
    "teardrop": "V1.1",
    "chamfer": "V1.1",
    "smooth_copper": "V1.1",
    "char_edit": "V1.22",
}


def module_version(tool_id: str) -> str:
    """返回指定业务模块的独立版本号，未登记时回退到套件总版本。"""
    return MODULE_VERSIONS.get(tool_id, APP_VERSION)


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
    step_naming_preset: str = PRESET_ORIG_EDIT


@dataclass(frozen=True)
class InstallRequest:
    install_dir: str
    genesis_dir: str
    hotkey: str = "F10"
    step_naming_preset: str = PRESET_ORIG_EDIT
    password: str = ""


@dataclass(frozen=True)
class InstallResult:
    ok: bool
    install_dir: str = ""
    genesis_dir: str = ""
    csh_path: str = ""
    bindings_path: str = ""
    backup_path: str = ""
    message: str = ""
    warning: str = ""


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
    **{name: ToolSpec("xytd_cam.modules.origin.geometry", "OriginGeometryService",
                      _ORIGIN_ACTIONS, {"action": name}) for name in GEOMETRY_TOOLS},
    **{name: ToolSpec("xytd_cam.modules.origin.operations", "OriginOperationsService",
                      _ORIGIN_ACTIONS, {"action": name}) for name in OPERATION_TOOLS},
    "analyze_width_spacing": ToolSpec("xytd_cam.modules.line_check.service", "LineCheckService",
                                     (*_RUN_ACTIONS, "locate", "close_results", "clear_ruler"), {"origin": True}),
    "makedwg": ToolSpec("xytd_cam.modules.makedwg.service", "MakeDwgService", (*_RUN_ACTIONS, "export_dwg", "preview_layout")),
    "makedwg_smt": ToolSpec("xytd_cam.modules.makedwg.service", "MakeDwgService",
                            (*_RUN_ACTIONS, "export_dwg", "preview_layout"), {"frame_variant": "smt"}),
    **{f"fengbian_{mode}": ToolSpec("xytd_cam.modules.fengbian", "FengbianService",
                                    (*_RUN_ACTIONS, "run_if_ready"), {"mode": mode})
       for mode in FENGBIAN_TITLES},
    "output_tgz": ToolSpec("xytd_cam.modules.output_tgz", "OutputTgzService", _RUN_ACTIONS),
    "output_dxf": ToolSpec("xytd_cam.modules.output_dxf", "OutputDxfService", _RUN_ACTIONS),
    "output_gerber": ToolSpec("xytd_cam.modules.output_gerber", "OutputGerberService", _RUN_ACTIONS),
    "output_drl": ToolSpec("xytd_cam.modules.drl.service", "OutputDrlService", (*_RUN_ACTIONS, "empty_drill_layers")),
    "endhole": ToolSpec("xytd_cam.modules.endhole", "EndholeService", _TOOL_ACTIONS),
    "align_frame": ToolSpec("xytd_cam.modules.align_frame", "AlignFrameService", _RUN_ACTIONS),
    "add_mark_smt": ToolSpec("xytd_cam.modules.add_mark_smt", "AddMarkSmtService", _RUN_ACTIONS),
    "stretch_edge": ToolSpec("xytd_cam.modules.stretch_edge", "StretchEdgeService", _RUN_ACTIONS),
    "char_edit": ToolSpec("xytd_cam.modules.char_edit", "CharEditService", _RUN_ACTIONS),
    "gold_area": ToolSpec("xytd_cam.modules.gold_area", "GoldAreaService", ("load_context", "compute")),
    "slot_add_one": ToolSpec("xytd_cam.modules.slot_add_one", "SlotAddOneService", _TOOL_ACTIONS),
    "delete_dup_hole": ToolSpec("xytd_cam.modules.delete_dup_hole", "DeleteDupHoleService", _RUN_ACTIONS),
    "drill_resize": ToolSpec("xytd_cam.modules.drill.resize", "DrillResizeService", (*_TOOL_ACTIONS, "locate", "clear_ruler")),
    "line_check": ToolSpec("xytd_cam.modules.line_check.service", "LineCheckService",
                           (*_RUN_ACTIONS, "locate", "close_results", "clear_ruler")),
    **{name: ToolSpec("xytd_cam.modules.copper.dfm", "CopperScriptService",
                      _RUN_ACTIONS, {"action": name}) for name in COPPER_TOOLS},
}
