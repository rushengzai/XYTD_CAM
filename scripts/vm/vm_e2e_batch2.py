"""断网 VM Batch 2，冻结 Runner 写入验收。"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import os
from pathlib import Path
import re
import shutil
import sys
import tarfile

HERE = Path(__file__).resolve().parent
PAYLOAD = Path("C:/xytd_run/current/payload")
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PAYLOAD / "src"))

import vm_e2e_harness as h
import vm_e2e_batch2_fixture as fx

require = h.require

GERBER_LAYERS = ("gtl", "gbl", "ct", "cb")
MESH_ACTIONS = (("copper_to_mesh", "02_cu_after_mesh.png"), ("mesh_to_copper", "03_cu_back_to_copper.png"))
DFM_ACTIONS = ("surface_separate", "smooth_copper", "fill_gap", "teardrop", "chamfer")
GENESIS_ROOT = Path("C:/genesis")
MACHINES = Path("sys/hooks/ncd/config/machines")
NATIVE_MACHINES = ("default_excellon", "excellon2", "excellon", "basic_excellon")
DRL_ENV_LIMIT = ("洁净母盘原装 out_file Hook 报错 10004，已实证清重孔/钻字转换/注册/阻断交付与临时层清理，"
                 "真实出带由独立机台专项流程验证")


def cleanup_ok(result):
    failures = ("失败", "异常", "残留", "未清理", "未确认", "保留")
    return result.ok is True and not any(
        word in note for note in getattr(result, "cleanup_notes", ()) for word in failures
    )


def check_netlist(result, blocked):
    report = result.netlist_report
    require(report is not None and (report.ref_step, report.target_step) == ("orig_ref", "edit"),
            f"网络报告缺失或目标不符 {result.message}")
    if blocked:
        require(result.ok is False and report.short_count > 0 and result.exported_files == (),
                f"短路未阻断导出 {result}")
    else:
        require(result.ok is True and report.has_defects is False, f"正常网络未放行 {result}")


def _check_gerber(root, paths):
    production = root / "飞针资料" / "生产稿"
    originals = {p.stem.lower().split("-")[-1]: p for p in paths if p.parent == production}
    require(set(originals) == set(GERBER_LAYERS), f"生产稿图层不全 {paths}")
    duplicates = {root / "GERBER" / originals[layer].name for layer in ("gtl", "gbl")}
    require(len(paths) == 6 and set(paths) == set(originals.values()) | duplicates, f"Gerber 分拣异常 {paths}")
    for path in paths:
        content = path.read_bytes()
        require(path.suffix.lower() == ".gbr" and b"%" in content and b"M02*" in content,
                f"Gerber 274X 文件无效 {path}")
        if path in duplicates:
            require(content == (production / path.name).read_bytes(), f"Gerber 副本内容不一致 {path}")


def check_exports(root, kind, result):
    paths = [Path(p).resolve() for p in result.sorted_paths]
    require(len(paths) == len(set(paths)) == {"CAM": 1, "JG": 2, "GBR": 6, "DRL": 1}[kind],
            f"{kind} 分拣回执数量异常 {paths}")
    root = root.resolve()
    for path in paths:
        require(path.is_relative_to(root) and path.is_file() and path.stat().st_size > 0,
                f"导出件缺失、为空或越界 {path}")
    if kind == "GBR":
        _check_gerber(root, paths)
        return
    folder = root / kind / "一比一" if kind == "DRL" else root / kind
    for path in paths:
        require(path.parent == folder, f"分拣路径异常 {path}")
        if kind == "CAM":
            require(path.suffix.lower() == ".tgz", f"归档名称异常 {path}")
            with tarfile.open(path, "r:gz") as archive:
                require(any(m.isfile() and m.size for m in archive.getmembers()), f"空归档 {path}")
        elif kind == "JG":
            require(path.suffix.lower() == ".dxf", f"DXF 名称异常 {path}")
            h.validate_dxf(path)
        else:
            data = path.read_bytes().upper()
            require(path.suffix.lower() == ".drl" and (b"M48" in data or b"T01" in data) and b"M30" in data,
                    f"一比一钻带无效 {path}")


def _gerber_request(job, dest):
    from xytd_cam.contracts import GerberLayerOption, OutputGerberRequest

    return OutputGerberRequest(job, "pnl", dest.as_posix(), tuple(GerberLayerOption(n) for n in GERBER_LAYERS),
                               prefix=job.upper() + "-", auto_sort=True, netlist_check=True,
                               netlist_ref_step="orig_ref", netlist_cur_step="edit")


def _export(vm, job, tool, request):
    service = vm.service(tool, job, "pnl")
    service.load_context()
    return service.run(request)


def installed(relative):
    path = GENESIS_ROOT / relative
    return path.is_file() and path.stat().st_size > 0


def lt_ready():
    from xytd_cam.modules.drl.selection import _LT_DEPENDENCIES

    return all(installed(path) for path in (MACHINES / "lt_excellon", *_LT_DEPENDENCIES))


def export_snapshot(dest):
    require(dest.is_dir(), f"缺少导出目录 {dest}")
    snapshot = {}
    for path in dest.rglob("*"):
        key = path.relative_to(dest).as_posix()
        if path.is_dir():
            snapshot[key] = None
        else:
            with path.open("rb") as stream:
                snapshot[key] = (path.stat().st_mtime_ns, hashlib.file_digest(stream, "sha256").hexdigest())
    return snapshot


def check_native_block(vm, machine, dest, result):
    message = result.message
    vm.check(machine in NATIVE_MACHINES and result.ok is False
             and re.search(r"(?<![a-zA-Z0-9_])ncd_cre_drill 失败，状态码 10004(?![0-9])", message) is not None
             and all(re.search(rf"(?<![a-zA-Z0-9_]){step}：f01 已执行删除重孔", message) for step in ("edit", "pnl"))
             and "收尾失败" not in message, f"{machine} 两级清孔后原装 Hook 阻断", message)
    vm.check(result.exported_files == () and result.sorted_paths == (), "Hook 阻断后无交付回执", result)
    folder = dest / "B2" / "DRL"
    files = [str(p) for p in folder.rglob("*") if p.is_file()]
    vm.check((not folder.exists() or folder.is_dir()) and not files, "Hook 阻断后 DRL 目录无文件", files)


def export_drl(vm, job, dest):
    from xytd_cam.contracts import OutputDrlRequest

    def run(machine):
        request = OutputDrlRequest(job, "pnl", dest.as_posix(), ("f01",), machine=machine, auto_sort=True)
        return _export(vm, job, "output_drl", request)

    machine = "lt_excellon"
    if not lt_ready():
        layers = vm.fixture("matrix", job, "pnl", detailed=True)
        before = export_snapshot(dest)
        blocked = run(machine)
        vm.check(blocked.ok is False and "依赖预检失败" in blocked.message
                 and blocked.exported_files == () and blocked.sorted_paths == (),
                 "LT 缺件时依赖预检拦截且无交付", blocked.message)
        vm.check(layers and layers == vm.fixture("matrix", job, "pnl", detailed=True), "LT 预检前后矩阵一致")
        vm.check(before == export_snapshot(dest), "LT 预检前后导出目录及文件内容一致")
        machine = next((name for name in NATIVE_MACHINES if installed(MACHINES / name)), None)
        require(machine, f"未找到非空的原生 Excellon 机台文件 {GENESIS_ROOT / MACHINES}")
    try:
        result = run(machine)
        if result.ok is True:
            vm.check(True, f"output_drl {machine} 导出", result.message)
            check_exports(dest / "B2", "DRL", result)
            vm.check(True, f"{machine} 一比一钻带分拣与文件内容", result.sorted_paths)
            return
        check_native_block(vm, machine, dest, result)
    finally:
        vm.clean(job, "pnl")
    # 仅在阻断证据、交付目录和矩阵回读全部通过后记录环境限制。
    vm.golden["drl_env_limit"] = DRL_ENV_LIMIT
    vm.check(True, "原生机台环境限制，未交付钻带", DRL_ENV_LIMIT)


def normal(vm, job):
    try:
        normal_exports(vm, job)
    finally:
        vm.attempt("2.4 金面积", gold_area, vm, job)


def normal_exports(vm, job):
    from xytd_cam.contracts import DxfLayerOption, OutputDxfRequest, OutputTgzRequest

    dest = vm.out / "exports" / "b2_normal"
    dest.mkdir(parents=True)
    directory = dest.as_posix()
    vm.shot("10_export_pnl.png", job, "pnl", ["gtl", "gko", "f01"])
    requests = (
        ("CAM", "output_tgz", OutputTgzRequest(job, directory, auto_sort=True)),
        ("JG", "output_dxf", OutputDxfRequest(job, "pnl", directory, (DxfLayerOption("gko"), DxfLayerOption("gtl")),
                                            prefix=job.upper() + "-", auto_sort=True)),
        ("GBR", "output_gerber", _gerber_request(job, dest)),
    )
    for kind, tool, request in requests:
        if kind == "GBR":
            vm.fixture("copy_step", job, "orig_ref")
        result = _export(vm, job, tool, request)
        vm.check(result.ok is True, f"{tool} 导出", result.message)
        if kind == "GBR":
            check_netlist(result, False)
        check_exports(dest / "B2", kind, result)
        vm.check(True, f"{kind} 分拣与文件内容", result.sorted_paths)
        vm.clean(job, "pnl")
    export_drl(vm, job, dest)


def gold_area(vm, job):
    from xytd_cam.contracts import GoldAreaRequest

    try:
        gold = vm.service("gold_area", job, "pnl")
        gold.load_context()
        area = gold.compute(GoldAreaRequest(job, "pnl"))
        vm.check(area.ok is True and area.area_mm2 > 0 and area.area_dm2 > 0, "金面积",
                 [area.area_mm2, area.area_dm2, area.message])
    finally:
        vm.clean(job, "pnl")


def negative(vm, job):
    dest = vm.out / "exports" / "b2_neg"
    dest.mkdir(parents=True)
    vm.fixture("copy_step", job, "orig_ref")
    vm.golden["short"] = vm.fixture("short", job, "edit")
    vm.shot("11_gerber_short_seed.png", job, "edit", ["gtl"])
    result = _export(vm, job, "output_gerber", _gerber_request(job, dest))
    # 直接保留网络比对现场，重新 display 会遮住 Genesis 高亮。
    h.capture_screen(vm.out / "12_gerber_short_blocked.png")
    check_netlist(result, True)
    vm.check(True, "异网短路拦截", result.netlist_report.short_count)
    files = [str(p) for p in dest.rglob("*") if p.is_file()]
    vm.check(dest.is_dir() and not files, "短路阻断后零文件", files)
    vm.clean(job, "pnl")


JOB, EXP, NEG, SAMPLE = fx.JOB, fx.EXP, fx.NEG, fx.SAMPLE
PHASES = ("2.1", "2.2", "2.3", "2.4")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="V3.71 断网 VM Batch 2 写入验收")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stage-payload", action="store_true")
    mode.add_argument("--run-guest", action="store_true")
    parser.add_argument("--payload-dir", type=Path)
    parser.add_argument("--phases")
    args = parser.parse_args(argv)
    if args.stage_payload != bool(args.payload_dir) or (args.stage_payload and args.phases is not None):
        parser.error("宿主打包须指定 --payload-dir，--phases 仅用于来宾")
    phases = [p.strip() for p in args.phases.split(",")] if args.phases is not None else PHASES
    if len(set(phases)) != len(phases) or set(phases) - set(PHASES):
        parser.error("阶段只能为不重复的 2.1,2.2,2.3,2.4")
    args.phases = ",".join(phases)
    return args


def stage_payload(root, dest):
    root, dest = root.resolve(), dest.resolve()
    require(not dest.is_relative_to(root) and not root.is_relative_to(dest), "请使用仓库外的独立目录")
    require(not dest.exists() or not any(dest.iterdir()), "载荷目录须为空")
    suite = root / "dist/XYTD_CAM_Suite"
    package = root / "src/xytd_cam"
    scripts = [root / "scripts/vm" / name for name in
               ("vm_e2e_harness.py", "vm_e2e_batch2.py", "vm_e2e_batch2_fixture.py")]
    for source in [suite / "XYTD_Runner.exe", *scripts]:
        require(source.is_file() and source.stat().st_size, f"缺少载荷文件 {source}")
    require(package.is_dir() and any(package.iterdir()), "缺少源码包")
    shutil.copytree(suite, dest / suite.name)
    shutil.copytree(package, dest / "src/xytd_cam", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for script in scripts:
        shutil.copy2(script, dest / script.name)
    for name, command in {
        "runner": f"{PAYLOAD.as_posix()}/XYTD_CAM_Suite/XYTD_Runner.exe",
        "fixture_b2": f"C:/xytd_py312/python.exe {PAYLOAD.as_posix()}/vm_e2e_batch2_fixture.py --guest-fixture",
    }.items():
        (dest / f"{name}_entry.csh").write_bytes(f"#!/bin/csh -f\n{command} $argv\n".encode("ascii"))


class VM(h.VM):
    def fixture(self, op, job="", step="", **options):
        from uuid import uuid4
        import json

        self.gateway.bind_job_instance(self.instance, fresh=False)
        stamp = uuid4().hex
        req, res = (self.scratch / f"{stamp}_{tag}.json" for tag in ("in", "out"))
        h.write_json(req, dict(op=op, job=job, step=step, sid=self.instance.session, options=options))
        code, text = self.gateway.run_script((PAYLOAD / "fixture_b2_entry.csh").as_posix(),
                                             params=f"{req.as_posix()} {res.as_posix()}",
                                             session_id=self.instance.session, timeout=600)
        require(res.is_file(), f"{op} 缺少回执 {code} {text} {req}")
        reply = json.loads(res.read_text(encoding="utf8"))
        if reply.get("page") and (job, step) not in self.pages:
            self.pages.append((job, step))
        elif reply.get("page") is False and (job, step) in self.pages:
            self.pages.remove((job, step))
        require(not code and reply["ok"], f"{op} {job}/{step} {code} {text} {reply.get('error')}")
        return reply["value"]

    def prepare(self, job, archive=None):
        super().prepare(job, archive)
        layers = self.fixture("matrix", job)
        self.check(layers and len(set(layers)) == len(layers) and not any(
            n.startswith(("e2e_", "xytd_", "f01_")) or "+++" in n or n in {"gtl_cu", "ct-", "cb-", "dist_map"}
            for n in layers), "原始矩阵无夹具及临时层冲突", layers)
        self.golden[job] = layers

    def clean(self, job, step, extra=()):
        layers = self.fixture("matrix", job, step)
        expected = [*self.golden[job], *extra]
        self.check(sorted(layers) == sorted(expected), f"{job}/{step} 无额外层或缺层",
                   sorted(set(layers) ^ set(expected)))

    def bind_editor(self, job, step):
        from xytd_cam.core.genesis_session import resolve_context

        super().bind_editor(job, step)
        live = resolve_context(self.gateway, self.out / "rpc", allow_display=False)
        group = live.group_for(job, step)
        self.check(live.instance == self.instance and group and re.fullmatch(r"[0-9]+", group),
                   f"确认活动编辑组 {job}/{step}", group)
        return group

    def selected(self, tool, request, box, expected=None):
        job, step, layer = request.job, request.step, request.work_layer
        group = self.bind_editor(job, step)
        selection = self.fixture("select", job, step, group=group, layer=layer, box=box)
        count = selection["count"]
        self.check(count > 0 and (expected is None or count == expected), f"{tool} 框选数量", count)
        service = pinned_service(self.bridge, tool, job, step, group)
        ctx = service.load_context(step)
        self.check((ctx.job, ctx.step, ctx.work_layer) == (job, step, layer)
                   and not getattr(ctx, "error_message", ""), f"{tool} 冻结端工作层", ctx)
        if tool in ("char_edit", "stretch_edge"):
            field = "selected_count" if tool == "char_edit" else "selected_feature_count"
            self.check(getattr(ctx, field) == count, f"{tool} 冻结端选区", count)
        try:
            result = service.run(request)
        finally:
            if tool == "stretch_edge":
                units = self.fixture("units", job, step, group=group)
                self.check(units == selection["units"] and units in ("mm", "inch"), "退出还原单位", units)
        self.check(cleanup_ok(result), tool, result)
        return result


def pinned_service(bridge, tool, job, step, group):
    from xytd_cam.core.rpc_bridge import RpcServiceProxy, TOOL_SPECS

    class PinnedProxy(RpcServiceProxy):
        def _prepare_target(self, action, args, kwargs, directory, confirmation):
            target = super()._prepare_target(action, args, kwargs, directory, confirmation)
            route = kwargs["_job_scope"]
            require(route[1:4] == (job, step, group), f"框选后编辑组变更 {route}")
            # 加载与执行均禁止 Runner 在组失效时回退到 open_entity。
            kwargs["_job_scope"] = (*route[:4], "strict_existing")
            return target

    proxy = PinnedProxy(tool, bridge, TOOL_SPECS[tool].actions)
    proxy._interactive = False
    proxy._lock_target(job, step)
    return proxy


def check_copper_plan(vm):
    tools = tuple(tool for tool, _ in MESH_ACTIONS) + DFM_ACTIONS
    vm.check("linear_separate" not in tools, "线性铜皮暂停生产使用，Batch 2 跳过 linear_separate", tools)


def check_solid(stats):
    require(stats["surfaces"] == 1 and stats["lines"] == 0, "未得到单块面铜")
    h.near(stats["outer"], [0, 0, 20, 20], 0.15)
    h.near(stats["holes"], [[7, 7, 13, 13]], 0.15)


def mesh_roundtrip(vm, job, step):
    from xytd_cam.contracts import CopperRequest

    layer = fx.MESH
    vm.fixture("mesh", job, step, group=vm.bind_editor(job, step))
    before = fx.mesh_stats(vm.fixture("read", job, step, layer=layer))
    check_solid(before)
    control = before["outside"]
    vm.check(control.get("copper") == control.get("#L") == 1, "选区外一面一线", control)
    vm.golden["mesh"] = before
    vm.shot("01_cu_before_mesh.png", job, step, [layer])
    for tool, shot in MESH_ACTIONS:
        request = CopperRequest(job, step, tool, mode="partial", work_layer=layer)
        vm.selected(tool, request, [-1, -1, 21, 21], 1 if tool == "copper_to_mesh" else None)
        stats = fx.mesh_stats(vm.fixture("read", job, step, layer=layer))
        vm.shot(shot, job, step, [layer])
        vm.check(stats["outside"] == control, f"{tool} 选区外摘要一致", stats)
        if tool == "copper_to_mesh":
            vm.check(stats["surfaces"] == 0 and stats["lines"] > 1 and stats["diagonal"] > 0, "斜线网格", stats)
        else:
            check_solid(stats)
            vm.check(True, "还原外框与大开窗", stats)
        vm.clean(job, step, (layer,))


def copper(vm, job, step):
    from xytd_cam.contracts import CopperRequest

    check_copper_plan(vm)
    mesh_roundtrip(vm, job, step)
    vm.fixture("remove", job, step, layer=fx.MESH)
    vm.fixture("surface", job, step)
    for tool in DFM_ACTIONS:
        service = vm.service(tool, job, step)
        ctx = service.load_context(step)
        vm.check(ctx.ready and "gtl" in ctx.copper_layers, f"{tool} 信号层", ctx.error_message)
        result = service.run(CopperRequest(job, step, tool, mode="whole", layers=("gtl",), suffix="_cu"))
        vm.check(cleanup_ok(result), tool, result)
        if tool == "surface_separate":
            vm.clean(job, step, ("gtl_cu",))
            stats = h.feature_stats(vm.fixture("read", job, step, layer="gtl_cu"))
            vm.check(stats.get("copper", 0) > 0, "分离层含正面铜", stats)
            vm.fixture("remove", job, step, layer="gtl_cu")
        vm.clean(job, step)
    vm.shot("04_cu_dfm_done.png", job, step, ["gtl"])


def art(vm, job, step):
    from xytd_cam.contracts import CharEditRequest, StretchEdgeRequest
    from xytd_cam.modules.char_geometry import _parse_text_metas

    group = vm.bind_editor(job, step)
    original = vm.fixture("read", job, step, layer="gto", group=group)
    box = vm.fixture("texts", job, step, group=group)
    before = vm.fixture("read", job, step, layer="gto", group=group)
    added = list((Counter(before) - Counter(original)).elements())
    require(len(before) == len(original) + 3 and len(added) == 3, "丝印造样数量或原丝印发生异常")
    texts = [row for row in added if row.startswith("#T ")]
    metas = _parse_text_metas("\n".join(texts))
    require(len(texts) == 2 and sorted(m.angle_deg for m in metas) == [0, 90], "横排、竖排文字角度回读不符")
    # E105 将非直角文字保存为 text 符号的焊盘，焊盘自身角度为 0。
    pads = [row.partition(";")[0].split() for row in added if row.startswith("#P ")]
    require(len(pads) == 1 and pads[0][3:5] == ["text", "P"], "缺少斜角文字焊盘")
    h.near(list(map(float, pads[0][1:3])), [box[0]+4+20, (box[1]+box[3])/2], 0.001)
    vm.shot("05_char_before.png", job, step, ["gto"])
    req = CharEditRequest(job, step, work_layer="gto", height=0.8, dot_diameter=0.12,
                          spacing=0.1, direction="AUTO", selected_count=3)
    result = vm.selected("char_edit", req, box, 3)
    vm.check(result.processed_chars >= 6 and result.symbol == "r120", "字符替换数量与符号", result)
    after = vm.fixture("read", job, step, layer="gto")
    vm.check(True, "三组 r120 笔画与原丝印", fx.check_chars(before, after, box))
    vm.clean(job, step)
    vm.shot("06_char_after.png", job, step, ["gto"])
    layer = fx.AUX
    x, y, u, v = vm.fixture("rect", job, step, group=vm.bind_editor(job, step))
    h.near(fx.rectangle(vm.fixture("read", job, step, layer=layer)), [x+4, y+4, u-0.4, v-4], 0.001)
    vm.shot("07_stretch_before.png", job, step, [layer])
    auto = StretchEdgeRequest(job, step, layer, mode="auto_near", ref_type="profile", direction="out",
                              offset_mm=0.3, near_threshold_mm=1.0)
    manual = StretchEdgeRequest(job, step, layer, mode="manual_edges", ref_type="none", direction="out",
                                offset_mm=0.5, edges=("top", "left"))
    for request, target in ((auto, [x+4, y+4, u+0.3, v-4]), (manual, [x+3.5, y+4, u+0.3, v-3.5])):
        vm.selected("stretch_edge", request, [x-1, y-1, u+1, v+1], 4)
        actual = fx.rectangle(vm.fixture("read", job, step, layer=layer))
        h.near(actual, target, 0.001)
        vm.check(True, f"{request.mode} 四边坐标", actual)
        vm.clean(job, step, (layer,))
    vm.shot("08_stretch_after.png", job, step, [layer])


def delete_duplicates(vm, job, step):
    from xytd_cam.contracts import DeleteDupHoleRequest

    vm.fixture("dr_dup", job, step)
    before = fx.hole_counts(vm.fixture("dr_read", job, step)["rows"])
    vm.check(before.total() - len(before) >= 3, "造重孔", before.total() - len(before))
    service = vm.service("delete_dup_hole", job, step)
    ctx = service.load_context(step)
    vm.check(ctx.ready and "f01" in ctx.layers, "清孔上下文", ctx.error_message)
    result = service.run(DeleteDupHoleRequest(job, step, ("f01",)))
    vm.check(result.ok, "清孔", result.message)
    after = fx.hole_counts(vm.fixture("dr_read", job, step)["rows"])
    vm.check(after.total() == len(after) and after.keys() == before.keys(), "重孔归零且唯一孔位不变")


def tool_table(tools, increments=None):
    from decimal import Decimal

    table = {}
    for t in tools:
        require(t.number not in table, "刀号重复")
        size = float(Decimal(str(t.drill_size_um)) + (increments or {}).get(t.number, 0))
        table[t.number] = (t.shape, t.finish_size_um, size)
    return table


def increment_slots(vm, job, step):
    from xytd_cam.contracts import SlotAddOneRequest

    service = vm.service("slot_add_one", job, step)
    for attempt in range(2):
        ctx = service.load_context(step)
        vm.check(ctx.ready and "f01" in dict(ctx.tools_by_layer), "槽刀上下文", ctx.error_message)
        tools = dict(ctx.tools_by_layer)["f01"]
        increments = {t.number: 2 for t in tools if t.shape == "slot"}
        if increments or attempt:
            break
        vm.fixture("dr_slot", job, step)
    vm.check(increments and any(t.shape == "hole" for t in tools), "同时具备槽刀及圆刀")
    result = service.apply(SlotAddOneRequest(job, step, ("f01",)), preview={"f01": tools})
    vm.check(result.ok and result.changed == len(increments), "槽刀写回", result.message)
    actual = tool_table(service.load_tools(job, step, "f01"))
    vm.check(actual == tool_table(tools, increments), "槽刀精确 +2 µm，成品径及圆刀不变", actual)


def resize_drill(vm, job, step):
    from xytd_cam.contracts import DrillResizePick, DrillResizeRequest

    number = vm.fixture("dr_pair", job, step)
    service = vm.service("drill_resize", job, step)
    original = vm.fixture("dr_read", job, step)
    for target in (550, 450):
        ctx = service.load_context(step)
        vm.check(ctx.ready, "补整上下文", ctx.error_message)
        tools = dict(ctx.tools_by_layer)["f01"]
        table = tool_table(tools)
        vm.check(table[number][0] == "hole" and table[number][2] == 420, "埋雷刀径", table[number])
        pick = DrillResizePick("f01", number, target)
        result = service.apply(DrillResizeRequest(job, step, (pick,), ctx.snapshot), preview={"f01": tools})
        actual = tool_table(service.load_tools(job, step, "f01"))
        if target == 550:
            vm.check(result.ok is False and result.changed == 0 and "孔距不足" in result.message
                     and "70.0000 µm < 100 µm" in result.message, "0.070 mm 孔距闭锁", result.message)
            vm.check(actual == table and vm.fixture("dr_read", job, step) == original, "拦截后图元和刀表零变化")
        else:
            vm.check(result.ok and result.changed == 1 and actual == tool_table(tools, {number: 30}),
                     f"原刀号 T{number} 补整至 450 µm", result.message)


def add_tail(vm, job, step):
    from xytd_cam.contracts import EndholeRequest

    x, y = vm.fixture("dr_origin", job, step)
    before = vm.fixture("dr_read", job, step)["rows"]
    service = vm.service("endhole", job, step)
    ctx = service.load_context()
    sizes = service.load_tools(job, step, "f01")
    vm.check(sizes and sizes == dict(ctx.tools_by_layer)["f01"] and (ctx.job, ctx.step) == (job, step),
             "尾孔刀径预览", sizes)
    result = service.apply(EndholeRequest(job, step, "f01", x, y), expected_tool_sizes_um=sizes)
    vm.check(result.ok, "尾孔写入", result.message)
    expected = []
    for diameter in sorted(set(sizes)):
        if expected:
            x = round(x + ((expected[-1][2] + diameter) / 2000 + 1), 6)
        expected.append((x, y, diameter))
    fx.verify_tail(before, vm.fixture("dr_read", job, step)["rows"], expected)
    vm.check([(p.x, p.y, p.diameter_um) for p in result.placements] == expected, "尾孔逐点回读", expected)


def drill(vm, job, step):
    baseline = vm.fixture("dr_read", job, "pnl")
    vm.golden["pnl/f01"] = baseline
    try:
        for run in (delete_duplicates, increment_slots, resize_drill, add_tail):
            run(vm, job, step)
            vm.clean(job, step)
        vm.shot("09_drill_done.png", job, step, ["f01"])
    finally:
        vm.check(vm.fixture("dr_read", job, "pnl") == baseline, "pnl/f01 图元及刀表未变")


def run_phase(vm, job, step, func):
    vm.clean(job, step)
    vm.fixture("copy_step", job, step)
    try:
        func(vm, job, step)
    finally:
        layers = vm.fixture("matrix", job, step)
        for layer in fx.LAYERS[step]:
            if layer in layers and layer not in vm.golden[job]:
                vm.attempt(f"清理 {layer}", vm.fixture, "remove", job, step, layer=layer)
        vm.clean(job, step)


def run_batch(vm, phases=None):
    enabled = set(PHASES if phases is None else phases)
    require(enabled and enabled <= set(PHASES), "阶段无效")
    vm.connect()
    if enabled - {"2.4"} and vm.attempt("导入写入样本", vm.prepare, JOB, SAMPLE):
        for phase, step, func in (("2.1", "edit_cu", copper), ("2.2", "edit_art", art), ("2.3", "edit_drl", drill)):
            if phase in enabled:
                vm.attempt(f"{phase} {step}", run_phase, vm, JOB, step, func)
    if "2.4" in enabled:
        for job, func in ((EXP, normal), (NEG, negative)):
            if vm.attempt(f"导入 {job}", vm.prepare, job, SAMPLE):
                vm.attempt(f"2.4 {job}", func, vm, job)


def main(argv=None):
    args = parse_args(argv)
    if args.stage_payload:
        stage_payload(h.ROOT, args.payload_dir)
        return 0
    require(HERE == PAYLOAD and os.environ.get("USERNAME", "").lower() == "s01lab", "仅允许来宾执行")
    out = Path(os.environ["XYTD_OUT_DIR"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not any((out / n).exists() for n in ("report.json", "golden.json", "fixture", "exports",
                                                 "genesis_logs", "rpc")) and not list(out.glob("*.png")),
            "请使用本轮独立输出目录")
    vm = VM(out)
    try:
        vm.attempt("Batch 2", run_batch, vm, args.phases.split(","))
    finally:
        passed = vm.finish()
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
