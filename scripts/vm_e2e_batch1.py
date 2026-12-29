r"""XYTD_CAM V3.71 断网写入验收。

宿主机 python scripts/vm_e2e_batch1.py --stage-payload --payload-dir D:\vm_media\b1
run_vm_job.ps1 将载荷挂入 current/payload 后，由 S01Lab 在唯一空闲 E105 会话中运行
C:\xytd_py312\python.exe C:\xytd_run\current\payload\vm_e2e_batch1.py --run-guest
"""
import argparse
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import re
import sys

if __package__:
    from . import vm_e2e_harness as h
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import vm_e2e_harness as h

TEMPLATE = Path(r"\\win-md1s4dd90dl\公共文件\工程\工程文件\模版\样模板\CAM")
TWO, FOUR, NEG = "e2e_2s_b1", "e2e_4l_b1", "e2e_fb_neg"
PLUS = ("gtl+++", "gbl+++")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="V3.71 Batch 1 断网写入验收")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--stage-payload", action="store_true")
    group.add_argument("--run-guest", action="store_true")
    parser.add_argument("--payload-dir", type=Path)
    parser.add_argument("--template-mb", type=Path, default=TEMPLATE / "mb.tgz")
    parser.add_argument("--template-mb4", type=Path, default=TEMPLATE / "mb+4.tgz")
    parser.add_argument("--phases", default="1.1,1.2,1.3,1.4")
    args = parser.parse_args(argv)
    if args.stage_payload and not args.payload_dir:
        parser.error("--stage-payload 需要 --payload-dir")
    return args


def origin_action(vm, tool, negative=False, *, natural=False):
    from xytd_cam.contracts import OriginRequest

    service = vm.service(tool, TWO, "orig")
    ctx = service.load_context()
    vm.check(ctx.ready and ctx.step == "orig", f"{tool} 上下文", ctx.error_message)
    request = OriginRequest(TWO, "orig", tool, outline="gko", layers=PLUS if tool == "delete_plus_layers" else (),
                            target=ctx.target if tool == "copy_edit" else "")
    preview = service.preview(request)
    if natural:
        vm.check(preview.issues and not preview.completed, "天然脏稿预览检出几何缺陷，未执行写回",
                 {"issues": preview.issues, "completed": preview.completed, "message": preview.message})
        return
    if negative:
        vm.check(any("未闭合" in s for s in preview.issues) and not preview.completed,
                 "断框预览明确报错，禁止进入 run", [preview.ok, preview.issues, preview.message])
        return
    vm.check(preview.ok and preview.token and not preview.issues, f"{tool} 预览", preview.message)
    result = service.run(replace(request, confirmed=True, token=preview.token))
    vm.check(result.ok, f"{tool} 写入", result.message)
    if tool == "prepare_origin":
        vm.check(set(result.completed) == {"zero_point", "tidy_outline", "build_profile"},
                 "整理三阶段全部完成", result.completed)


