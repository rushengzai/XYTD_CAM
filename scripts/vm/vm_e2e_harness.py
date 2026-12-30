"""断网 VM 通用夹具。主控只派发冻结 Runner，管道子进程负责造样和独立回读。"""
from __future__ import annotations

import argparse
from collections import Counter
from itertools import combinations
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import time
import traceback
from uuid import uuid4

HERE = Path(__file__).resolve().parent
ROOT = HERE if (HERE / "src").is_dir() else HERE.parent
PAYLOAD = Path("C:/xytd_run/current/payload")
SHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
CAPTURE = r"C:\xytd_run\_agent\capture_screen.ps1"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def stage_payload(root, dest, mb, mb4):
    root, dest = root.resolve(), dest.resolve()
    require(not dest.is_relative_to(root), "载荷必须放在仓库外")
    require(not dest.exists() or not any(dest.iterdir()), "载荷目录须为空")
    suite = root / "dist/XYTD_CAM_Suite"
    scripts = ["vm_e2e_harness.py", "vm_e2e_batch1.py"]
    for file in (mb, mb4, suite / "XYTD_Runner.exe", *(root / "scripts/vm" / s for s in scripts)):
        require(file.is_file() and file.stat().st_size, f"载荷源文件缺失或为空 {file}")
    (dest / "templates").mkdir(parents=True)
    shutil.copytree(suite, dest / suite.name)
    shutil.copytree(root / "src", dest / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in scripts:
        shutil.copy2(root / "scripts/vm" / name, dest / name)
    for src, name in ((mb, "mb.tgz"), (mb4, "mb+4.tgz")):
        shutil.copy2(src, dest / "templates" / name)
    for name, cmd in {
        "runner": f"{PAYLOAD.as_posix()}/XYTD_CAM_Suite/XYTD_Runner.exe",
        "fixture": f"C:/xytd_py312/python.exe {PAYLOAD.as_posix()}/vm_e2e_harness.py --guest-fixture",
    }.items():
        (dest / f"{name}_entry.csh").write_bytes(f"#!/bin/csh -f\n{cmd} $argv\n".encode("ascii"))


def near(actual, expected, tolerance=0.02):
    if isinstance(expected, (tuple, list)):
        require(isinstance(actual, (tuple, list)) and len(actual) == len(expected),
                f"坐标数量不符 {actual!r} / {expected!r}")
        for a, b in zip(actual, expected):
            near(a, b, tolerance)
    else:
        require(abs(actual - expected) < tolerance, f"{actual} 与 {expected} 偏差达到 {tolerance} mm")


def relative_distances(points):
    return [math.dist(a, b) for a, b in combinations(points, 2)]


def compare_steps(a, b):
    for key in ("profile", "layers", "hist"):
        require(a[key] and a[key] == b[key], f"副本 {key} 不一致 {a[key]} / {b[key]}")
    require(set(a["layers"]) == set(a["hist"]), "逐层统计不全")


def report_ok(records):
    return bool(records) and all(item.get("ok") is True for item in records)


def validate_dxf(path, smt=False, *, output_layers=()):
    require(path.is_file() and path.stat().st_size, f"DXF 缺失或为空 {path}")
    lines = [s.strip().decode("latin1") for s in path.read_bytes().splitlines()]
    require(len(lines) % 2 == 0 and lines[-2:] == ["0", "EOF"], "DXF 尾部或组码不完整")
    section, table, declared, layers = "", "", set(), set()
    kind, data = "", {}
    for code, value in zip(lines[::2], lines[1::2]):
        require(code.isdigit(), f"DXF 组码无效 {code!r}")
        if code != "0":
            data[code] = value
            continue
        if kind == "SECTION":
            require(not section, "DXF 段未闭合")
            section = data["2"].upper()
        elif kind == "ENDSEC":
            require(section and not table, "DXF 分段或表未闭合")
            section = ""
        elif section == "TABLES" and kind == "TABLE":
            table = data["2"].upper()
        elif kind == "ENDTAB":
            table = ""
        elif section == "TABLES" and table == "LAYER" and kind == "LAYER":
            declared.add(data["2"].lower())
        elif section == "ENTITIES" and kind in {
                "LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "VERTEX", "SPLINE",
                "SOLID", "TRACE", "INSERT", "ELLIPSE", "HATCH", "POINT"}:
            keys = ("10", "20", "11", "21") if kind == "LINE" else ("10", "20")
            if all(k in data and math.isfinite(float(data[k])) for k in keys):
                if kind != "LINE" or any(float(data[k]) != float(data[v]) for k, v in (("10", "11"), ("20", "21"))):
                    layers.add(data.get("8", "0").lower())
        kind, data = value.upper(), {}
    require(layers and not section, f"缺少有效 ENTITIES {path}")
    if smt:
        from xytd_cam.modules.makedwg.rules import smt_output_layers

        expected = {name.casefold() for name in (output_layers or smt_output_layers("edit"))}
        missing = expected - (layers & declared)
        require(not missing, f"贴片图缺少图层声明或实体 {sorted(missing)}，已有 {sorted(layers)}")
    return layers


def collect_logs(source, dest, since):
    dest.mkdir(parents=True, exist_ok=True)
    files = [f for f in source.glob("log-genflex*") if f.is_file()]
    require(files, "没有 Genesis 原生日志")
    changed = [f for f in files if f.stat().st_mtime >= since]
    for file in changed or [max(files, key=lambda f: f.stat().st_mtime)]:
        shutil.copy2(file, dest / file.name)


def capture_screen(out_png):
    time.sleep(0.8)
    subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", CAPTURE,
                    "-OutPath", str(out_png)], check=True, timeout=40)
    with out_png.open("rb") as stream:
        header = stream.read(24)
    width, height = struct.unpack(">II", header[16:]) if len(header) == 24 else (0, 0)
    require(header.startswith(b"\x89PNG\r\n\x1a\n") and width >= 800 and height >= 600,
            f"原生 PNG 尺寸异常 {width}x{height} {out_png}")


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str, allow_nan=False), encoding="utf8")


