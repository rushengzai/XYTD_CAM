"""以迁移前的工具清单独立核对 RPC 路由和代理。"""

import ast
import unittest
from pathlib import Path

from xytd_cam.contracts import RPC_TOOL_POLICIES, TOOL_SPECS, RpcToolPolicy, get_rpc_policy
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcServiceProxy, create_rpc_service
from xytd_cam.core.step_naming import ROLE_SET


_READONLY = set("""
    output_tgz output_dxf output_gerber output_drl
    prepare_origin zero_point tidy_outline build_profile construct_pads copy_edit
    endhole slot_add_one delete_dup_hole line_check analyze_width_spacing netlist_compare
    align_frame add_mark_smt gold_area fengbian_vent_pnl fengbian_complex
    fengbian_set fengbian_pnl fengbian_mesh_pnl
    linear_separate surface_separate copper_to_mesh mesh_to_copper
    fill_gap teardrop chamfer smooth_copper
""".split())
_ORIGIN_ACTIVE = {"select_pad", "delete_plus_layers"}
_ACTIVE = _ORIGIN_ACTIVE | {"impedance_adjust"}
_DRAWINGS = {"makedwg", "makedwg_smt"}
_TOOLS = _READONLY | _ACTIVE | _DRAWINGS | {"stretch_edge", "char_edit", "drill_resize"}
_AUTO_MATCH = set("""
    prepare_origin zero_point tidy_outline build_profile construct_pads copy_edit
    output_drl line_check analyze_width_spacing gold_area fengbian_set
""".split())
_PASS_STEP = set("""
    prepare_origin zero_point tidy_outline build_profile construct_pads copy_edit
    line_check analyze_width_spacing gold_area
""".split())
_CONTEXTS = {
    "select_pad": "OriginContext",
    "delete_plus_layers": "OriginContext",
    "impedance_adjust": "ImpedanceContext",
    "makedwg": "MakeDwgContext",
    "makedwg_smt": "MakeDwgContext",
    "add_mark_smt": "AddMarkSmtContext",
    "align_frame": "AlignFrameContext",
    "output_drl": "OutputDrlContext",
}


class RpcToolPolicyTests(unittest.TestCase):
    def test_all_policy_fields(self):
        self.assertEqual(len(_READONLY), 32)
        self.assertEqual(len(_TOOLS), 40)
        self.assertEqual(set(TOOL_SPECS), _TOOLS)
        self.assertEqual(set(RPC_TOOL_POLICIES), _TOOLS)
        for tool in sorted(_TOOLS):
            with self.subTest(tool=tool):
                proxy = ""
                if tool in _DRAWINGS:
                    proxy = "DrawingRpcProxy"
                elif tool in _ORIGIN_ACTIVE:
                    proxy = "OriginEditorRpcProxy"
                elif tool == "output_drl":
                    proxy = "OutputDrlRpcProxy"
                elif tool == "char_edit":
                    proxy = "CharEditRpcProxy"
                expected = RpcToolPolicy(
                    require_active_editor=tool in _ACTIVE,
                    readonly_load=tool in _READONLY,
                    role_step_auto_match=tool in _AUTO_MATCH,
                    local_step_switch=tool in {"output_drl", "output_dxf", "output_gerber", "endhole"},
                    locked_require_role=ROLE_SET if tool == "fengbian_set" else "",
                    locked_pass_step_on_load=tool in _PASS_STEP,
                    context_type_name=_CONTEXTS.get(tool, ""),
                    query_uses_action_timeout=tool == "drill_resize",
                    gateway_hint_profile="line_context" if tool in {"line_check", "analyze_width_spacing"} else "",
                    diagnostic_profile="drl" if tool == "output_drl" else "",
                    proxy_module="xytd_cam.modules.rpc_proxies" if proxy else "",
                    proxy_class_name=proxy,
                )
                self.assertEqual(RPC_TOOL_POLICIES[tool], expected)
                self.assertEqual(get_rpc_policy(tool), expected)

    def test_unknown_tool_defaults(self):
        self.assertEqual(get_rpc_policy("unknown"), RpcToolPolicy())
        self.assertIsNone(get_rpc_policy("unknown").resolve_proxy_class())
        with self.assertRaisesRegex(ValueError, "未知的 RPC 工具：unknown"):
            create_rpc_service("unknown", GenesisRpcBridge())

    def test_factory_and_actions(self):
        bridge = GenesisRpcBridge()
        services = {tool: create_rpc_service(tool, bridge, interactive=True) for tool in sorted(_TOOLS)}
        from xytd_cam.modules.rpc_proxies import CharEditRpcProxy, DrawingRpcProxy, OriginEditorRpcProxy, OutputDrlRpcProxy

        for tool, service in services.items():
            with self.subTest(tool=tool):
                expected = None
                if tool in _DRAWINGS:
                    expected = DrawingRpcProxy
                    self.assertFalse(service.drawing_step_locked)
                    self.assertTrue(callable(service._select_drawing_step))
                elif tool == "output_drl":
                    expected = OutputDrlRpcProxy
                    self.assertIsNone(service.drill_step_conflict)
                    self.assertTrue(callable(service.run_confirmed_drill))
                elif tool == "char_edit":
                    expected = CharEditRpcProxy
                    self.assertIsNone(service.selection_editor)
                elif tool in _ORIGIN_ACTIVE:
                    expected = OriginEditorRpcProxy
                    self.assertEqual(service._editor_token, "")
                self.assertIs(get_rpc_policy(tool).resolve_proxy_class(), expected)
                self.assertIs(type(service), expected or RpcServiceProxy)
                self.assertTrue(service._interactive)
                for action in TOOL_SPECS[tool].actions:
                    self.assertIn(action, dir(service))
                    self.assertTrue(callable(getattr(service, action)))

    def test_core_has_no_registered_tool_literals(self):
        core = Path(__file__).resolve().parents[1] / "src" / "xytd_cam" / "core"
        violations = []
        for path in sorted(core.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in TOOL_SPECS:
                    violations.append(f"{path.name}:{node.lineno} {node.value}")
        self.assertEqual(violations, [])