def origin(vm):
    original = vm.fixture("outline", TWO, "orig")
    source = None
    if original["issues"]:
        vm.golden["natural_orig"] = original
        origin_action(vm, "prepare_origin", natural=True)
        source = vm.fixture("seed_clean_orig", TWO, "orig", original_digest=original["digest"])
        vm.bind_editor(TWO, "orig")
    golden = vm.fixture("snapshot", TWO, "orig")
    if original["issues"]:
        h.compare_steps(source, golden)
        vm.check(True, "以 edit 重建 orig，Profile、矩阵与逐层图元统计一致", golden["profile"])
    vm.golden["orig"] = golden
    vm.check(golden["board"] and "gko" in golden["layers"], "记录原始矩阵和板层统计", golden["size"])
    dirty = vm.fixture("dirty", TWO, "orig")
    vm.check(dirty["symbols"] == ["r5"] and not dirty["issues"] and dirty["profile"]
             and dirty["profile"] != golden["profile"],
             "造脏线宽和错误 Profile", dirty)
    # LIMITS 包括线宽，换符号会改变包围盒尺寸，平移比对使用中心。
    for i, delta in enumerate((17.35, -9.42)):
        h.near(sum(dirty["box"][i::2]) / 2, sum(golden["gko"][i::2]) / 2 + delta)
    vm.attempt("原稿造脏图", vm.shot, "01_origin_dirty.png", TWO, "orig", ["gko", "gtl"])
    seed = vm.fixture("break", TWO, "orig")
    vm.golden["break"] = seed
    broken = seed["broken"]
    vm.check(broken["issues"], "已删除外框线", seed["line"])
    origin_action(vm, "prepare_origin", negative=True)
    observed = vm.fixture("outline", TWO, "orig")
    vm.check(observed == broken and observed["box"] != golden["gko"], "断框后偏移位置及图元未变", observed)
    repaired = vm.fixture("repair", TWO, "orig", line=seed["line"])
    vm.check(not repaired["issues"] and repaired["box"] == dirty["box"], "补线后闭合且未移动", repaired)
    origin_action(vm, "prepare_origin")
    clean = vm.fixture("outline", TWO, "orig")
    vm.check(clean["symbols"] == ["r1"] and not clean["issues"], "外框闭合且全部为 r1", clean)
    h.near(clean["origin"], [0, 0])
    origin_action(vm, "delete_plus_layers")
    actual = vm.fixture("snapshot", TWO, "orig")
    vm.check(actual["profile"] and actual["size"], "整理后已回读有效 Profile 和尺寸",
             {"profile": actual["profile"], "size": actual["size"]})
    h.near(actual["size"], golden["size"])
    vm.check(not set(PLUS).intersection(actual["layers"]), "矩阵无假层且 Profile 已恢复", actual["profile"])
    origin_action(vm, "copy_edit")
    edit = vm.fixture("snapshot", TWO, "edit")
    h.compare_steps(actual, edit)
    vm.check(True, "edit 与 orig 的 Profile、矩阵及逐层 FEAT_HIST 完全一致")
    vm.golden["edit"] = edit
    vm.shot("02_origin_clean.png", TWO, "orig", ["gko", "gtl"])


def log_offsets():
    return {p: p.stat().st_size for p in Path("C:/tmp").glob("log-genflex*") if p.is_file()}


def checklist_closed(offsets):
    for path, size in log_offsets().items():
        offset = offsets.get(path, 0)
        with path.open("rb") as stream:
            stream.seek(offset if size >= offset else 0)
            lines = stream.read().lower().splitlines()
        commands = [line for line in lines if b"chklist=valor_analysis_signal" in line]
        if all(any(name in row and mode in row for row in commands)
               for name, mode in [(b"chklist_res_close,", b"mode=close"), (b"chklist_close,", b"mode=hide")]):
            return True
    return False


def line_check(vm):
    from xytd_cam.contracts import LineCheckLocateRequest, LineCheckRequest

    service = vm.service("line_check", TWO, "edit")
    ctx = service.load_context()
    vm.check(ctx.ready, "线路检查就绪", ctx.error_message)
    before = vm.golden["edit"]
    ruler = ""
    try:
        result = service.run(LineCheckRequest(TWO, "edit", ctx.layers))
        vm.check(result.ok, "单片线检", result.message)
        for key in ["min_width", "min_spacing"] + (["min_annular"] if before["drills"] else []):
            value = getattr(result, key)
            match = re.fullmatch(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?:mm|mil)?\s*", value, re.I)
            # 孔环结果截断时生产服务保留最小值和位置，但会将计数置零。
            place = getattr(result, key.removeprefix("min_") + "_place")
            vm.check(match and math.isfinite(float(match[1])) and float(match[1]) > 0 and place.ready,
                     key, dict(value=value, layer=place.layer, count=getattr(result, key + "_count")))
        layers = list(ctx.layers[:2])
        if result.width_place.ready:
            located = service.locate(LineCheckLocateRequest("width", result.width_place, job=TWO, step="edit"))
            ruler = located.ruler_layer
            vm.check(located.ok, "定位最小线宽", located.message)
            layers = [result.width_place.layer] + ([ruler] if ruler else [])
        vm.shot("03_edit_line_check.png", TWO, "edit", layers)
    finally:
        offsets = log_offsets()
        service.close_results(TWO, "edit", clear_markers=True, ruler_layer=ruler)
        matrix = vm.fixture("matrix", TWO, "edit")
        vm.check(matrix == before["layers"] and not any(n.startswith("xytd_lr_") for n in matrix),
                 "临时标尺层清零", matrix)
        vm.check(checklist_closed(offsets), "原生日志确认关闭检查结果并隐藏检查表")