def _nudge_editor_home(instance):
    import ctypes as ct
    from ctypes import wintypes as wt
    from xytd_cam.core.genesis_session import editor_windows

    require(HERE == PAYLOAD and os.getenv("USERNAME", "").lower() == "s01lab" and instance.windows_session == 1,
            "仅允许来宾 S01Lab Session 1 发送 Home")
    windows = editor_windows(instance)
    visible = sorted(windows.editors - windows.iconic) if windows else []
    require(visible, "没有可用的非最小化 Graphic Editor")
    user = ct.WinDLL("user32")
    user.GetForegroundWindow.argtypes = ()
    user.GetForegroundWindow.restype = wt.HWND
    user.SetForegroundWindow.argtypes = (wt.HWND,)
    user.SetForegroundWindow.restype = wt.BOOL
    user.keybd_event.argtypes = (wt.BYTE, wt.BYTE, wt.DWORD, ct.c_size_t)
    user.keybd_event.restype = None
    active = user.GetForegroundWindow()
    hwnd = active if active in visible else visible[-1]
    user.SetForegroundWindow(hwnd)
    require(user.GetForegroundWindow() == hwnd, "Graphic Editor 未取得前台，取消 Home")
    user.keybd_event(0x24, 0x47, 1, 0)  # 扩展 Home 键
    user.keybd_event(0x24, 0x47, 3, 0)  # EXTENDEDKEY | KEYUP


