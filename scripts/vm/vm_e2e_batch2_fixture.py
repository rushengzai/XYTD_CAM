"""Batch 2 来宾管道，独立造样与图元回读。"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import sys
import traceback

HERE = Path(__file__).resolve().parent
PAYLOAD = Path("C:/xytd_run/current/payload")
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PAYLOAD / "src"))

import vm_e2e_harness as h

require = h.require


JOB, EXP, NEG = "e2e_2s_b2", "e2e_2s_b2_exp", "e2e_2s_b2_neg"
SAMPLE = Path("C:/xytd_samples/2s43791a0.tgz")
MESH, AUX = "e2e_cu_mesh", "e2e_se_aux"
LAYERS = {"edit_cu": (MESH, "gtl_cu"), "edit_art": (AUX,), "edit_drl": ()}


def seed_short(c, job, step):
    """找焊盘最密的一行或一列，跨接不同位置。异网由真实比对报告确认。"""
    require((job, step) == (NEG, "edit"), "短路夹具仅限隔离工单")
    pads = set()
    for row in h.features(c, f"{job}/{step}/gtl"):
        fields = row.partition(";")[0].split()
        if len(fields) >= 5 and fields[0] == "#P" and fields[4] == "P":
            point = tuple(map(float, fields[1:3]))
            require(all(map(math.isfinite, point)), "焊盘坐标无效")
            pads.add(point)
    require(len(pads) >= 3, "缺少分散的正极性焊盘")
    lines = {}
    for x, y in pads:
        for axis, fixed, variable in (("x", y, x), ("y", x, y)):
            lines.setdefault((axis, round(fixed)), []).append(variable)
    (axis, fixed), span = max(sorted(lines.items()), key=lambda item: (len(item[1]), max(item[1]) - min(item[1])))
    require(len(span) >= 3 and min(span) != max(span), "未找到跨多焊盘的短路线")
    start, end = (min(span), fixed), (max(span), fixed)
    if axis == "y":
        start, end = start[::-1], end[::-1]
    com = c.checked_com
    display(c, ["gtl"])
    # 到整数坐标的垂距至多 0.5 mm，线宽 1.2 mm 覆盖该行全部焊盘中心。
    com("add_line", attributes="no", xs=start[0], ys=start[1], xe=end[0], ye=end[1],
        symbol="r1200", polarity="positive")
    return dict(start=start, end=end, pads=len(span))


def hole_counts(rows, number=None):
    holes = Counter()
    for row in rows:
        parts = row.partition(";")[0].split()
        if (len(parts) >= 6 and parts[0] in ("#P", "P") and parts[4] == "P"
                and re.fullmatch(r"r\d+(?:\.\d+)?", parts[3])
                and (number is None or (parts[5].isdecimal() and int(parts[5]) == number))):
            holes[float(parts[1]), float(parts[2]), float(parts[3][1:])] += 1
    return holes


def drill_fixture(c, job, step, op, options):
    require(job == JOB and (step == "edit_drl" or (op == "dr_read" and step == "pnl")),
            "钻孔夹具越界")
    entity = f"{job}/{step}/f01"
    rows = h.features(c, entity)
    if op == "dr_read":
        tools = c.do_info(f"-t layer -e {entity} -d TOOL", units="mm")
        require("gTOOLnum" in tools, "缺少 f01 刀具表")
        return dict(rows=rows, tools=tools)
    x, y = safe_origin(c, job, step)
    if op == "dr_origin":
        return x, y
    require(op in ("dr_dup", "dr_slot", "dr_pair"), "未知钻孔操作")
    with c.isolated_layer_scope("f01", work_layer="f01"):
        if op == "dr_slot":
            return seed_slot(c, entity, rows, x, y)
        if op == "dr_dup":
            points = list({p[:2]: p for p in hole_counts(rows)}.values())[:3]
            require(len(points) == 3, "不足三个圆孔")
        else:
            tools = local_tools(c, entity)
            points = [(x, y, 420), (round(x + 0.620, 6), y, 420)]
        for px, py, diameter in points:
            symbol = "r" + str(diameter).removesuffix(".0")
            c.checked_com("add_pad", x=px, y=py, symbol=symbol, polarity="positive",
                          attributes="no", angle=0, mirror="no", nx=1, ny=1, dx=0, dy=0, xscale=1, yscale=1)
        if op == "dr_pair":
            number = register_tool(c, entity, tools, "hole", 420)
    fresh = h.features(c, entity)
    require(hole_counts(fresh) == hole_counts(rows) + Counter(points), "造孔后坐标或孔径不符")
    if op == "dr_pair":
        require(hole_counts(fresh, number) == Counter(points), f"埋雷孔未归入新刀 T{number}")
        return number


def local_tools(c, entity):
    from xytd_cam.modules.drill.table import read_tool_rows

    require(entity == f"{JOB}/edit_drl/f01", "建刀仅限本轮钻孔副本 f01")
    return read_tool_rows(c, *entity.split("/"), fractional=True)


def added_tool(original, actual, shape, diameter):
    def signature(row):
        tool = row.tool
        return tool.shape, tool.finish_size_um, tool.drill_size_um, row.count

    def verify(condition, reason):
        if not condition:
            raise AssertionError(f"{reason}，actual={actual!r}，original={original!r}")

    previous = {row.tool.number: signature(row) for row in original}
    current = {row.tool.number: signature(row) for row in actual}
    verify(len(previous) == len(original) and len(current) == len(actual) == len(original) + 1,
           "刀号重复或新增刀具数量不符")
    # 同号同规格的原刀优先配对。E105 重新编号时，按四项回读值及重数核对剩余刀具。
    stable = {n for n, fields in previous.items() if current.get(n) == fields}
    missing = Counter(fields for n, fields in previous.items() if n not in stable)
    unmatched = {n: fields for n, fields in current.items() if n not in stable}
    delta = Counter(unmatched.values())
    verify(not missing - delta, "原刀刀型、成品径、钻径或加工数发生变化")
    extra = delta - missing
    candidates = [n for n, fields in unmatched.items() if fields in extra]
    verify(len(candidates) == 1, "无法唯一确认新增刀号")
    number = candidates[0]
    got_shape, got_finish, got_drill, got_count = current[number]
    expected_count = 1 if shape == "slot" else 2
    verify(number > 0 and (got_shape, got_drill, got_count) == (shape, diameter, expected_count)
           and got_finish in (0, diameter),
           f"新刀 T{number} 属性或加工数异常，预期 ({shape}, 0|{diameter}, {diameter}, {expected_count})")
    return number


def register_tool(c, entity, tools, shape, diameter):
    from xytd_cam.modules.drill.table import _add_params
    from xytd_cam.modules.drl.basics import TOOLS_TAB_TYPE_PARAM

    # 造孔前保存本层完整刀表，避免将新增图元的临时 T0 当作正式刀号。
    require(entity == f"{JOB}/edit_drl/f01" and shape in ("slot", "hole"), "建刀目标无效")
    number = max((row.tool.number for row in tools), default=0) + 1
    params = [_add_params(row, row.tool) for row in tools]
    new = dict(num=number, shape=shape, type=TOOLS_TAB_TYPE_PARAM["plated"],
               finish_size=diameter, drill_size=diameter, min_tol=0, max_tol=0)
    c.checked_com("tools_tab_reset")
    for item in (*params, new):
        c.checked_com("tools_tab_add", **item)
    c.checked_com("tools_set", layer="f01", thickness=0, slots="yes", user_params="")
    return added_tool(tools, local_tools(c, entity), shape, diameter)


def seed_slot(c, entity, rows, x, y):
    tools = local_tools(c, entity)
    used = {r.tool.drill_size_um for r in tools}
    diameter = next(d for d in range(680, 2001, 10) if not used.intersection((d, d + 2)))
    c.checked_com("add_line", xs=x, ys=y, xe=x+3, ye=y, symbol=f"r{diameter}",
                  polarity="positive", attributes="no")
    number = register_tool(c, entity, tools, "slot", diameter)
    fresh = h.features(c, entity)
    require(len(fresh) == len(rows) + 1, "新槽图元增量不符")
    matches = []
    for row in fresh:
        fields = row.partition(";")[0].split()
        if (len(fields) == 8 and fields[0] in ("#L", "L") and fields[5:7] == [f"r{diameter}", "P"]
                and tuple(map(float, fields[1:5])) == (x, y, x+3, y)):
            matches.append(fields[7])
    require(len(matches) == 1 and matches[0].isdecimal() and int(matches[0]) == number,
            f"新槽未关联预期的本层槽刀 T{number}，实际 {matches}")
    return number


def safe_origin(c, job, step):
    profile = h.bounds(c, f"{job}/{step}")
    drill = h.bounds(c, f"{job}/{step}/f01", layer=True)
    return math.ceil(max(profile[2], drill[2])) + 15, math.floor(profile[1]) + 5


def verify_tail(before, after, expected):
    old, new = Counter(before), Counter(after)
    require(not old - new and expected, "尾孔写入丢失原图元或无计划")
    delta = new - old
    for row in delta:
        body, _, attrs = row.partition(";")
        fields = body.split()
        require(len(fields) in (6, 8) and fields[5].isdecimal(), "尾孔图元不完整")
        require(not re.search("['\"]", attrs)
                and re.findall(r"(?:^|[,;\s])\.drill_first_last(?:=([^,;\s]*))?(?=$|[,;\s])", attrs) == ["last"],
                f"尾孔属性错误 {row}")
    require(delta.total() == len(expected) and hole_counts(delta.elements()) == Counter(expected),
            "新增孔数、坐标或刀径与尾孔计划不一致")


def display(c, layers):
    com = c.checked_com
    com("affected_layer", affected="no", mode="all")
    com("clear_layers")
    for i, layer in enumerate(layers, 1):
        com("display_layer", name=layer, display="yes", number=i)
    com("work_layer", name=layers[0])
    com("affected_layer", affected="yes", mode="single", name=layers[0])


def select_box(c, layer, box):
    com = c.checked_com
    com("sel_clear_feat")
    display(c, [layer])
    com("filter_reset", filter_name="popup")
    com("filter_area_strt")
    for x, y in (box[:2], box[2:]):
        com("filter_area_xy", x=x, y=y)
    com("filter_area_end", layer="", filter_name="popup", operation="select",
        area_type="rectangle", inside_area="yes", intersect_area="no")
    count = int(com("get_select_count"))
    require(count > 0 and com("get_work_layer").strip() == layer, f"{layer} 框选失败 {count}")
    return count


def draw_surface(c, layer, x=0, y=0):
    from xytd_cam.modules.copper.common import CONTOURIZE

    com = c.checked_com

    def square(cx, cy, symbol, polarity="positive"):
        com("add_pad", x=cx, y=cy, symbol=symbol, polarity=polarity, attributes="no",
            angle=0, mirror="no", nx=1, ny=1, dx=0, dy=0, xscale=1, yscale=1)

    if layer == MESH:
        square(10, 10, "s20000")
        square(10, 10, "s6000", "negative")
        square(40, 5, "s10000")
        com("sel_clear_feat")
    else:
        require(layer == "gtl", "面铜造样越界")
        square(x+5, y+5, "s10000")
        count = select_box(c, layer, [x-1, y-1, x+11, y+11])
        require(count == 1, f"补铜区域应仅选中新焊盘，实际 {count}")
    com("sel_contourize", **CONTOURIZE)


def line(c, a, b):
    c.checked_com("add_line", attributes="no", xs=a[0], ys=a[1], xe=b[0], ye=b[1],
                  symbol="r100", polarity="positive")


def seed(c, job, step, op):
    base = f"{job}/{step}"
    if op in ("mesh", "rect"):
        layer = MESH if op == "mesh" else AUX
        require(layer not in {m.name for m in c.list_layers(job, fresh=True)}, "辅助层冲突")
        c.checked_com("create_layer", layer=layer, ins_layer="", type="signal", context="misc", polarity="positive")
        display(c, [layer])
        if op == "mesh":
            draw_surface(c, layer)
            line(c, (35, 12), (45, 12))
            return
        x, y, u, v = h.bounds(c, base)
        require(u-x > 5 and v-y > 9, "Profile 不足以构造拉边矩形")
        points = [(x+4, y+4), (u-0.4, y+4), (u-0.4, v-4), (x+4, v-4)]
        for a, b in zip(points, points[1:] + points[:1]):
            line(c, a, b)
        return [x, y, u, v]
    layer = "gtl" if op == "surface" else "gto"
    display(c, [layer])
    entity = f"{base}/{layer}"
    rows = h.features(c, entity)
    if op == "surface" and h.feature_stats(rows).get("copper"):
        return
    _, y, x, _ = h.bounds(c, base)
    x, y = max(x, h.bounds(c, entity, layer=True)[2] if rows else x) + 15, y + 5
    if op == "surface":
        draw_surface(c, layer, x, y)
        return
    require(rows, "缺少原丝印对照")
    for i, angle in enumerate((0, 90, 45)):
        c.checked_com("add_text", attributes="no", type="string", x=x+10*i, y=y, text="AB",
                      x_size=0.9, y_size=1.2, w_factor=1, polarity="positive", angle=angle,
                      mirror="no", fontname="simple", ver=1)
    return [x-4, y-6, x+26, y+6]


def extent(points):
    xs, ys = zip(*points)
    return [min(xs), min(ys), max(xs), max(ys)]


def rectangle(rows):
    edges = []
    for row in rows:
        fields = row.partition(";")[0].split()
        require(fields[0] == "#L" and fields[5:7] == ["r100", "P"], f"非 r100 正线 {row}")
        x, y, u, v = map(float, fields[1:5])
        edges.append(frozenset(((x, y), (u, v))))
    require(len(edges) == 4, "矩形边数异常")
    box = extent(set().union(*edges))
    x, y, u, v = box
    corners = [(x, y), (x, v), (u, v), (u, y)]
    require(x < u and y < v and set(edges) == {
        frozenset((a, b)) for a, b in zip(corners, corners[1:] + corners[:1])
    }, "矩形未闭合或存在重复边")
    return box


def mesh_blocks(rows):
    """#OE 只结束一条轮廓，下一图元或文件结束也能结束面铜。"""
    block = []
    for row in rows:
        tag = row.partition(";")[0].split()[0]
        if tag in ("#OB", "#OS", "#OC", "#OE"):
            require(block, f"轮廓缺少面铜起始行 {row}")
            block.append(row)
            continue
        if tag == "#SE":
            require(block, "孤立的面铜结束行")
            block.append(row)
        if block:
            yield block
            block = []
        if tag == "#S":
            block = [row]
        elif tag != "#SE":
            yield [row]
    if block:
        yield block