SMT_SEEDS = {
    "gw-gto": ("silk_screen", ("gto", "1--1-.gto")),
    "gw-gbo": ("silk_screen", ("gbo", "1--1-.gbo")),
    "gw-gtp": ("solder_paste", ("1--1-.gpt", "gtp", "gts")),
    "gw-gbp": ("solder_paste", ("1--1-.gpb", "gbp", "gbs")),
}


def smt_seed_plan(c, job, step):
    matrix = {m.name.lower(): m.name for m in c.list_layers(job, fresh=True)}
    plan = {}
    for dst, (kind, candidates) in SMT_SEEDS.items():
        if dst in matrix:
            continue
        for key in candidates:
            src = matrix.get(key)
            if src and int(h.histogram(c, f"{job}/{step}/{src}")["gFEAT_HISTtotal"]) > 0:
                plan[dst] = (kind, src)
                break
    h.require({kind for kind, _ in plan.values()} == {"silk_screen", "solder_paste"},
              f"无法同时新建非空丝印与锡膏层，停止造层 {plan}")
    return plan


def cleanup_smt(c, job, receipt, layers):
    h.require(layers and layers == json.loads(receipt.read_text("utf8")) and set(layers) <= SMT_SEEDS.keys(),
              "拒绝清理非本次创建的贴片层")
    remove_smt_layers(c, job, layers)
    receipt.unlink()


def remove_smt_layers(c, job, layers):
    errors = []
    for name in reversed(layers):
        try:
            c.checked_com("delete_layer", layer=name)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    remaining = set(layers).intersection(m.name.lower() for m in c.list_layers(job, fresh=True))
    h.require(not errors and not remaining, f"贴片临时层未清理 {errors} {remaining}")


def _smt_sources(vm, ctx):
    from xytd_cam.modules.makedwg.rules import filter_smt_layers, smt_process_key

    live = vm.fixture("snapshot", TWO, "edit")
    matrix = live["layers"]
    vm.check([m.name for m in ctx.layers] == matrix, "贴片源层与 edit 实时矩阵一致", matrix)
    names = tuple(m.name for m in filter_smt_layers(ctx.layers))
    for process in ("silk", "paste"):
        counts = {n: int(live["hist"][n]["gFEAT_HISTtotal"]) for n in names if smt_process_key(n) == process}
        vm.check(any(n > 0 for n in counts.values()), f"edit {process} 必须有非空源层", counts)
    return names


def _export_path(vm, exported, dest, smt):
    expected = dest / (TWO.upper() + ("-贴片图.dxf" if smt else "-单体图.dxf"))
    path = Path(exported.exported_file) if exported.exported_file else expected
    vm.check(path.name == expected.name and path.resolve() == expected.resolve(),
             "导出文件名及目录与预期一致", {"actual": str(path), "expected": str(expected)})
    return path


def drawing(vm, smt):
    seeded = vm.fixture("seed_smt", TWO, "edit") if smt else []
    try:
        _draw_and_export(vm, smt)
    finally:
        if seeded:
            vm.fixture("cleanup_smt", TWO, "edit", layers=seeded)