class VM:
    def __init__(self, out):
        self.out = out
        self.records, self.created_jobs, self.opened = [], [], []
        self.golden = {}
        self.start = time.time()
        self.scratch = out / "fixture"
        self.gateway = None
        self.pages = []

    def check(self, condition, name, detail=None):
        self.records.append(dict(ok=bool(condition), name=name, detail=detail))
        require(condition, f"{name} {detail}")

    def attempt(self, name, func, *args, **kwargs):
        start = time.monotonic()
        record = dict(name=name, ok=False, assertions=[])
        parent = self.records
        parent.append(record)
        self.records = record["assertions"]
        try:
            func(*args, **kwargs)
            record["ok"] = not self.records or report_ok(self.records)
        except Exception as exc:
            record.update(error=str(exc), traceback=traceback.format_exc())
        finally:
            record["seconds"] = round(time.monotonic() - start, 3)
            self.records = parent
        return record["ok"]

    def connect(self):
        from xytd_cam.core.gateway_client import GatewayClient
        from xytd_cam.core.rpc_bridge import GenesisRpcBridge

        require(HERE == PAYLOAD and Path(os.environ["XYTD_PAYLOAD_DIR"]).resolve() == PAYLOAD
                and os.environ.get("USERNAME", "").lower() == "s01lab", "仅允许指定来宾载荷及 S01Lab")
        require(not os.getenv("XYTD_DEV_SRC", "").strip(), "禁止开发源码替换冻结 Runner")
        self.scratch.mkdir()
        gateway = GatewayClient()
        self.instance = gateway.unique_instance()
        gateway.bind_job_instance(self.instance, fresh=True)
        self.bridge = GenesisRpcBridge(gateway=gateway, runner_finder=lambda: PAYLOAD / "runner_entry.csh",
                                       rpc_dir=self.out / "rpc", query_timeout=180, action_timeout=900)
        self.gateway = gateway
        self.check(self.fixture("jobs") == [], "开始前无打开工单", self.instance.session)

    def fixture(self, op, job="", step="", **options):
        if op == "dirty" and (job, step) == ("e2e_2s_b1", "orig") and (job, "edit") in self.pages:
            self.fixture("close_page", job, "edit")
        self.gateway.bind_job_instance(self.instance, fresh=False)
        stamp = uuid4().hex
        req, res = (self.scratch / f"{stamp}_{tag}.json" for tag in ("in", "out"))
        write_json(req, dict(op=op, job=job, step=step, sid=self.instance.session, options=options))
        code, text = self.gateway.run_script((PAYLOAD / "fixture_entry.csh").as_posix(),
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

    def service(self, tool, job, step):
        from xytd_cam.core.rpc_bridge import create_rpc_service

        if tool in {"delete_plus_layers", "line_check"}:
            self.bind_editor(job, step)
        else:
            self.fixture("activate", job, step)
        service = create_rpc_service(tool, self.bridge)
        service._lock_target(job, step)
        return service

    def bind_editor(self, job, step):
        from xytd_cam.core.genesis_log import read_instance_log
        from xytd_cam.core.genesis_session import resolve_context

        rpc_dir = self.out / "rpc"
        rpc_dir.mkdir(parents=True, exist_ok=True)
        live = resolve_context(self.gateway, rpc_dir, allow_display=False)
        if live.group_for(job, step):
            return
        command = f"COM open_entity,job={job},type=step,name={step},iconic=no"
        self.gateway.bind_job_instance(self.instance, fresh=False)
        reply = self.gateway._run(self.instance.session, command, timeout=20)
        require(not reply.returncode and not reply.stderr.strip() and reply.stdout.splitlines()[:1] == ["0"],
                f"编辑组绑定失败 {command} {reply}")
        if (job, step) not in self.pages:
            self.pages.append((job, step))
        time.sleep(1.0)
        live = resolve_context(self.gateway, rpc_dir, allow_display=False)
        if live.group_for(job, step):
            return
        # Runner 已打开的页面可能只有脚本组，真实图面交互后再等原生日志确认。
        _nudge_editor_home(self.instance)
        for delay in (1.0, 0.8, 0.8):
            time.sleep(delay)
            live = resolve_context(self.gateway, rpc_dir, allow_display=False)
            if live.group_for(job, step):
                return
        tail = "\n".join(read_instance_log(self.instance).splitlines()[-60:])
        require(False, f"等待编辑组就绪超时 {job}/{step} source={live.source} groups={live.groups}\n{tail}")

    def shot(self, name, job, step, layers):
        self.fixture("display", job, step, layers=layers)
        capture_screen(self.out / name)
        self.check(True, "截图", name)

    def prepare(self, job, archive=None, source=None):
        exists = self.fixture("exists", job)
        if exists:
            require(job in {"mb", "mb+4"}, f"拒绝覆盖既有工单 {job}")
        else:
            if archive:
                require(archive.is_file(), f"未找到样本 {archive}")
            try:
                self.fixture("create", job, archive=archive, source=source)
            finally:
                if (self.scratch / f"{job}.created").exists():
                    self.created_jobs.append(job)
                    self.opened.append(job)
            self.check(self.fixture("exists", job), "工单已创建", job)
        if job not in self.opened:
            self.opened.append(job)
        self.fixture("open", job)

    def finish(self):
        for job, step in reversed(tuple(self.pages)):
            self.attempt(f"关闭编辑页 {job}/{step}", self.fixture, "close_page", job, step)
        for job in reversed(self.opened):
            self.attempt(f"关闭 {job}", self.fixture, "close", job)
        for job in reversed(self.created_jobs):
            self.attempt(f"清理 {job}", self.fixture, "delete", job)
        if self.gateway:
            self.attempt("复核已打开工单", self.verify_empty)
        self.attempt("保存黄金快照", write_json, self.out / "golden.json", self.golden)
        self.attempt("收集原生日志", collect_logs, Path("C:/tmp"), self.out / "genesis_logs", self.start)
        report = dict(ok=report_ok(self.records), assertions=self.records, created_jobs=self.created_jobs,
                      seconds=round(time.time() - self.start, 3),
                      screenshots=sorted(p.name for p in self.out.glob("*.png")),
                      exports=sorted(str(p.relative_to(self.out)) for p in (self.out / "exports").rglob("*")
                                     if p.is_file()))
        write_json(self.out / "report.json", report)
        return report["ok"]

    def verify_empty(self):
        jobs = self.fixture("jobs")
        self.check(not jobs, "零打开工单", jobs)


def bounds(c, entity, layer=False, *, allow_empty_profile=False):
    kind, field = ("layer", "LIMITS") if layer else ("step", "PROF_LIMITS")
    info = c.do_info(f"-t {kind} -e {entity} -d {field}", units="mm")
    box = [float(info["g" + field + key]) for key in ("xmin", "ymin", "xmax", "ymax")]
    valid = all(map(math.isfinite, box)) and box[2] > box[0] and box[3] > box[1]
    if not valid and allow_empty_profile and not layer:
        return None
    require(valid, f"边界异常 {box}")
    return box


def histogram(c, entity):
    data = c.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
    require(int(data["gFEAT_HISTtotal"]) >= 0, f"无效图元统计 {entity}")
    return data


def features(c, entity, selected=False):
    text = c.do_info_text(f"-t layer -e {entity} -d FEATURES" + (" -o select" if selected else ""), units="mm")
    rows = [re.sub(r"^#\d+\s+", "", line.strip()) for line in text.splitlines() if line.strip()]
    require(rows and rows[0].casefold() == f"### Layer - {entity.split('/')[-1]} features data ###".casefold(),
            f"图元报告层名不符 {entity}")
    return rows[1:]


def feature_stats(rows):
    counts = Counter()
    previous = None
    for row in rows:
        fields = row.partition(";")[0].split()
        counts[fields[0]] += 1
        if fields[0] == "#OB":
            previous = (float(fields[1]), float(fields[2]))
        elif fields[0] in ("#OS", "#OC") and previous is not None:
            point = (float(fields[1]), float(fields[2]))
            if fields[0] == "#OS":
                dx, dy = point[0] - previous[0], point[1] - previous[1]
                if math.hypot(dx, dy) > 0.5 and abs(abs(dx) - abs(dy)) < 0.01 and dx * dy != 0:
                    counts["poly_45" if dx * dy > 0 else "poly_135"] += 1
            # 弧段只更新终点，不把弦当作斜边。
            previous = point
        else:
            previous = None
        if fields[0] == "#L" and fields[6] == "P":
            x, y, r, t = map(float, fields[1:5])
            if abs(abs(r - x) - abs(t - y)) < 0.002 and abs(r - x) > 0.01:
                counts["45" if (r - x) * (t - y) > 0 else "135"] += 1
        if fields[0] == "#S" and fields[1] == "P":
            counts["copper"] += 1
    counts["digest"] = hashlib.sha256("\n".join(rows).encode()).hexdigest()
    return dict(counts)


def snapshot(c, job, step, detailed=False):
    base = f"{job}/{step}"
    layers = c.list_layers(job, strict_metadata=True, fresh=True)
    hist = {m.name: histogram(c, f"{base}/{m.name}") for m in layers}
    profile = bounds(c, base, allow_empty_profile=step == "orig")
    frame = outline(c, base) if profile is None else None
    box = frame["net_box"] if frame else profile
    if frame:
        require(box and not frame["issues"] and box[2] > box[0] and box[3] > box[1],
                f"{base} 无有效 Profile，无法确认闭合净外框 {frame['issues']}")
    result = dict(profile=profile, size=[box[2] - box[0], box[3] - box[1]], layers=list(hist), hist=hist,
                  board=[m.name for m in layers if m.context == "board"],
                  drills=[m.name for m in layers if m.layer_type == "drill" and int(hist[m.name]["gFEAT_HISTtotal"])])
    if detailed:
        result["features"] = {name: feature_stats(features(c, f"{base}/{name}")) for name in hist}
        result["sr"] = c.do_info(f"-t step -e {base} -d SR")
    if step in ("orig", "edit"):
        result["gko"] = frame["box"] if frame else bounds(c, base + "/gko", True)
    return result


def outline(c, base):
    from xytd_cam.modules.origin.geometry import bottom_left, bounds as edge_bounds, outer_profile, read_edges

    rows = features(c, base + "/gko")
    fields = [r.partition(";")[0].split() for r in rows if r.startswith(("#L ", "#A "))]
    edges, issues = outer_profile(read_edges("\n".join(rows)))
    return dict(box=bounds(c, base + "/gko", True), issues=issues, origin=bottom_left(edges) if edges else None,
                net_box=edge_bounds(edges) if edges else None,
                symbols=sorted({f[5 if f[0] == "#L" else 7].lower() for f in fields}),
                digest=feature_stats(rows)["digest"])


def select_all(c, expected):
    c.checked_com("sel_reverse")
    count = int(c.checked_com("get_select_count"))
    require(count == expected and count > 0, f"图元选中数 {count} / {expected}")


def dirty_origin(c, job, step):
    if __package__:
        from .vm_e2e_batch1 import _frame_profile
    else:
        from vm_e2e_batch1 import _frame_profile

    base = f"{job}/{step}"
    com = c.checked_com
    if "edit" in c.list_steps(job, fresh=True):
        com("delete_entity", job=job, type="step", name="edit")
    data = snapshot(c, job, step)
    require("edit" not in c.list_steps(job, fresh=True), "旧 edit 未删除")
    for layer in ("gtl+++", "gbl+++"):
        require(layer not in data["layers"], f"假层已存在 {layer}")
        com("create_layer", layer=layer, ins_layer="", type="signal", context="misc", polarity="positive")
    counts = {k: int(v["gFEAT_HISTtotal"]) for k, v in data["hist"].items()}
    com("filter_reset", filter_name="popup")
    with c.isolated_layer_scope([k for k, v in counts.items() if v], work_layer="gko"):
        select_all(c, sum(counts.values()))
        com("sel_move", dx=17.35, dy=-9.42)
    with c.isolated_layer_scope("gko", work_layer="gko"):
        com("filter_set", filter_name="popup", update_popup="no", feat_types="line;arc")
        try:
            com("filter_area_strt")
            com("filter_area_end", layer="", filter_name="popup", operation="select", area_type="none",
                inside_area="no", intersect_area="no")
            require(int(com("get_select_count")) > 0, "外形无可选线弧")
            com("sel_change_sym", symbol="r5", reset_angle="no")
        finally:
            com("filter_reset", filter_name="popup")
    # E105 项目中没有已验证的清空命令，用故意不匹配的矩形强制重建。
    x, y, r, t = data["profile"] or [0, 0, *data["size"]]
    _frame_profile(c, job, [x, y, max(r + 3, x + 101), max(t + 3, y + 51)])
    result = outline(c, base)
    result["profile"] = bounds(c, base)
    return result


def break_outline(c, base):
    from xytd_cam.modules.origin.geometry import outer_profile, read_edges

    entity = base + "/gko"
    rows = features(c, entity)
    edges, issues = outer_profile(read_edges("\n".join(rows)))
    require(edges and not issues, f"造断框前已异常 {issues}")
    edge = max((e for e in edges if not e.center), key=lambda e: math.dist(e.a, e.b))
    x, y = edge.a
    r, t = edge.b
    with c.isolated_layer_scope("gko", work_layer="gko"):
        c.checked_com("sel_single_feat", operation="select", x=(x + r) / 2, y=(y + t) / 2, tol=0.03, cyclic="no")
        selected = features(c, entity, True)
        require(len(selected) == 1 and selected[0].startswith("#L ") and read_edges(selected[0])[0].normalized() == edge,
                f"选中非目标外框线 {selected}")
        fields = selected[0].partition(";")[0].split()
        line = dict(xs=fields[1], ys=fields[2], xe=fields[3], ye=fields[4], symbol=fields[5],
                    polarity="negative" if fields[6] == "N" else "positive", attributes="no")
        c.checked_com("sel_delete")
    return dict(line=line, broken=outline(c, base))


def border_boxes(profile, sr):
    """优先使用所有 S&R 行的联合包络，只保留与子板相隔至少 0.2 mm 的外带。"""
    x, y, r, t = profile
    columns = []
    for field in ("gSRxmin", "gSRymin", "gSRxmax", "gSRymax"):
        raw = sr.get(field)
        values = raw if isinstance(raw, (list, tuple)) else ([] if raw in (None, "") else [raw])
        columns.append([float(value) for value in values])
    if any(columns):
        require(len({len(col) for col in columns}) == 1, "S&R 包络坐标列不完整")
        require(all(math.isfinite(v) for col in columns for v in col), "S&R 包络坐标非有限数")
        require(all(a < u and b < v for a, b, u, v in zip(*columns)), "S&R 包络尺寸异常")
        left, bottom = min(columns[0]) - 0.2, min(columns[1]) - 0.2
        right, top = max(columns[2]) + 0.2, max(columns[3]) + 0.2
        require(left < r and bottom < t and right > x and top > y, "S&R 包络与 Profile 分离")
    else:
        # 没有包络时限制回退带宽，避免穿过板中心。
        dx, dy = min(8.0, (r - x) / 2), min(8.0, (t - y) / 2)
        left, bottom, right, top = x + dx, y + dy, r - dx, t - dy
    boxes = [(x, y, r, bottom), (x, top, r, t), (x, y, left, t), (right, y, r, t)]
    return [(a, b, u, v) for a, b, u, v in boxes if a < u and b < v]


def strip_border(c, job, step, targets):
    require(step == "set_fb" or step.startswith("pnl_fb_"), f"封边造脏仅限副本 {step}")
    com = c.checked_com
    before = snapshot(c, job, step, True)
    require(before["sr"].get("gSRstep"), "封边副本缺少 S&R")
    require(targets and set(targets) <= before["features"].keys(), "封边目标层缺失")
    boxes = border_boxes(before["profile"], before["sr"])
    stripped = {}
    for layer in targets:
        require(layer in {"gtl", "gbl", *(f"l{i}" for i in range(2, 10))}, f"非法目标层 {layer}")
        with c.isolated_layer_scope(layer, work_layer=layer):
            com("filter_reset", filter_name="popup")
            try:
                com("filter_set", filter_name="popup", update_popup="no", feat_types="surface", polarity="positive")
                for a, b, u, v in boxes:
                    com("filter_area_strt")
                    com("filter_area_xy", x=a, y=b)
                    com("filter_area_xy", x=u, y=v)
                    com("filter_area_end", layer="", filter_name="popup", operation="select",
                        area_type="rectangle", inside_area="yes", intersect_area="yes")
                count = int(com("get_select_count"))
                require(count >= 0, f"{layer} 选中数量异常 {count}")
                stripped[layer] = count
                if count > 0:
                    selected = features(c, f"{job}/{step}/{layer}", True)
                    records = [s.partition(";")[0].split() for s in selected]
                    require(count == sum(row[:2] == ["#S", "P"] for row in records)
                            and all(row and (row[:2] == ["#S", "P"] or row[0] in {"#OB", "#OS", "#OC", "#OE", "#SE"})
                                    for row in records),
                            f"{layer} 外围旧铜选择异常 {count}")
                    com("sel_delete")
            finally:
                com("filter_reset", filter_name="popup")
    after = snapshot(c, job, step, True)
    require(before["sr"] == after["sr"], "造脏改变了 S&R")
    for layer, old in before["features"].items():
        new = after["features"][layer]
        if layer in stripped:
            removed = old.get("copper", 0) - new.get("copper", 0)
            require(removed == stripped[layer], f"{layer} 外围铜减少数量不符")
            require(step == "set_fb" or removed > 0, f"{step}/{layer} 未清除旧封边铜")
            require(all(old.get(k, 0) == new.get(k, 0) for k in ("#P", "#L", "#A", "#T")),
                    f"{layer} 清除旧铜时非面图元数量变化")
        if not stripped.get(layer):
            require(old == new, f"造脏误改 {layer}")
    after["stripped"] = stripped
    return after


def exists(c, job):
    value = c.do_info(f"-t job -e {job} -d EXISTS")["gEXISTS"]
    require(value in ("yes", "no"), f"工单存在性不明 {job} {value}")
    return value == "yes"


def job_action(c, op, job, sid, options, folder):
    from xytd_cam.core.genesis_session import runner_jobs

    com = c.checked_com
    owner = folder / f"{job}.created"
    if op == "jobs":
        return runner_jobs(c, sid)
    if op == "exists":
        return exists(c, job)
    if op == "create":
        require(not owner.exists() and not exists(c, job), f"工单已存在 {job}")
        db = os.getenv("XYTD_GENESIS_DB", "genesis")
        require(re.fullmatch(r"[\w.+-]+", db), "数据库名无效")
        if options["source"]:
            require(job == "e2e_fb_neg" and options["source"] == "e2e_2s_b1", "禁止复制非指定工单")
            com("copy_entity", type="job", source_job="", source_name=options["source"],
                dest_job="", dest_name=job, dest_database=db)
        else:
            path = Path(options["archive"]).as_posix()
            require(not re.search(r"[,\r\n]", path), "样本路径无效")
            com("import_job", db=db, path=path, name=job)
        owner.write_text(sid, encoding="ascii")
    elif op == "open":
        if job not in runner_jobs(c, sid):
            com("open_job", job=job)
        require(job in runner_jobs(c, sid), f"未打开 {job}")
    elif op == "close":
        if job in runner_jobs(c, sid):
            com("close_job", job=job)
        require(job not in runner_jobs(c, sid), f"工单未关闭 {job}")
    elif op == "delete":
        require(owner.read_text(encoding="ascii") == sid and job not in runner_jobs(c, sid), "未确认归属或仍在用")
        com("delete_entity", job="", type="job", name=job)
        require(not exists(c, job), f"删除后工单仍存在 {job}")


def open_page(c, job, step, state):
    group = c.checked_com("open_entity", job=job, type="step", name=step, iconic="no").strip()
    state["page"] = True
    require(re.fullmatch(r"[0-9]+", group), f"无效编辑组 {group}")
    status, answer = c.aux("set_group", group=group)
    require(status == "0", f"切换编辑组失败 {status} {answer}")
    require(c.get_active_context(live=True) == (job, step), f"活动页非 {job}/{step}")
    return group


def close_page(c, state):
    c.checked_com("editor_page_close")
    state["page"] = False


def _rebuild_orig_gko(c, job, step, profile, tmp):
    from xytd_cam.modules.origin.geometry import bounds as edge_bounds, outer_profile, read_edges

    with c.metric_units():
        require(tmp not in {m.name for m in c.list_layers(job, fresh=True)}, f"临时层冲突 {tmp}")
        c.checked_com("profile_to_rout", layer=tmp, width=1)
        try:
            edges = read_edges("\n".join(features(c, f"{job}/{step}/{tmp}")))
            outer, issues = outer_profile(edges)
            require(outer and not issues and len(outer) == len(edges), f"{tmp} 不是单圈闭合外框 {issues}")
            near(edge_bounds(outer), profile)
            c.checked_com("copy_layer", source_job=job, source_step=step, source_layer=tmp,
                          dest="layer_name", dest_layer="gko", mode="replace", invert="no")
        finally:
            c.checked_com("delete_layer", layer=tmp)


def _copy_seed_step(c, job, source, target):
    c.checked_com("copy_entity", type="step", source_job=job, source_name=source,
                  dest_database="", dest_job=job, dest_name=target)
    require(target in c.list_steps(job, fresh=True), f"从 {source} 复制后未找到 {target}")


def seed_clean_orig(c, job, state, original_digest):
    """只读检查 edit，确认天然缺陷预览没有改写外形，再替换本轮副本中的 orig。"""
    steps = c.list_steps(job, fresh=True)
    require("edit" in steps, f"{job} 缺少干净基线 edit，保留 orig")
    original = outline(c, f"{job}/orig")
    require(original["issues"] and original["digest"] == original_digest, "天然脏稿已变化，停止替换 orig")
    # INFO 使用显式实体路径，无须打开 edit 编辑页。
    profile = bounds(c, f"{job}/edit", allow_empty_profile=True)
    require(profile, f"{job}/edit 不能作为基线，保留 orig。PROF_LIMITS={profile}")
    frame = outline(c, f"{job}/edit")
    require(frame["issues"] or frame["net_box"], f"{job}/edit 缺少净外框，保留 orig")
    source = snapshot(c, job, "edit")
    tmp, tmp_step = "e2e_b1_prof", "e2e_orig_tmp"
    seed = "edit"
    if frame["issues"]:
        require(tmp_step not in steps, f"临时 Step 冲突 {tmp_step}，保留 orig")
        require(tmp not in source["layers"], f"临时层冲突 {tmp}，保留 orig")
        seed = tmp_step
    require(c.get_active_context(live=True) == (job, "orig"), "替换前 orig 活动页已变化")
    close_page(c, state)
    if seed == tmp_step:
        _copy_seed_step(c, job, "edit", tmp_step)
        page = {}
        open_page(c, job, tmp_step, page)
        try:
            _rebuild_orig_gko(c, job, tmp_step, profile, tmp)
            frame = outline(c, f"{job}/{tmp_step}")
            require(not frame["issues"], f"临时外框仍有问题 {frame['issues']}")
            near(frame["net_box"], profile)
        finally:
            close_page(c, page)
    # 首次打开新 orig 留给脚本外的 gateway，以下只用显式实体路径回读。
    c.checked_com("delete_entity", job=job, type="step", name="orig")
    steps = c.list_steps(job, fresh=True)
    require("orig" not in steps and "edit" in steps and seed in steps, "删除 orig 后 Step 清单不符，停止复制")
    _copy_seed_step(c, job, seed, "orig")
    if seed == tmp_step:
        c.checked_com("delete_entity", job=job, type="step", name=tmp_step)
        require(tmp_step not in c.list_steps(job, fresh=True), f"临时 Step 未清理 {tmp_step}")
    copied = outline(c, f"{job}/orig")
    require(not copied["issues"] and copied["net_box"] == frame["net_box"], f"重建的 orig/gko 与 {seed} 不符")
    rebuilt = snapshot(c, job, "orig")
    if seed == tmp_step:
        source["hist"]["gko"] = rebuilt["hist"]["gko"]
    compare_steps(source, rebuilt)
    return rebuilt


def _smt_fixture(c, folder, op, job, step, options):
    if __package__:
        from .vm_e2e_batch1 import cleanup_smt, remove_smt_layers, smt_seed_plan
    else:
        from vm_e2e_batch1 import cleanup_smt, remove_smt_layers, smt_seed_plan

    receipt = folder / "seed_smt.json"
    if op == "cleanup_smt":
        return cleanup_smt(c, job, receipt, options["layers"])
    require(not receipt.exists(), "上轮贴片层尚未清理")
    plan = smt_seed_plan(c, job, step)
    created = []
    try:
        for dst, (kind, src) in plan.items():
            c.checked_com("create_layer", layer=dst, ins_layer="", type=kind, context="board", polarity="positive")
            created.append(dst)
            c.checked_com("copy_layer", source_job=job, source_step=step, source_layer=src,
                          dest="layer_name", dest_layer=dst, mode="replace", invert="no")
        write_json(receipt, created)
        return created
    except Exception:
        remove_smt_layers(c, job, created)
        raise


def dispatch(c, folder, op, job, step, sid, options, state):
    if __package__:
        from .vm_e2e_batch1 import align_fixture
    else:
        from vm_e2e_batch1 import align_fixture

    require(op == "jobs" or job in {"e2e_2s_b1", "e2e_4l_b1", "e2e_fb_neg", "mb", "mb+4"}, "工单越界")
    if op in {"jobs", "exists", "create", "open", "close", "delete"}:
        return job_action(c, op, job, sid, options, folder)
    require(job.startswith("e2e_") and (folder / f"{job}.created").read_text(encoding="ascii") == sid,
            "仅能操作本轮工单")
    com = c.checked_com
    steps = c.list_steps(job, fresh=True)
    if op == "copy_step":
        source = options["source"]
        require(source in steps and step not in steps and re.fullmatch(r"(?:set|pnl)_\w+", step), "副本冲突")
        com("copy_entity", type="step", source_job=job, source_name=source, dest_database="",
            dest_job=job, dest_name=step)
        require(step in c.list_steps(job, fresh=True), f"未复制 {step}")
        return
    if op == "close_page" and steps and step not in steps and (job, step) in {
            ("e2e_2s_b1", "orig"), ("e2e_2s_b1", "edit")}:
        # 删除后若夹具回执中断，收尾只认最新的 Step 清单，不再打开已删除的页。
        state["page"] = False
        return
    require(step in steps, f"缺少 {job}/{step}")
    if op in {"seed_smt", "cleanup_smt"}:
        require((job, step) == ("e2e_2s_b1", "edit"), "贴片夹具越界")
        open_page(c, job, step, state)
        return _smt_fixture(c, folder, op, job, step, options)
    group = open_page(c, job, step, state)
    if op == "activate":
        return group
    if op == "close_page":
        close_page(c, state)
        return
    if op == "seed_clean_orig":
        require((job, step) == ("e2e_2s_b1", "orig"), "重建原稿操作越界")
        return seed_clean_orig(c, job, state, options["original_digest"])
    if op == "align":
        return align_fixture(c, job, step, **options)
    if op == "display":
        com("clear_layers")
        for i, layer in enumerate(options["layers"], 1):
            com("display_layer", name=layer, display="yes", number=i)
        com("work_layer", name=options["layers"][0])
        com("zoom_home")
        return
    if op == "snapshot":
        return snapshot(c, job, step, **options)
    if op == "partial" and job == "e2e_fb_neg":
        com("delete_layer", layer="gtl")
        return
    if op == "matrix":
        return [m.name for m in c.list_layers(job, fresh=True)]
    with c.metric_units():
        if op == "strip" and step.startswith(("pnl_fb_", "set_fb")):
            return strip_border(c, job, step, options["targets"])
        require((job, step) == ("e2e_2s_b1", "orig"), "原稿操作越界")
        base = f"{job}/{step}"
        if op == "dirty":
            return dirty_origin(c, job, step)
        if op == "break":
            return break_outline(c, base)
        if op == "repair":
            with c.isolated_layer_scope("gko", work_layer="gko"):
                com("add_line", **options["line"])
        require(op in {"outline", "repair"}, f"未知指令 {op}")
        return outline(c, base)


def guest_fixture(request, response):
    notes = []
    state = {}
    try:
        from xytd_cam.core.genesis_client import GenesisClient

        require(HERE == PAYLOAD and os.environ.get("USERNAME", "").lower() == "s01lab", "禁止在宿主机执行夹具")
        require(request.parent.resolve() == response.parent.resolve() and not response.exists(), "回执路径无效")
        c = GenesisClient()
        try:
            with c.command_scope(notes):
                value = dispatch(c, request.parent, state=state, **json.loads(request.read_text(encoding="utf8")))
        finally:
            c.close()
        require(not notes, notes)
        result = dict(ok=True, value=value)
    except Exception:
        result = dict(ok=False, error=traceback.format_exc(), notes=notes)
    write_json(response, {**state, **result})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--guest-fixture", nargs=2, type=Path, required=True)
    guest_fixture(*parser.parse_args().guest_fixture)