def surface_shapes(block):
    shapes, contour = [], []
    for row in block[1:]:
        f = row.partition(";")[0].split()
        if f[0] == "#OB":
            require(not contour and f[3] in ("I", "H"), "面铜轮廓起点异常")
            kind = f[3]
            contour = [tuple(map(float, f[1:3]))]
        elif f[0] in ("#OS", "#OC"):
            require(contour, "轮廓缺少起点")
            contour.append(tuple(map(float, f[1:3])))
        elif f[0] == "#OE":
            require(len(contour) >= 2, "空轮廓")
            shapes.append((kind, extent(contour)))
            contour = []
    require(not contour and shapes and shapes[0][0] == "I", "缺少铜岛或轮廓未闭合")
    return shapes


def mesh_stats(rows):
    inside, outside, islands, holes = [], [], [], []
    for block in mesh_blocks(rows):
        f = block[0].partition(";")[0].split()
        if f[0] == "#S":
            require(f[1] == "P", "异常面铜")
            shapes = surface_shapes(block)
            left, right = min(b[0] for _, b in shapes), max(b[2] for _, b in shapes)
            if right <= 21:
                for kind, box in shapes:
                    (islands if kind == "I" else holes).append(box)
        else:
            require(f[0] in ("#L", "#P", "#A", "#T"), f"未知网格图元 {block[0]}")
            left = right = float(f[1])
            if f[0] in ("#L", "#A"):
                left, right = sorted((left, float(f[3])))
            require(f[0] != "#L" or f[6] == "P", f"异常网格线 {block[0]}")
        require(left >= 34 or (-1 <= left and right <= 21), "图元越过选区")
        (outside if left >= 34 else inside).extend(block)
    stats = h.feature_stats(inside)
    return dict(outside=h.feature_stats(outside), lines=stats.get("#L", 0),
                diagonal=stats.get("45", 0) + stats.get("135", 0), surfaces=stats.get("copper", 0),
                outer=islands[0] if len(islands) == 1 else None, holes=holes)