def _draw_and_export(vm, smt):
    from xytd_cam.contracts import MakeDwgExportRequest, MakeDwgFrameConfig, MakeDwgRequest
    from xytd_cam.modules.makedwg.rules import smt_output_layers

    tool, variant = ("makedwg_smt", "smt") if smt else ("makedwg", "dwg")
    service = vm.service(tool, TWO, "edit")
    ctx = service.load_context()
    if smt:
        names = _smt_sources(vm, ctx)
    else:
        stats = vm.golden["edit"]["hist"]
        names = tuple(m.name for m in ctx.layers if m.context == "board" and m.name in stats
                      and int(stats[m.name]["gFEAT_HISTtotal"]))
        vm.check(names, "单体图有效源层", names)
    config = MakeDwgFrameConfig(enabled=True)
    result = service.run(MakeDwgRequest(TWO, "edit", names, add_frame=True, frame_config=config,
                                        frame_variant=variant))
    vm.check(result.ok and result.frame_applied and result.created_layers, f"{tool} 生成带框画布", result.message)
    layers = result.output_layers if smt else (result.output_layer,)
    if smt:
        vm.check(sorted(result.processed_layers) == sorted(names), "实际处理全部选中贴片源层", result.processed_layers)
        vm.check(layers == smt_output_layers("edit") and result.output_layer == layers[0],
                 "丝印和锡膏画布符合生产命名与顺序", layers)
    vm.check(set(layers) <= set(result.created_layers), "画布归属", layers)
    image = "05_edit_makedwg_smt_canvas.png" if smt else "04_edit_makedwg_canvas.png"
    vm.attempt("画布截图", vm.shot, image, TWO, "edit", list(result.created_layers))
    dest = vm.out / "exports" / tool
    dest.mkdir(parents=True)
    exported = service.export_dwg(MakeDwgExportRequest(
        TWO, "edit", result.output_layer, dest.as_posix(), auto_sort=False, add_frame=True, frame_config=config,
        cleanup_after_export=True, canvas_digest=result.canvas_digest, frame_digest=result.frame_digest,
        frame_variant=variant, created_layers=result.created_layers, labels=result.labels,
        output_layers=result.output_layers))
    vm.check(exported.ok, f"{tool} 导出", exported.message)
    path = _export_path(vm, exported, dest, smt)
    entities = h.validate_dxf(path, smt, output_layers=layers)
    vm.check(not smt or set(layers) <= entities, "DXF 实体层", sorted(entities))
    remaining = set(result.created_layers).intersection(vm.fixture("matrix", TWO, "edit"))
    vm.check(exported.cleaned and not remaining, "导出后自动删除画布及图框", sorted(remaining))


def _frame_profile(c, job, bounds):
    x, y, r, t = bounds
    layer = "e2e_b1_rect"
    if layer in {m.name for m in c.list_layers(job, fresh=True)} or r - x < 100 or t - y < 50:
        raise ValueError(f"矩形临时层冲突或不安全的模板尺寸 {bounds}")
    com = c.checked_com
    com("create_layer", ins_layer="", layer=layer, context="misc", type="signal", polarity="positive")
    try:
        with c.isolated_layer_scope(layer, work_layer=layer):
            points = [(x, y), (r, y), (r, t), (x, t), (x, y)]
            for (xs, ys), (xe, ye) in zip(points, points[1:]):
                com("add_line", xs=xs, ys=ys, xe=xe, ye=ye, symbol="r1", polarity="positive", attributes="no")
            com("sel_clear_feat")
            com("sel_reverse")
            if int(com("get_select_count")) != 4:
                raise RuntimeError("Profile 四边未全部选中")
            com("sel_create_profile")
    finally:
        com("delete_layer", layer=layer)


