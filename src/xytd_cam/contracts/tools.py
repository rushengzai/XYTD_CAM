"""工作台、安装、录制与工具注册。"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import NamedTuple, Optional, Tuple

from xytd_cam.core.step_naming import PRESET_ORIG_EDIT, ROLE_SET

from .copper import COPPER_TOOLS, FENGBIAN_TITLES


APP_VERSION = "V3.83"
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
    "makedwg": "V1.38",
    "makedwg_smt": "V1.65",
    "output_tgz": "V1.11",
    "output_dxf": "V1.18",
    "output_gerber": "V2.44",
    "output_drl": "V1.37",
    "fengbian_pnl": "V1.5",
    "fengbian_mesh_pnl": "V1.1",
    "fengbian_vent_pnl": "V1.1",
    "fengbian_complex": "V1.1",
    "fengbian_set": "V1.5",
    "align_frame": "V1.21",
    "add_mark_smt": "V1.14",
    "stretch_edge": "V1.8",
    "endhole": "V1.12",
    "gold_area": "V1.16",
    "slot_add_one": "V1.54",
    "delete_dup_hole": "V1.8",
    "drill_resize": "V1.6",
    "line_check": "V1.25",
    "impedance_adjust": "V1.0",
    "netlist_compare": "V1.1",
    "linear_separate": "V1.11",
    "surface_separate": "V1.1",
    "copper_to_mesh": "V1.43",
    "mesh_to_copper": "V1.43",
    "fill_gap": "V1.1",
    "teardrop": "V1.1",
    "chamfer": "V1.1",
    "smooth_copper": "V1.1",
    "char_edit": "V1.23",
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
    "char_edit": ToolSpec("xytd_cam.modules.char_edit", "CharEditService", (*_RUN_ACTIONS, "inspect_selection")),
    "gold_area": ToolSpec("xytd_cam.modules.gold_area", "GoldAreaService", ("load_context", "compute")),
    "slot_add_one": ToolSpec("xytd_cam.modules.slot_add_one", "SlotAddOneService", _TOOL_ACTIONS),
    "delete_dup_hole": ToolSpec("xytd_cam.modules.delete_dup_hole", "DeleteDupHoleService", _RUN_ACTIONS),
    "drill_resize": ToolSpec("xytd_cam.modules.drill.resize", "DrillResizeService", (*_TOOL_ACTIONS, "locate", "clear_ruler")),
    "line_check": ToolSpec("xytd_cam.modules.line_check.service", "LineCheckService",
                           (*_RUN_ACTIONS, "locate", "close_results", "clear_ruler")),
    "impedance_adjust": ToolSpec("xytd_cam.modules.impedance.service", "ImpedanceService", (*_RUN_ACTIONS, "locate")),
    "netlist_compare": ToolSpec("xytd_cam.modules.netlist_compare", "NetlistCompareService", _RUN_ACTIONS),
    **{name: ToolSpec("xytd_cam.modules.copper.dfm", "CopperScriptService",
                      _RUN_ACTIONS, {"action": name}) for name in COPPER_TOOLS},
}


@dataclass(frozen=True)
class RpcToolPolicy:
    """工作台与 Runner 共用的工具路由策略。"""

    require_active_editor: bool = False
    readonly_load: bool = False
    role_step_auto_match: bool = False
    local_step_switch: bool = False
    locked_require_role: str = ""
    locked_pass_step_on_load: bool = False
    context_type_name: str = ""
    query_uses_action_timeout: bool = False
    gateway_hint_profile: str = ""
    diagnostic_profile: str = ""
    proxy_module: str = ""
    proxy_class_name: str = ""

    def resolve_proxy_class(self):
        if not self.proxy_module or not self.proxy_class_name:
            return None
        return getattr(import_module(self.proxy_module), self.proxy_class_name)


_ORIGIN_EDITOR_TOOLS = {"select_pad", "delete_plus_layers"}
_ACTIVE_EDITOR_TOOLS = _ORIGIN_EDITOR_TOOLS | {"impedance_adjust"}
_READONLY_LOAD_TOOLS = {
    "output_tgz", "output_dxf", "output_gerber", "output_drl",
    "prepare_origin", "zero_point", "tidy_outline", "build_profile", "construct_pads", "copy_edit",
    "endhole", "slot_add_one", "delete_dup_hole",
    "line_check", "analyze_width_spacing", "netlist_compare",
    "align_frame", "add_mark_smt", "gold_area", "fengbian_vent_pnl", "fengbian_complex",
    "fengbian_set", "fengbian_pnl", "fengbian_mesh_pnl",
    "linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper",
    "fill_gap", "teardrop", "chamfer", "smooth_copper",
}
_ROLE_TOOLS = (set(GEOMETRY_TOOLS) | set(OPERATION_TOOLS) | {
    "output_drl", "line_check", "analyze_width_spacing", "gold_area", "fengbian_set",
}) - _ACTIVE_EDITOR_TOOLS
_DRAWING_TOOLS = {"makedwg", "makedwg_smt"}
_CONTEXT_TYPES = {
    **dict.fromkeys(_ORIGIN_EDITOR_TOOLS, "OriginContext"),
    "impedance_adjust": "ImpedanceContext",
    **dict.fromkeys(_DRAWING_TOOLS, "MakeDwgContext"),
    "add_mark_smt": "AddMarkSmtContext",
    "align_frame": "AlignFrameContext",
    "output_drl": "OutputDrlContext",
}
_PROXY_CLASSES = {
    "char_edit": "CharEditRpcProxy",
    **dict.fromkeys(_ORIGIN_EDITOR_TOOLS, "OriginEditorRpcProxy"),
    **dict.fromkeys(_DRAWING_TOOLS, "DrawingRpcProxy"),
    "output_drl": "OutputDrlRpcProxy",
}

RPC_TOOL_POLICIES: dict[str, RpcToolPolicy] = {
    tool: RpcToolPolicy(
        require_active_editor=tool in _ACTIVE_EDITOR_TOOLS,
        readonly_load=tool in _READONLY_LOAD_TOOLS,
        role_step_auto_match=tool in _ROLE_TOOLS,
        local_step_switch=tool in {"output_drl", "output_dxf", "output_gerber", "endhole"},
        locked_require_role=ROLE_SET if tool == "fengbian_set" else "",
        locked_pass_step_on_load=tool in _ROLE_TOOLS and tool not in {"output_drl", "fengbian_set"},
        context_type_name=_CONTEXT_TYPES.get(tool, ""),
        query_uses_action_timeout=tool == "drill_resize",
        gateway_hint_profile="line_context" if tool in {"line_check", "analyze_width_spacing"} else "",
        diagnostic_profile="drl" if tool == "output_drl" else "",
        proxy_module="xytd_cam.modules.rpc_proxies" if tool in _PROXY_CLASSES else "",
        proxy_class_name=_PROXY_CLASSES.get(tool, ""),
    )
    for tool in TOOL_SPECS
}
_DEFAULT_RPC_POLICY = RpcToolPolicy()


def get_rpc_policy(tool_id: str) -> RpcToolPolicy:
    return RPC_TOOL_POLICIES.get(tool_id, _DEFAULT_RPC_POLICY)
