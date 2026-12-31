"""同一内存 E105 会话连跑五阶段。真实工具加载与路由，模拟写入及导出，不连接现场。"""

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from threading import RLock
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.genesis_session import EditorGroup, ResolvedContext
from xytd_cam.core.genesis_session import GenesisInstance
from xytd_cam.core.rpc_bridge import create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_request
from xytd_cam.core.job_scope import bind_runner_job
from xytd_cam.contracts import (
    TOOL_SPECS, get_rpc_policy, DxfLayerOption, GerberLayerOption, LayerMeta, OriginRequest,
    OutputDxfRequest, OutputGerberRequest,
)

JOB = "demo_board"
INSTANCE = GenesisInstance("1@LOCAL", 1, "get.exe", 42, 1)
PHASES = (
    ("origin", "orig", ("zero_point", "build_profile", "copy_edit")),
    ("single", "edit", ("line_check", "copper_to_mesh", "char_edit")),
    ("set", "set", ("add_mark_smt", "fengbian_set")),
    ("panel", "pnl", ("align_frame", "fengbian_pnl", "gold_area")),
    ("export", "pnl", ("output_dxf", "output_gerber", "output_drl", "output_tgz")),
)
LOCK_TOOLS = ("output_dxf", "output_gerber", "output_drl", "output_tgz")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def matrix():
    rows = [LayerMeta("mk")]
    for kind, names in (
        ("signal", "gtl l2 l3 gbl"), ("solder_mask", "gts gbs"), ("silk_screen", "gto gbo"),
        ("drill", "f01 drl"), ("document", "t 2 3 b ct cb gko"),
    ):
        for name in names.split():
            side = {"gtl": "top", "gbl": "bottom", "l2": "inner", "l3": "inner"}.get(name, "none")
            rows.append(LayerMeta(name, "board", kind, side))
    return {row.name: row for row in rows}


class Board:
    def __init__(self):
        self.layers = matrix()
        self.profiles = {"orig": (50, 70), "set": (100, 140), "pnl": (250, 350)}
        self.groups = {"0": (JOB, "orig"), "2": (JOB, "set"), "1": (JOB, "pnl")}
        self.focus = self.group = "0"
        self.units = "inch"
        self.commands = []
        self.exports = []
        self.selected = []
        self.recovery = []
        self.routes = []
        self.expected = "orig"

    def context(self, *args, **kwargs):
        pages = tuple(EditorGroup(*page, gid) for gid, page in self.groups.items())
        choices = ((JOB, tuple(self.profiles)),)
        if "4" in self.groups:
            choices += (("other", ("orig", "pnl")),)
        return ResolvedContext(INSTANCE, tuple(dict(choices)), choices, *self.groups[self.focus],
                               self.focus, "log_group", pages)

    def send_line(self, line):
        kind, payload = line.split(" ", 1)
        if kind.endswith(("VOF", "VON")):
            return
        name, *fields = payload.split(",")
        params = dict(field.split("=", 1) for field in fields)
        self.commands.append(name)
        self.reply = iter(("0", self.execute(name, params) or ""))

    def recv_line(self):
        return next(self.reply)

    def execute(self, name, p):
        if name == "set_group":
            self.group = p["group"]
            require(self.groups[self.group] == (JOB, self.expected), f"错误切组 {self.group}")
        elif name == "open_entity":
            require((p["job"], p["name"]) == (JOB, "edit") and self.expected == "orig", "意外开页")
            self.expected = "edit"
            self.focus = next(g for g, page in self.groups.items() if page == (p["job"], p["name"]))
            return self.focus
        elif name == "get_units":
            return self.units
        elif name == "units":
            self.units = p["type"]
        elif name == "get_work_layer":
            return "gto"
        elif name == "get_select_count":
            return "0"
        elif name == "copy_entity":
            require(p["dest_name"] not in self.profiles, "禁止覆盖已有 Step")
            self.profiles = {"orig": self.profiles["orig"], p["dest_name"]: self.profiles[p["source_name"]],
                             **self.profiles}
            self.groups["3"] = (JOB, p["dest_name"])
        elif name == "profile_to_rout":
            self.layers[p["layer"]] = LayerMeta(p["layer"], "board", "rout")
        elif name == "netlist_recalc":
            if not self.recovery:
                self.recovery = [self.group, "718001"]
            self.group = "718001"
        elif name == "netlist_ref_update":
            require(p["job"] == JOB and p["source"] == "cur" and p["step"] in ("orig", "edit")
                    and p["radius"] == "0" and p["reduce"] == "yes", "参考网络更新参数异常")
        elif name == "netlist_compare":
            require(self.group == "718001" and (p["step1"], p["step2"]) == ("orig", "edit"), "网表目标异常")
            require((p["type1"], p["type2"]) == ("ref", "ref"), "网表比对类型异常")
        elif name == "create_layer":
            self.layers[p["layer"]] = LayerMeta(p["layer"])
        elif name == "delete_layer":
            del self.layers[p["layer"]]
        elif name == "filter_reset":
            require(p["filter_name"] == "popup", "过滤器异常")
        elif name == "output_layer_reset":
            self.selected.clear()
        elif name == "output_layer_set":
            require(p["layer"] in self.layers, "导出层不存在")
            self.selected.append(p["layer"])
        elif name == "output":
            require(self.group == "1" and p["step"] == "pnl" and self.units == "mm", "导出状态异常")
            require(self.selected == {"DXF": ["gko"], "Gerber274x": ["gtl"]}[p["format"]], "导出层异常")
            self.exports.append(p["format"])
        else:
            raise ValueError(f"未模拟的 E105 命令 {name}")