def _frame_import(c, job, step, template):
    com = c.checked_com
    sr = f"-t step -e {job}/{step} -d SR"
    before = c.do_info(sr, units="mm")
    if not before.get("gSRstep"):
        raise RuntimeError("拼板副本未找到 S&R")
    existing = {m.name for m in c.list_layers(job)}
    com("filter_reset", filter_name="popup")
    for name in sorted(existing):
        com("clear_layers")
        with c.isolated_layer_scope(name, work_layer=name, restore_state=False):
            com("sel_reverse")
            if int(com("get_select_count")):
                com("sel_delete")
    for m in c.list_layers(template, strict_types=True):
        entity = f"-t layer -e {template}/pnl/{m.name} -d FEATURES"
        raw = c.do_info_text(entity, units="mm")
        if not re.search(r"(?m)^\s*(?:#\d+\s+)?#[PLATSB]\s", raw):
            continue
        if m.name not in existing:
            com("create_layer", ins_layer="", layer=m.name, context=m.context, type=m.layer_type, polarity="positive")
        com("copy_layer", source_job=template, source_step="pnl", source_layer=m.name,
            dest="layer_name", dest_layer=m.name, mode="replace", invert="no")
        source = c.do_info(f"-t layer -e {template}/pnl/{m.name} -d FEAT_HIST", units="mm")
        target = c.do_info(f"-t layer -e {job}/{step}/{m.name} -d FEAT_HIST", units="mm")
        if not source or source != target:
            raise RuntimeError(f"{m.name} 模板复制后图元统计不符：{source} / {target}")
    if c.do_info(sr, units="mm") != before:
        raise RuntimeError("更换模板框后 S&R 发生变化")


def _template_geometry(c, job, step, ymin=0.0):
    from xytd_cam.modules.align_frame_geometry import scan_geometry

    layers, references = [], {}
    for layer in c.list_layers(job, fresh=True):
        text = c.do_info_text(f"-t layer -e {job}/{step}/{layer.name} -d FEATURES", units="mm")
        geometry = scan_geometry(text, profile_ymin=ymin)
        layers.append((layer, text, geometry))
        if geometry.references:
            references[layer.name] = geometry.references
    h.require(references, f"{job}/{step} 未找到五点定位基准")
    ref = next(iter(references.values()))[0]
    box = [ref.xmin, ref.ymin, ref.xmax, ref.ymax]
    h.require(all(map(math.isfinite, box)) and ref.xmax - ref.xmin >= 100 and ref.ymax - ref.ymin >= 50,
              f"五点定位尺寸不安全 {box}")
    for name, candidates in references.items():
        for candidate in candidates:
            values = [candidate.xmin, candidate.ymin, candidate.xmax, candidate.ymax, candidate.inset]
            h.require(all(abs(a - b) <= 0.01 for a, b in zip(values, [*box, ref.inset])),
                      f"{name} 层五点定位基准冲突 {candidate} / {ref}")
    return box, ref, sorted(references), layers


def _middle_holes(name, geometry, ref):
    from xytd_cam.modules.align_frame_geometry import middle_groups

    moving, has_fixed = middle_groups(geometry, ref)
    middle = (ref.xmin + ref.xmax) / 2
    for a, b in moving:
        yield name, a > middle, True, a, b
    if has_fixed:
        # 生产接口仅返回底部组是否存在。逐孔调用同一判定，保留各孔的实测坐标。
        for point in geometry.pads:
            if middle_groups(replace(geometry, pads=(point,)), ref)[1]:
                yield name, point[0] > middle, False, *point