def check_chars(before, after, box):
    x, y, u, v = box
    original, groups = [], [[], [], []]
    strokes = [0, 0, 0]
    for row in before:
        f = row.split()
        is_text = f[0] == "#T" or (f[0] == "#P" and len(f) > 3 and f[3] == "text")
        if is_text and x <= float(f[1]) <= u and y <= float(f[2]) <= v:
            original.append(row)
    require(len(original) == 3, "未生成三个文字")
    retained = Counter(before) - Counter(original)
    actual = Counter(after)
    require(not actual.keys() & set(original), "cover 后仍有原文字")
    require(retained and not retained - actual, "选区外丝印丢失")
    for row, count in (actual - retained).items():
        f = row.partition(";")[0].split()
        pos = {"#P": 3, "#L": 5, "#A": 7}.get(f[0])
        require(count == 1 and pos and f[pos:pos+2] == ["r120", "P"], f"非正极性 r120 笔画 {row}")
        points = [tuple(map(float, f[j:j+2])) for j in ((1,) if f[0] == "#P" else (1, 3))]
        require(all(math.isfinite(z) for point in points for z in point), "笔画坐标异常")
        i = round((points[0][0]-x-4)/10)
        require(0 <= i < 3 and all(x <= a <= u and abs(a-x-4-10*i) < 4 and y <= b <= v
                                   for a, b in points), "笔画越界或跨组")
        groups[i].extend(points)
        strokes[i] += 1
    for n, group in zip(strokes, groups):
        require(n >= 2, "字符笔画不足")
        a, b, r, t = extent(group)
        require(0.3 <= min(r-a, t-b) and max(r-a, t-b) <= 3.5, "字符轮廓异常")
    return strokes