class OfflineClient(GenesisClient):
    def __init__(self, board):
        super().__init__(board)
        self.board = board

    def get_active_context(self, *, live=False):
        if not self._runner_job.grouped:
            return self._runner_job.context()
        job, step = self.board.groups.get(self.board.group, (JOB, "orig"))
        return self._runner_job.read_page(
            f"job={job}\nstep={step}\nlayers=gtl;\nx1=0\ny1=0\nx2=250\ny2=350\n"
            "width=on\nsr=no\nprofile=yes\nnegative=no\n")

    def list_steps(self, job, **kwargs):
        require(job == JOB, "Step 查询偏离工单")
        return tuple(self.board.profiles)

    def list_layers(self, job, **kwargs):
        require(job == JOB, "矩阵查询偏离工单")
        return tuple(self.board.layers.values())

    def do_info(self, args, units="mm"):
        entity = args.split("-e ")[1].split()[0].split("/")
        step = entity[1]
        key = args.split("-d ")[1].split()[0]
        if key == "COL":
            return {"gCOLstep_name": list(self.board.profiles)}
        if key == "ROW":
            return {"gROWname": list(self.board.layers), "gROWpolarity": ["positive"] * len(self.board.layers)}
        if key == "EXISTS":
            items = self.board.layers if len(entity) == 3 else self.board.profiles
            return {"gEXISTS": "yes" if entity[-1] in items else "no"}
        if key in ("PROF_LIMITS", "LIMITS"):
            return {"g" + key + k: str(v) for k, v in
                    zip(("xmin", "ymin", "xmax", "ymax"), (0, 0, *self.board.profiles[step]))}
        if key == "SR":
            child = {"pnl": "set", "set": "edit"}.get(step)
            return {"gSRstep": [child], "gSRnx": ["2"], "gSRny": ["2"]} if child else {}
        if key == "FEAT_HIST":
            if self.board.layers[entity[-1]].layer_type == "rout":
                return {"gFEAT_HISTtotal": "4" if step == self.board.expected else "0"}
            return {"gFEAT_HISTtotal": "1", "gFEAT_HISTline": "1", "gFEAT_HISTarc": "0"}
        if key == "PROF_LENGTH":
            return {"gPROF_LENGTH": str(2 * sum(self.board.profiles[step]))}
        raise ValueError(args)

    def do_info_text(self, args, units="mm"):
        require("FEATURES" in args, args)
        _, step, layer = args.split("-e ")[1].split()[0].split("/")
        header = f"### Layer - {layer} features data ###\n"
        if self.board.layers[layer].layer_type == "rout":
            if step != self.board.expected:
                return header
            x, y = self.board.profiles[step]
            points = [(0, 0), (x, 0), (x, y), (0, y), (0, 0)]
            return header + "".join(f"#L {a} {b} {c} {d} r1 P 0\n"
                                    for (a, b), (c, d) in zip(points, points[1:]))
        if "/mk " in args:
            return "#1 #L 0 0 0 350 r100 P 0\n#2 #L 250 350 250 0 r100 P 0\n"
        return header + "#L 1 1 10 1 r100 P 0\n"