def _frame_read(c, job, step, box, scanned=None):
    x, y, r, t = box
    reference_box, ref, reference_layers, layers = scanned or _template_geometry(c, job, step, y)
    h.near(reference_box, box)
    corners = [(x, y), (r, y), (r, t), (x, t), (x, y)]
    sides = list(zip(corners, corners[1:]))
    frames, specs, bottom, spare, holes = [], [], [], [], []
    for layer, text, geometry in layers:
        name = layer.name
        holes.extend(_middle_holes(name, geometry, ref))
        counts = [0] * 4
        for row in text.splitlines():
            fields = re.sub(r"^\s*#\d+\s+", "", row).split()
            if len(fields) < 3 or fields[0] not in ("#P", "#T", "#L", "#A", "#OB", "#OS", "#OC"):
                continue
            kind = fields[0]
            a, b = map(float, fields[1:3])
            if b < -20:
                spare.append((name, kind, a, b))
                if kind in ("#L", "#A", "#OC"):
                    spare.append((name, kind, *map(float, fields[3:5])))
            if kind == "#T":
                match = re.search(r"(\d+(?:\.\d+)?)\*(\d+(?:\.\d+)?)\*(\d+)\s*PCS/PNL\b", row, re.I)
                if match and layer.context == "board":
                    specs.append((name, *map(float, match.groups())))
                if b <= y + 15:
                    bottom.append((name, a, b))
            if kind == "#L":
                end = tuple(map(float, fields[3:5]))
                for i, (p, q) in enumerate(sides):
                    for start, stop in ((p, q), (q, p)):
                        if max(math.dist((a, b), start), math.dist(end, stop)) < 0.02:
                            counts[i] += 1
        if counts == [1] * 4:
            frames.append(name)
    return dict(profile=box, reference_layers=reference_layers, frames=sorted(frames), specs=sorted(specs), bottom=sorted(bottom),
                spare=sorted(spare), holes=sorted(holes), units=c.get_units(fresh=True))


def align_fixture(c, job, step, template="", bounds=None):
    expected = {("e2e_2s_b1", "pnl_align"): "mb", ("e2e_4l_b1", "pnl_align4"): "mb+4"}
    if (job, step) not in expected or (template and template != expected[job, step]):
        raise ValueError(f"非指定模板副本 {job}/{step} {template}")
    if c.get_active_context(live=True) != (job, step):
        raise RuntimeError("对齐夹具目标与活动编辑页不符")

    scanned = None
    if template or bounds:
        with c.metric_units():
            if template:
                _frame_import(c, job, step, template)
                scanned = _template_geometry(c, job, step)
                bounds = scanned[0]
            _frame_profile(c, job, bounds)
        h.near(h.bounds(c, f"{job}/{step}"), bounds)
        if not template:
            return c.get_units(fresh=True)
    return _frame_read(c, job, step, h.bounds(c, f"{job}/{step}"), scanned)


def _check_frame(vm, base, now, target, pcs):
    x, y, r, t = target
    h.near(now["profile"], target)
    vm.check(now["reference_layers"] == base["reference_layers"], "五点定位层保持一致且基准贴合 Profile",
             now["reference_layers"])
    if base["frames"]:
        vm.check(now["frames"] == base["frames"], "横竖四边唯一闭合且贴合 Profile", now["frames"])
    vm.check([s[0] for s in now["specs"]] == [s[0] for s in base["specs"]], "规格文字层及数量")
    for _, w, height, count in now["specs"]:
        h.near([w, height, count], [r - x, t - y, pcs])
    vm.check(now["units"] == base["units"], "编辑器长度单位恢复", now["units"])
    for key in ("bottom", "spare", "holes"):
        vm.check([p[:-2] for p in base[key]] == [p[:-2] for p in now[key]], f"{key} 图元身份和数量")
        shifts = []
        for old, new in zip(base[key], now[key]):
            dx = r - base["profile"][2] if key == "holes" and old[1] else 0
            dy = t - base["profile"][3] if key == "holes" and old[2] else 0
            shifts.append((new[-2] - old[-2] - dx, new[-1] - old[-1] - dy))
        deviation = max(math.hypot(*v) for v in shifts)
        if key == "holes":
            deviation = max(deviation, max(math.dist(a, b) for a in shifts for b in shifts))
        vm.check(deviation < 0.001, f"{key} 最大坐标或组内相对偏差 < 0.001 mm", deviation)