def switch_group(c, job, step, group):
    require(isinstance(group, str) and re.fullmatch(r"[0-9]+", group), "编辑组号无效")
    status, answer = c.aux("set_group", group=group)
    require(status == "0", f"切换编辑组失败 {status} {answer}")
    require(c.get_active_context(live=True) == (job, step), "活动编辑页错位")


def dispatch(c, folder, op, job, step, sid, options, state):
    if op == "jobs":
        return h.job_action(c, op, job, sid, options, folder)
    require(job in (JOB, EXP, NEG), "工单越界")
    if op == "create":
        require(not options.get("source") and Path(options["archive"]) == SAMPLE, "非指定样本")
        options = dict(source=None, archive=SAMPLE)
    elif op != "exists":
        require((folder / f"{job}.created").read_text(encoding="ascii") == sid, "仅能操作本轮工单")
    if op in {"exists", "create", "open", "close", "delete"}:
        if job == EXP and op == "close":
            status, answer = c.com("check_inout", mode="test", type="job", job=job)
            require(status == "0", f"工单检出状态查询失败 {status} {answer}")
            if answer.strip().lower().startswith("yes"):
                c.checked_com("check_inout", mode="in", type="job", job=job)
        result = h.job_action(c, op, job, sid, options, folder)
        if job == EXP and op == "open":
            c.checked_com("check_inout", mode="out", type="job", job=job)
        return result
    if op == "matrix":
        if options.get("detailed"):
            return [(m.name, m.context, m.layer_type, m.side)
                    for m in c.list_layers(job, fresh=True, strict_metadata=True)]
        return [m.name for m in c.list_layers(job, fresh=True)]
    steps = c.list_steps(job, fresh=True)
    if op == "copy_step":
        require((step in LAYERS if job == JOB else step == "orig_ref")
                and "edit" in steps and step not in steps, "Step 副本冲突或越界")
        c.checked_com("copy_entity", type="step", source_job=job, source_name="edit",
                      dest_database="", dest_job=job, dest_name=step)
        require(step in c.list_steps(job, fresh=True), "Step 复制失败")
        return
    require(step in steps, f"缺少 {job}/{step}")
    if "group" in options:
        switch_group(c, job, step, options["group"])
        state["page"] = True
    else:
        require(op not in ("select", "mesh", "rect", "texts", "units"), "缺少编辑组号")
        h.open_page(c, job, step, state)
    if op == "activate":
        return
    if op == "close_page":
        return h.close_page(c, state)
    if op == "display":
        display(c, options["layers"])
        c.checked_com("zoom_home")
        return
    if op == "units":
        return c.get_units(fresh=True)
    if op == "read":
        return h.features(c, f"{job}/{step}/{options['layer']}")
    with c.metric_units():
        if op == "short" and (job, step) == (NEG, "edit") and "orig_ref" in steps:
            return seed_short(c, job, step)
        if op.startswith("dr_"):
            return drill_fixture(c, job, step, op, options)
        require(job == JOB and step in LAYERS, "造样越界")
        if op == "remove":
            layer = options["layer"]
            require(layer in LAYERS[step], "禁止删除非本阶段测试层")
            c.checked_com("delete_layer", layer=layer)
            return
        if op == "select":
            layer = options["layer"]
            require(layer in ({"edit_cu": (MESH,), "edit_art": (AUX, "gto")}.get(step, ())), "框选越界")
            count = select_box(c, layer, options["box"])
        else:
            require(op in {"edit_cu": ("mesh", "surface"), "edit_art": ("rect", "texts")}.get(step, ()),
                    f"不支持的造样操作 {op}")
            return seed(c, job, step, op)
    return dict(count=count, units=c.get_units(fresh=True))


def guest_fixture(request, response):
    require(HERE == PAYLOAD and os.environ.get("USERNAME", "").lower() == "s01lab", "禁止宿主执行")
    # Genesis 进程可在来宾代理设置 XYTD_OUT_DIR 前启动，管道脚本只依赖请求参数。
    folder = request.parent.resolve()
    require(folder.name == "fixture" and response.parent.resolve() == folder and not response.exists()
            and re.fullmatch(r"[0-9a-f]{32}_in\.json", request.name)
            and response.name == request.name.replace("_in.", "_out."), "回执路径无效")
    state, notes = {}, []
    try:
        from xytd_cam.core.genesis_client import GenesisClient

        c = GenesisClient()
        try:
            with c.command_scope(notes):
                value = dispatch(c, folder, state=state, **json.loads(request.read_text(encoding="utf8")))
        finally:
            c.close()
        require(not notes, notes)
        result = dict(ok=True, value=value)
    except Exception:
        result = dict(ok=False, error=traceback.format_exc(), notes=notes)
    h.write_json(response, {**state, **result})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--guest-fixture", nargs=2, type=Path, required=True)
    guest_fixture(*parser.parse_args().guest_fixture)