class OfflineBridge:
    def __init__(self, board):
        self.board = board
        self._lock = RLock()
        self._gateway = self

    def _directory(self):
        return ROOT

    def bind_job_instance(self, instance, *, fresh):
        require(fresh and instance == INSTANCE, "会话变化")

    def _call(self, tool, action, args, kwargs, *, owner):
        board = self.board
        candidate, _, live = owner._prepare_target(action, args, kwargs, ROOT, None)
        tool, action, args, kwargs = decode_request(encode_request(tool, action, args, kwargs))
        route = kwargs.pop("_job_scope")
        target = (JOB, board.expected)
        require(route[:3] == (INSTANCE.session, *target), f"{tool} 路由漂移 {route}")
        readonly = action == "load_context" and get_rpc_policy(tool).readonly_load
        require(route[4] == ("readonly_entity" if readonly else "editor"), f"{tool} 路由模式异常")
        start, focus = len(board.commands), board.focus
        client = OfflineClient(board)
        bind_runner_job(client, route, action, args, kwargs, tool_id=tool)
        require(client._runner_job.context() == target, "Runner 目标漂移")
        if action == "load_context":
            spec = TOOL_SPECS[tool]
            result = spec.service(client, **(spec.options or {})).load_context(**kwargs)
            require((result.job, result.step) == target, f"{tool} 返回目标异常 {result}")
            require(not getattr(result, "error_message", ""), f"{tool} 加载失败 {result}")
        elif tool == "copy_edit":
            service = TOOL_SPECS[tool].service(client, action=tool)
            with client.metric_units():
                result = getattr(service, action)(*args)
            require(result.ok, result.message)
            if action == "run":
                target = (JOB, "edit")
                focus = "3"
        else:
            result = self.export(client, tool, args[0])
        owner._accept_target(candidate, action, result, False, live, None, ROOT)
        opens = board.commands[start:].count("open_entity")
        board.routes.append(dict(tool=tool, action=action, job=route[1], step=route[2],
                                 mode=route[4], open_entity=opens, locked=candidate.locked))
        require(board.focus == focus and board.groups[board.group] == target, f"{tool} 编辑页漂移")
        require(not readonly or opens == 0, f"{tool} 只读加载打开编辑页")
        return result

    def export(self, client, tool, request):
        board = self.board
        service = TOOL_SPECS[tool].service(client)
        job, step = request.job, request.step
        with client.metric_units(), client.cleanup_new_layers_scope(job):
            client.checked_com("create_layer", layer="xytd_export")
            if tool == "output_dxf":
                service._export(job, step, request.output_dir, request, needs_scale=False)
            else:
                service._compare_netlists(job, request.netlist_ref_step, request.netlist_cur_step, show_page=False)
                client.open_step(job, step)
                board.recovery.append(board.group)
                service._export(job, step, request.output_dir, request.suffix, request)


def exercise(bridge, tool, locked=False):
    service = create_rpc_service(tool, bridge)
    if locked:
        service._lock_target(JOB, "pnl")
    else:
        require(not service._job_options(), "单工单未确认")
    context = service.load_context()
    if locked:
        return
    if tool == "copy_edit":
        request = OriginRequest(JOB, context.step, tool, target=context.target)
        preview = service.preview(request)
        service.run(replace(request, token=preview.token, confirmed=True))
        require(bridge.board.profiles["edit"] == bridge.board.profiles["orig"], "单片 Profile 不符")
    elif tool == "output_dxf":
        service.run(OutputDxfRequest(JOB, context.step, "offline", (DxfLayerOption("gko"),),
                                     outline_preprocess=False))
    elif tool == "output_gerber":
        service.run(OutputGerberRequest(JOB, context.step, "offline", (GerberLayerOption("gtl"),),
                                        netlist_check=True))


def run_offline_smoke():
    board = Board()
    bridge = OfflineBridge(board)
    phases = []
    with (
        patch("xytd_cam.core.job_scope.resolve_context", board.context),
        patch("xytd_cam.core.job_scope.runner_jobs", lambda client, session: board.context().jobs),
        patch("xytd_cam.core.step_naming.dock_prefs_path", side_effect=FileNotFoundError),
        patch("xytd_cam.core.step_naming.read_install_config", return_value={}),
    ):
        for name, step, tools in PHASES:
            board.expected = step
            if board.groups[board.focus] != (JOB, step):
                board.focus = board.group = next(g for g, page in board.groups.items() if page == (JOB, step))
            for tool in tools:
                exercise(bridge, tool)
            phases.append(dict(name=name, step=step, tools=list(tools), status="PASS"))
        board.groups["4"] = ("other", "orig")
        board.focus = board.group = "4"
        for tool in LOCK_TOOLS:
            exercise(bridge, tool, locked=True)
    locked = [r for r in board.routes if r["locked"]]
    readonly = [r for r in board.routes if r["mode"] == "readonly_entity"]
    remaining = [name for name in board.layers if name.startswith("xytd_")]
    opens = sum(r["open_entity"] for r in readonly)
    invariants = {
        "step_stable": len(locked) == len(LOCK_TOOLS) and board.focus == "4",
        "group_restored": board.recovery == ["1", "718001", "1"],
        "state_clean": board.units == "inch" and not remaining and board.layers == matrix(),
        "readonly_no_open": bool(readonly) and opens == 0,
    }
    passed = all(invariants.values()) and board.exports == ["DXF", "Gerber274x"]
    return dict(mode="offline", ok=passed, phases=phases, invariants=invariants, routes=board.routes,
                locked_tools=[r["tool"] for r in locked], group_history=board.recovery, exports=board.exports,
                units=board.units, temporary_layers=remaining, readonly_open_entity=opens)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["offline"], default="offline")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = run_offline_smoke()
    except Exception as exc:
        report = dict(mode=args.mode, ok=False, error=f"{type(exc).__name__}: {exc}")
    if args.json:
        print(json.dumps(report))
    else:
        for phase in report.get("phases", ()):
            print(phase["name"], phase["status"])
        print("PASS" if report["ok"] else "FAIL", report.get("error", report.get("invariants")))
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