def align(vm, job, step, template):
    from xytd_cam.contracts import AlignFrameRequest

    vm.fixture("copy_step", job, step, source="pnl")
    base = vm.fixture("align", job, step, template=template)
    vm.golden[step] = base
    vm.check(all(base[k] for k in ("reference_layers", "specs", "bottom", "spare", "units"))
             and len(base["holes"]) >= 2, "已取得定位基准、规格字、底字、备件、孔组与单位",
             {"frames": base["frames"], "reference_layers": base["reference_layers"]})
    layers = [(base["frames"] or base["reference_layers"])[0], base["specs"][0][0]]
    if template == "mb":
        vm.attempt("对齐前截图", vm.shot, "06_pnl_align_before.png", job, step, list(dict.fromkeys(layers)))
    x, y, r, t = base["profile"]
    for dx, dy in ([(10, 0), (0, 0), (0, 15), (4, -5)] if template == "mb" else [(10, 15)]):
        target = [x, y, r + dx, t + dy]
        vm.check(vm.fixture("align", job, step, bounds=target) == base["units"], "Profile 造偏完成", target)
        service = vm.service("align_frame", job, step)
        ctx = service.load_context(step=step)
        vm.check(ctx.ready and bool(ctx.reference_layers) and ctx.detected_pcs > 0, "五点定位和安全区", ctx.error_message)
        result = service.run(AlignFrameRequest(job, step))
        vm.check(result.ok, "模板框对齐", result.message)
        _check_frame(vm, base, vm.fixture("align", job, step), target, ctx.detected_pcs)
    if template == "mb":
        vm.shot("07_pnl_align_after.png", job, step, list(dict.fromkeys(layers)))


MODES = (
    ("set", "set_fb", "08_fb_set.png"),
    ("pnl", "pnl_fb_solid", "09_fb_solid.png"),
    ("mesh_pnl", "pnl_fb_mesh", "10_fb_mesh.png"),
    ("vent_pnl", "pnl_fb_vent", "11_fb_vent.png"),
    ("complex", "pnl_fb_complex", "12_fb_complex.png"),
)


def negative_border(vm):
    from xytd_cam.contracts import FengbianRequest

    vm.prepare(NEG, source=TWO)
    vm.fixture("partial", NEG, "pnl")
    before = vm.fixture("snapshot", NEG, "pnl", detailed=True)
    service = vm.service("fengbian_pnl", NEG, "pnl")
    ctx = service.load_context()
    vm.check(ctx.partial_pairs and "gtl" in ctx.missing_layers, "负例缺失目标层", ctx.missing_layers)
    result = service.run(FengbianRequest(NEG, "pnl", ctx.mode))
    after = vm.fixture("snapshot", NEG, "pnl", detailed=True)
    vm.check(before == after, "缺半对层时矩阵、S&R、Profile 和逐层图元零改动")
    vm.check(not result.ok and not result.processed_targets and "不成对" in result.message,
             "缺半对层明确拦截", result.message)


def check_copper(vm, name, style, old, new):
    def added(key):
        return new.get(key, 0) > old.get(key, 0)

    vm.check(new["digest"] != old["digest"], f"{name} 封边图元发生变化", [old, new])
    if style == "mesh":
        valid = all(added(angle) or added("poly_" + angle) for angle in ("45", "135"))
    elif style.startswith("vent:"):
        # Genesis fill_params 角度为顺时针定义：45° 槽边对应笛卡尔 135°（dx*dy<0），135° 对应 45°。
        angle = {"45": "135", "135": "45"}[style.split(":")[1]]
        valid = added(angle) or (added("poly_" + angle) and added("#S"))
    else:
        valid = added("copper")
    vm.check(valid, f"{name} 新增 {style} 封边图元", new)


def border(vm, mode, step, image):
    from xytd_cam.contracts import FengbianRequest

    vm.fixture("copy_step", TWO, step, source="set" if mode == "set" else "pnl")
    service = vm.service("fengbian_" + mode, TWO, step)
    ctx = service.load_context()
    targets = tuple(p.target_layer for p in ctx.active_pairs)
    vm.check(ctx.step == step and ctx.mode == mode and targets and not ctx.partial_pairs,
             "确认副本及完整源目标层对", [(p.source_layer, p.target_layer) for p in ctx.active_pairs])
    styles = {}
    for i, layer in enumerate(targets):
        angle = "135" if layer in {"gbl", "l6", "l7", "l8", "l9"} else "45"
        styles[layer] = {"mesh_pnl": "mesh", "vent_pnl": "vent:" + angle,
                         "complex": "vent:135" if i % 2 else "mesh"}.get(mode, "solid")
    if mode == "complex":
        vm.check(len(set(styles.values())) > 1, "复合封边具有不同样式", styles)
    before = vm.fixture("strip", TWO, step, targets=targets)
    vm.check(set(before["stripped"]) == set(targets), "逐层移除外围旧铜数量", before["stripped"])
    request = FengbianRequest(TWO, step, mode, layer_styles=tuple(styles.items()) if mode == "complex" else ())
    result = service.run(request)
    vm.check(result.ok and set(result.processed_targets) == set(targets), "全部封边目标已写回", result.message)
    after = vm.fixture("snapshot", TWO, step, detailed=True)
    vm.check(before["layers"] == after["layers"] and not any(n.startswith("xytd_") for n in after["layers"]),
             "无残留临时层", after["layers"])
    vm.check(before["sr"] == after["sr"] and before["profile"] == after["profile"], "子板和 Profile 未变")
    for pair in ctx.active_pairs:
        source, target = pair.source_layer, pair.target_layer
        vm.check(before["features"][source] == after["features"][source], f"保留源层 {source} 的文字和孔")
        check_copper(vm, target, styles[target], before["features"][target], after["features"][target])
    vm.shot(image, TWO, step, list(targets[:2]))


def run_batch(vm, phases=None):
    enabled = set(phases or ("1.1", "1.2", "1.3", "1.4"))
    vm.connect()
    samples = Path(os.environ["XYTD_SAMPLES_DIR"])
    templates = h.PAYLOAD / "templates"
    two = vm.attempt("导入双层板", vm.prepare, TWO, samples / "2s43791a0.tgz")
    # 1.1 会删除旧 edit 并触发 Genesis 清空引用它的 set/pnl S&R，故先执行 1.3 与 1.4 再执行 1.1 与 1.2。
    if two and "1.3" in enabled and vm.attempt("准备 mb", vm.prepare, "mb", templates / "mb.tgz"):
        vm.attempt("1.3 双层模板四连测", align, vm, TWO, "pnl_align", "mb")
    if "1.3" in enabled and vm.attempt("导入四层板", vm.prepare, FOUR, samples / "4p43483a0-s.tgz"):
        if vm.attempt("准备 mb+4", vm.prepare, "mb+4", templates / "mb+4.tgz"):
            vm.attempt("1.3 四层模板联合对齐", align, vm, FOUR, "pnl_align4", "mb+4")
    if two and "1.4" in enabled:
        vm.attempt("1.4 缺半对层", negative_border, vm)
        for mode, step, image in MODES:
            vm.attempt("1.4 " + mode, border, vm, mode, step, image)
    if two:
        if "1.1" in enabled:
            vm.attempt("1.1 原稿整理", origin, vm)
        if "1.2" in enabled and "edit" in vm.golden:
            vm.attempt("1.2 单片线检", line_check, vm)
            vm.attempt("1.2 单体图", drawing, vm, False)
            vm.attempt("1.2 贴片图", drawing, vm, True)


def main(argv=None):
    args = parse_args(argv)
    if args.stage_payload:
        h.stage_payload(h.ROOT, args.payload_dir, args.template_mb, args.template_mb4)
        return 0
    h.require(h.HERE == h.PAYLOAD and os.environ.get("USERNAME", "").lower() == "s01lab", "仅允许来宾执行")
    out = Path(os.environ["XYTD_OUT_DIR"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    h.require(not any((out / n).exists() for n in ("report.json", "golden.json", "fixture", "exports", "genesis_logs"))
              and not list(out.glob("*.png")), "请使用本轮独立输出目录")
    phases = [p.strip() for p in args.phases.split(",") if p.strip()]
    vm = h.VM(out)
    try:
        vm.attempt("Batch 1", run_batch, vm, phases)
    finally:
        passed = vm.finish()
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
