"""断网 S01Lab 来宾验收。界面交互只使用安装版进程。"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time
import traceback

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import vm_e2e_harness as h

INSTALL = Path("C:/XYTD_CAM")
DOCK = INSTALL / "XYTD_Dock.exe"
RUNNER = INSTALL / "XYTD_Runner.exe"
SETUP = ROOT / "Setup.exe"
GENESIS = Path("C:/genesis")
TWO, FOUR = "e2e_2s_b3", "e2e_4l_b3"
SAMPLES = {TWO: Path("C:/xytd_samples/2s43791a0.tgz"), FOUR: Path("C:/xytd_samples/4p43483a0-s.tgz")}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_identity(username, admin, session):
    h.require(username.casefold() == "s01lab" and admin == 0 and session == 1, "要求 S01Lab 普通令牌、Session 1")


def identity():
    admin = ctypes.windll.shell32.IsUserAnAdmin
    admin.argtypes, admin.restype = [], wintypes.BOOL
    get_session = ctypes.windll.kernel32.ProcessIdToSessionId
    get_session.argtypes, get_session.restype = [wintypes.DWORD, wintypes.LPDWORD], wintypes.BOOL
    get_user = ctypes.windll.advapi32.GetUserNameW
    get_user.argtypes, get_user.restype = [wintypes.LPWSTR, wintypes.LPDWORD], wintypes.BOOL
    user, size, session = ctypes.create_unicode_buffer(257), wintypes.DWORD(257), wintypes.DWORD()
    h.require(get_session(os.getpid(), ctypes.byref(session)) and get_user(user, ctypes.byref(size)), "令牌查询失败")
    result = dict(username=user.value, admin=admin(), session=session.value)
    check_identity(**result)
    return result


def probe_file(path, executable):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create, close = kernel.CreateFileW, kernel.CloseHandle
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
    # GENERIC_READ | FILE_EXECUTE，允许与已加载的映像共享，不启动任意 DLL。
    handle = create(str(path), 0x80000000 | (0x20 if executable else 0), 7, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        error = ctypes.get_last_error()
        raise ctypes.WinError(error, f"{path} {ctypes.FormatError(error)}")
    h.require(close(handle), f"释放句柄失败 {path}")


def check_access(paths, expected, probe=None):
    actual = {}
    for path in paths:
        (probe or probe_file)(path, path.suffix.lower() in {".exe", ".dll", ".pyd"})
        actual[str(path)] = sha256(path)
    wanted = {Path(name): digest.lower() for name, digest in expected.items()}
    h.require(actual and len(wanted) == len(expected) and {Path(p): v for p, v in actual.items()} == wanted,
              "安装文件或 SHA256 清单不符")
    return actual


def check_admin(report):
    for key in ("ok", "empty_rejected", "wrong_rejected", "installed", "upgraded", "backup_verified",
                "uninstalled", "restored", "directory_empty", "reinstalled", "password_removed", "service_removed"):
        h.require(report.get(key) is True, f"管理员阶段缺失或失败 {key}")
    hashes = [report.get(key + "_sha256", "") for key in ("original", "backup", "restored")]
    h.require(all(isinstance(v, str) and re.fullmatch("[0-9a-fA-F]{64}", v) for v in hashes)
              and len({v.lower() for v in hashes}) == 1, "bindings 备份或还原不一致")
    h.require(isinstance(report.get("sha256"), dict) and report["sha256"], "缺少安装文件清单")


def check_version(report):
    config = INSTALL / "install_config.json"
    report["version"] = json.loads(config.read_text(encoding="utf-8-sig"))["version"]
    h.require(report["version"] == "V3.72", "安装版本不符")


def verify_install(out, report):
    path = Path("C:/xytd_run/b3_admin_report.json")
    deadline = time.monotonic() + 180
    while not path.is_file():
        h.require(time.monotonic() < deadline, "等待管理员回执超时")
        time.sleep(1)
    admin = report["admin_report"] = json.loads(path.read_text(encoding="utf-8-sig"))
    check_admin(admin)
    files = [p for p in INSTALL.rglob("*") if p.is_file()]
    config = INSTALL / "install_config.json"
    h.require({config, DOCK, RUNNER}.issubset(files) and any(p.is_relative_to(INSTALL / "_internal") for p in files),
              "缺少安装组件")
    files.extend([GENESIS / "sys/bindings", GENESIS / "sys/scripts/xytd_dock.csh"])
    report["files_checked"] = len(check_access(files, admin["sha256"]))
    check_version(report)
    for option in ("--self-check", "--check-geometry"):
        result = subprocess.run([RUNNER, option], cwd=INSTALL, capture_output=True, timeout=90)
        report[option] = result.returncode
        h.require(result.returncode == 0 and b"OK" in result.stdout.splitlines(), f"Runner {option} 失败")
    installer_preview(out, report, 100)


def dispatch(c, folder, op, job, step, sid, options, state):
    if op == "jobs":
        return h.job_action(c, op, "", sid, {}, folder)
    h.require(job in SAMPLES, "工单越界")
    if op == "create":
        h.require(not options.get("source") and Path(options["archive"]) == SAMPLES[job], "样本越界")
    elif op != "exists":
        h.require((folder / f"{job}.created").read_text(encoding="ascii") == sid, "本轮工单归属不符")
    if op == "close":
        checked = c.checked_com("check_inout", mode="test", type="job", job=job).strip().lower()
        h.require(checked.startswith(("yes", "no")), f"检出状态未知 {checked}")
        if checked.startswith("yes"):
            c.checked_com("check_inout", mode="in", type="job", job=job)
    if op in {"exists", "create", "open", "close", "delete"}:
        return h.job_action(c, op, job, sid, options, folder)
    if op == "checkout" and job == TWO:
        return c.checked_com("check_inout", mode="out", type="job", job=job)
    if op == "matrix":
        return [dict(name=m.name, context=m.context, layer_type=m.layer_type, side=m.side)
                for m in c.list_layers(job, fresh=True, strict_metadata=True)]
    h.require(op in {"activate", "close_page"} and step in {"edit", "pnl"}, "编辑页请求越界")
    group = h.open_page(c, job, step, state)
    if op == "close_page":
        h.close_page(c, state)
    return group


def guest_fixture(request, response):
    folder = request.parent.resolve()
    h.require(folder.name == "fixture" and response.parent.resolve() == folder and not response.exists()
              and re.fullmatch(r"[0-9a-f]{32}_in\.json", request.name)
              and response.name == request.name.replace("_in.", "_out."), "回执路径无效")
    state, notes = {}, []
    try:
        from xytd_cam.core.genesis_client import GenesisClient

        client = GenesisClient()
        try:
            with client.command_scope(notes):
                value = dispatch(client, folder, state=state, **json.loads(request.read_text(encoding="utf8")))
        finally:
            client.close()
        h.require(not notes, notes)
        result = dict(ok=True, value=value)
    except Exception:
        result = dict(ok=False, error=traceback.format_exc(), notes=notes)
    h.write_json(response, {**state, **result})


def verify_tgz(vm, report):
    from xytd_cam.contracts import OutputTgzRequest

    dest = vm.out / "exports"
    dest.mkdir()
    request = OutputTgzRequest(TWO, dest.as_posix(), save_before_export=True)
    vm.prepare(TWO, SAMPLES[TWO])
    service = vm.service("output_tgz", TWO, "edit")
    service.load_context()
    failure = service.run(request)
    report["unchecked"] = dict(ok=failure.ok, message=failure.message)
    h.require(failure.ok is False and "保存工单失败" in failure.message and "112070" in failure.message
              and "当前忙或存在未关闭弹窗" not in failure.message and not list(dest.rglob("*.tgz")), failure.message)
    vm.fixture("checkout", TWO)
    result = service.run(request)
    path = dest / f"{TWO}.tgz"
    h.require(result.ok is True and Path(result.output_file).resolve() == path and
              path.stat().st_size == result.file_size_bytes > 0, result.message)
    with gzip.open(path, "rb") as stream:
        with tarfile.open(fileobj=stream, mode="r:") as archive:
            h.require(any(m.isfile() and m.size for m in archive.getmembers()), "TAR 为空")
            stream.seek(archive.offset)
        padding = 0
        while data := stream.read(65536):
            h.require(not data.strip(b"\0"), "TAR 结束区损坏")
            padding += len(data)
        h.require(padding >= 1024 and padding % 512 == 0, "TAR 结束区不完整")
    report["checked_out"] = dict(ok=True, size=result.file_size_bytes, sha256=sha256(path))


def s01_genesis(out, report):
    vm = h.VM(out)
    report["assertions"] = vm.records

    def verify_closed():
        report["open_jobs"] = vm.fixture("jobs")
        vm.check(report["open_jobs"] == [], "零打开工单", report["open_jobs"])

    try:
        hooks = [GENESIS / "e105/all/scr_start.csh", GENESIS / "sys/hooks/script_start.csh"]
        report["hooks"] = {str(p): sha256(p) for p in hooks}
        vm.connect()
        verify_tgz(vm, report)
        vm.prepare(FOUR, SAMPLES[FOUR])
        for job, step in ((TWO, "edit"), (FOUR, "edit"), (FOUR, "pnl")):
            vm.fixture("activate", job, step)
        matrix = vm.fixture("matrix", FOUR)
        layers = [row["name"] for row in matrix]
        h.require(layers and len(layers) == len(set(layers)), "四层板层表为空或重名")
        report.update(layer_count=len(layers), layers=matrix)
        genesis_ui(out, report, layers)
        h.require(report["hooks"] == {str(p): sha256(p) for p in hooks}, "启动脚本发生变更")
    finally:
        vm.attempt("关闭工作台", close_docks)
        for job, step in reversed(tuple(vm.pages)):
            vm.attempt(f"关闭 {job}/{step}", vm.fixture, "close_page", job, step)
        for job in reversed(vm.created_jobs):
            vm.attempt(f"签入并关闭 {job}", vm.fixture, "close", job)
            vm.attempt(f"删除 {job}", vm.fixture, "delete", job)
        if vm.gateway:
            vm.attempt("复核已打开工单", verify_closed)
        vm.attempt("收集原生日志", h.collect_logs, Path("C:/tmp"), out / "genesis_logs", vm.start)
    h.require(h.report_ok(vm.records), "Genesis 收尾未通过")


def main(argv=None):
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--phase", choices=("verify_install", "s01_genesis", "dpi_check"))
    mode.add_argument("--guest-fixture", nargs=2, type=Path)
    parser.add_argument("--scale", type=int, choices=(125, 150, 200))
    args = parser.parse_args(argv)
    if (args.phase == "dpi_check") != (args.scale is not None):
        parser.error("仅 dpi_check 必须指定 --scale")
    h.require(ROOT == h.PAYLOAD and not os.getenv("XYTD_DEV_SRC", "").strip(), "禁止在非指定来宾环境执行")
    if args.guest_fixture:
        identity()
        guest_fixture(*args.guest_fixture)
        return 0
    out = Path(os.environ["XYTD_OUT_DIR"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    h.require(not (out / "report.json").exists() and not list(out.glob("*.png")), "须使用独立输出目录")
    report = dict(ok=False, phase=args.phase, scale=args.scale or 100)
    try:
        report["identity"] = identity()
        if args.phase != "verify_install":
            check_version(report)
        if args.phase == "verify_install":
            verify_install(out, report)
        elif args.phase == "s01_genesis":
            s01_genesis(out, report)
        else:
            dpi_check(out, report, args.scale)
        report["ok"] = True
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        report["screenshots"] = sorted(p.name for p in out.glob("*.png"))
        h.write_json(out / "report.json", report)
    return 0 if report["ok"] else 1


def check_bounds(rect, work, dpi, expected):
    left, top, right, bottom = rect
    h.require(dpi == expected, f"DPI {dpi} != {expected}")
    h.require(work[0] <= left < right <= work[2] and work[1] <= top < bottom <= work[3],
              f"窗口越界 {rect} / {work}")


W = wintypes
HWND = W.HWND
PTR = ctypes.POINTER
TITLE = "鑫盈通达 CAM 工作台"


def api(name, result, *args, dll="user32"):
    fn = getattr(getattr(ctypes.windll, dll), name)
    fn.argtypes, fn.restype = args, result
    return fn


class Monitor(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("screen", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]


def measure(hwnd, scale, report):
    api("SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE)(-4)
    monitor = api("MonitorFromWindow", W.HANDLE, HWND, W.DWORD)(hwnd, 2)
    info, rect, frame = Monitor(ctypes.sizeof(Monitor)), W.RECT(), W.RECT()
    h.require(api("GetMonitorInfoW", W.BOOL, W.HANDLE, PTR(Monitor))(monitor, info), "rcWork")
    h.require(api("GetWindowRect", W.BOOL, HWND, PTR(W.RECT))(hwnd, rect), "GetWindowRect")
    dwm = api("DwmGetWindowAttribute", W.LONG, HWND, W.DWORD, PTR(W.RECT), W.DWORD, dll="dwmapi")
    hr = dwm(hwnd, 9, frame, ctypes.sizeof(frame))
    dpi = api("GetDpiForWindow", W.UINT, HWND)(hwnd)

    def coords(r):
        return (r.left, r.top, r.right, r.bottom)

    data = dict(hwnd=hwnd, dpi=dpi, work=coords(info.work), rect=coords(rect),
                frame=coords(frame) if hr == 0 else None)
    report.setdefault("windows", []).append(data)
    # Win10 的 GetWindowRect 还包含不可见的缩放边框，优先检查 DWM 可见外框。
    bounds = data["frame"] or data["rect"]
    check_bounds(bounds, data["work"], dpi, scale * 96 // 100)
    return bounds


def wait_for(probe, label, timeout=35):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := probe():
            return result
        time.sleep(.15)
    raise TimeoutError(label)


def windows():
    result = []
    callback = ctypes.WINFUNCTYPE(W.BOOL, HWND, W.LPARAM)
    visible = api("IsWindowVisible", W.BOOL, HWND)
    owner = api("GetWindowThreadProcessId", W.DWORD, HWND, PTR(W.DWORD))
    title = api("GetWindowTextW", ctypes.c_int, HWND, W.LPWSTR, ctypes.c_int)

    @callback
    def collect(hwnd, _):
        pid, buf = W.DWORD(), ctypes.create_unicode_buffer(512)
        if visible(hwnd) and title(hwnd, buf, len(buf)) and owner(hwnd, pid):
            result.append((hwnd, pid.value, buf.value))
        return True

    h.require(api("EnumWindows", W.BOOL, callback, W.LPARAM)(collect, 0), "EnumWindows")
    return result


def window(pid, title):
    return wait_for(lambda: next((hw for hw, p, t in windows() if p == pid and title in t), None), title)


def powershell(script):
    prefix = "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
    return subprocess.check_output([h.SHELL, "-NoProfile", "-NonInteractive", "-Command", prefix + script],
                                   encoding="utf8", timeout=25).strip()


def processes(path):
    result = powershell(f"Get-Process | Where-Object {{$_.ProcessName -eq '{path.stem}' "
                        f"-and $_.Path -eq '{path}'}} | ForEach-Object {{$_.Id}}")
    return {int(pid) for pid in result.split()}


def close_window(hwnd):
    h.require(api("PostMessageW", W.BOOL, HWND, W.UINT, W.WPARAM, W.LPARAM)(hwnd, 16, 0, 0), "WM_CLOSE")


def close_docks():
    pids = processes(DOCK)
    for hw, pid, title in windows():
        if pid in pids and (title == TITLE or "悬浮球" in title):
            close_window(hw)
    if pids:
        time.sleep(1)
        for pid in processes(DOCK) & pids:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], check=True, timeout=15)
        h.require(not processes(DOCK), "工作台残留")


# Windows 自带 UI Automation 读取冻结版 Qt 的可访问名称和屏幕坐标。
_TREE = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;public static class XytdUiaDpi{[DllImport("user32.dll")]public static extern bool SetProcessDPIAware();}'
[void][XytdUiaDpi]::SetProcessDPIAware()
$root=[Windows.Automation.AutomationElement]::FromHandle([IntPtr]$handle)
$items=$root.FindAll([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.Condition]::TrueCondition)
$rows=@(foreach($item in $items){
    $c=$item.Current
    $r=$c.BoundingRectangle
    if(!$c.IsOffscreen -and !$r.IsEmpty -and $r.Width -gt 0 -and $r.Height -gt 0){
        [pscustomobject]@{name=$c.Name; role=$c.ControlType.ProgrammaticName.Split('.')[-1];
        x=[int]($r.X+$r.Width/2); y=[int]($r.Y+$r.Height/2); bottom=[int]$r.Bottom}
    }
})
ConvertTo-Json -InputObject $rows -Compress
"""


def tree(hwnd):
    return json.loads(powershell(f"$handle={hwnd};" + _TREE))


def control(hwnd, name):
    return wait_for(lambda: next((r for r in tree(hwnd) if re.fullmatch(name, r["name"], re.I)), None), name)


def click(row):
    h.require(api("SetCursorPos", W.BOOL, ctypes.c_int, ctypes.c_int)(row["x"], row["y"]), row)
    mouse = api("mouse_event", None, W.DWORD, W.DWORD, W.DWORD, W.DWORD, ctypes.c_size_t)
    for flag in (2, 4):
        mouse(flag, 0, 0, 0, 0)
    time.sleep(.3)


def focus(hwnd):
    api("ShowWindow", W.BOOL, HWND, ctypes.c_int)(hwnd, 9)
    if api("GetForegroundWindow", HWND)() != hwnd:
        keys(18)
    api("SetForegroundWindow", W.BOOL, HWND)(hwnd)
    wait_for(lambda: api("GetForegroundWindow", HWND)() == hwnd, "前台焦点", 4)


class Input(ctypes.Structure):
    # x64 INPUT 的联合体占 32 字节，按指针对齐。
    _fields_ = [("kind", W.DWORD), ("pad", W.DWORD), ("vk", W.WORD), ("scan", W.WORD),
                ("flags", W.DWORD), ("stamp", W.DWORD), ("reserved", ctypes.c_byte * 20)]


def send(*events):
    batch = (Input * len(events))(*events)
    count = api("SendInput", W.UINT, W.UINT, PTR(Input), ctypes.c_int)(len(events), batch, ctypes.sizeof(Input))
    h.require(count == len(events), "SendInput")
    time.sleep(.25)


def type_text(text):
    send(*(Input(1, 0, 0, ord(ch), flag) for ch in text for flag in (4, 6)))


def f10():
    mains = [hw for hw, _, t in windows() if t.startswith("GenFlex ") and "pid:" in t]
    h.require(len(mains) == 1, f"GenFlex 主窗 {mains}")
    focus(mains[0])
    send(Input(1, 0, 0x79, 0x44, 8), Input(1, 0, 0x79, 0x44, 10))


def capture(out, report, name, scale, *handles):
    time.sleep(.6)
    rects = [measure(hw, scale, report) for hw in handles]
    h.capture_screen(out / (name + ".png"))
    report.setdefault("screens", {})[name] = handles
    return rects


def preview_env(out, name, mode, preset, surface):
    prefs = out / (name + "_prefs.json")
    h.write_json(prefs, dict(theme=mode, theme_preset=preset, theme_surface=surface))
    env = dict(os.environ, XYTD_THEME_PREFS_PATH=str(prefs))
    for key in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_FONT_DPI", "QT_DEVICE_PIXEL_RATIO"):
        env.pop(key, None)
    return env


def installer_preview(out, report, scale):
    name = "01_b3_installer_preview_100" if scale == 100 else "dpi200_installer_preview"
    env = preview_env(out, name, "light", "titanium", "neutral")
    # Setup 是 requireAdministrator 单文件程序，预览仅在调用者普通令牌运行。
    env["__COMPAT_LAYER"] = report["preview_compat"] = "RunAsInvoker"
    h.require(not processes(SETUP), "Setup 预览冲突")
    with subprocess.Popen([SETUP, "--preview"], env=env, cwd=ROOT) as proc:
        try:
            def find_setup():
                pids = processes(SETUP)
                return next((hw for hw, p, t in windows() if p in pids and "安装程序" in t), None)

            hwnd = wait_for(find_setup, "安装预览", 65)
            capture(out, report, name, scale, hwnd)
            close_window(hwnd)
            h.require(proc.wait(timeout=25) == 0, "安装预览退出异常")
        finally:
            if proc.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], timeout=10)


def keys(*codes):
    send(*(Input(1, 0, key, 0, 0) for key in codes),
         *(Input(1, 0, key, 0, 2) for key in reversed(codes)))


def lock_target(dock, pid, report):
    click(control(dock, "自动 .*切换工作目标"))
    picker = window(pid, "切换 / 锁定工作目标")
    measure(picker, 100, report)
    for label, value in (("料号", FOUR), ("Step", "pnl")):
        combo = next(r for r in tree(picker) if r["role"] == "ComboBox" and r["name"] == label)
        click(combo)
        type_text(value)
        keys(13)
    control(picker, FOUR + " / pnl")
    click(control(picker, "锁定目标"))
    report["locked"] = control(dock, "已锁定 .*" + FOUR + ".*PNL.*切换工作目标")["name"]


def open_tool(dock, pid, scale, report):
    title, heading = ("导出钻带", "钻孔图层") if scale == 100 else ("导出 GBR", "导出图层")
    focus(dock)
    keys(17, 75)
    keys(17, 65)
    type_text(title)
    keys(13)
    seen = set()

    def ready():
        for hw, p, caption in windows():
            if p != pid or title not in caption:
                continue
            if hw not in seen:
                measure(hw, scale, report)
                seen.add(hw)
            try:
                rows = tree(hw)
            except subprocess.CalledProcessError:
                if not api("IsWindow", W.BOOL, HWND)(hw):
                    continue
                raise
            if any(r["name"] == heading for r in rows):
                return hw
        return None

    tool = wait_for(ready, title, 60)
    report.setdefault("tools", []).append(dict(title=title, tool=tool, transient=sorted(seen - {tool})))
    footer = max((r for r in tree(tool) if r["name"] == "关闭"), key=lambda r: r["bottom"])
    rect = measure(tool, scale, report)
    h.require(rect[1] < footer["bottom"] <= rect[3], f"底栏越界 {footer}")
    return tool


def filter_layers(tool, report):
    click(control(tool, "清空"))
    count = control(tool, r"已选 0 / \d+")["name"]
    total = int(count.split("/")[-1])
    line = control(tool, "选主钻")
    search = next(r for r in tree(tool) if r["role"] == "Edit" and r["x"] < line["x"]
                  and abs(r["y"] - line["y"]) <= 8)
    click(search)
    type_text("f01")
    rows = [r for r in tree(tool) if r["role"] == "ListItem" and r["y"] > line["y"]]
    visible = [r["name"].lower() for r in rows]
    h.require(total == 3 and visible == ["f01"], f"钻孔图层过滤不符 {visible} / {total}")
    click(rows[0])
    control(tool, f"已选 1 / {total}")
    report["preview_layers"] = dict(total=total, filtered=visible, checked="f01")


def capture_skeleton(skeleton, evidence):
    try:
        capture(Path(os.environ["XYTD_OUT_DIR"]), evidence, "dpi125_skeleton", 125, int(skeleton.winId()))
    finally:
        skeleton.close()


def internal_layers():
    """独立子进程，只从安装目录加载 Qt，使用载荷中的同版图层组件。"""
    runtime = INSTALL / "_internal"
    qt = runtime / "PyQt5/Qt5"
    sys.path.insert(0, str(runtime))
    os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(qt / "plugins/platforms")
    with os.add_dll_directory(str(runtime)), os.add_dll_directory(str(qt / "bin")):
        import PyQt5

        # PyInstaller 将包入口收进 EXE，QtCore 嵌入 qt.conf 时仍需包所在路径。
        if PyQt5.__file__ is None:
            PyQt5.__file__ = str(qt.parent / "__init__.py")
        from PyQt5 import QtCore
        from xytd_cam.ui.widgets.window_utils import ensure_qt_app
        from xytd_cam.ui.widgets.layer_controls import LayerSelectCard

        h.require(Path(QtCore.__file__).resolve().is_relative_to(runtime.resolve()), "非安装版 Qt")
        app = ensure_qt_app()
        names = json.load(sys.stdin)
        if names is None:
            # 极速预览可能早于 180 ms 定时器返回，独立实测同版骨架窗。
            from xytd_cam.ui.dock.tool_skeleton_dialog import _ToolLoadingSkeletonDialog

            skeleton = _ToolLoadingSkeletonDialog("output_gerber", "导出 GBR")
            skeleton.open_modeless()
            app.processEvents()
            evidence = {"source": "installed Qt + payload skeleton"}
            h.require(skeleton.is_loading and skeleton.isVisible(), "骨架窗未显示")
            capture_skeleton(skeleton, evidence)
            print(json.dumps(evidence))
            return
        card = LayerSelectCard(None, "实际层表", enable_search=True)
        rows = card.populate_virtual(names)
        view = card.layers
        h.require(view._virtual_mode and view.model().rowCount() == len(names), "虚拟化失败")
        h.require(all(view.indexWidget(view.model().index(i, 0)) is None for i in range(len(names))), "逐行控件")
        chosen = names[-1]
        rows[chosen].set_checked(True)
        probes = {}
        for query in (chosen.upper(), "g", "__b3_missing__", ""):
            card.search.setText(query)
            app.processEvents()
            actual = [n for i, n in enumerate(names) if not view.isRowHidden(i)]
            h.require(actual == [n for n in names if query.lower() in n.lower()], "虚拟层表过滤不符")
            h.require(list(view.selected_names()) == [chosen], "筛选丢失勾选")
            probes[query] = actual
        print(json.dumps(dict(count=len(names), filtered=probes, checked=chosen, qt=QtCore.__file__)))


def internal_check(names, env):
    code = "import sys;sys.path.insert(0,sys.argv[1]);import vm_e2e_batch3 as b;b.internal_layers()"
    output = subprocess.check_output(
        [sys.executable, "-I", "-S", "-B", "-c", code, str(ROOT)], env=env,
        input=json.dumps(names).encode("ascii"), timeout=60)
    # 骨架窗截图脚本可能向标准输出写入路径，子进程最后一行才是回执。
    return json.loads(output.splitlines()[-1] if names is None else output)


def verify_layers(layers, out, report):
    env = dict(os.environ, XYTD_THEME_PREFS_PATH=str(out / "layer_prefs.json"))
    report["virtual_layers"] = internal_check(layers, env)
    expanded = [f"{i:04}_{layers[i % len(layers)]}" for i in range(500)]
    report["long_layers"] = internal_check(expanded, env)


def collapse(dock, pid):
    click(control(dock, "收起为悬浮球"))
    ball = window(pid, "悬浮球")
    h.require(not api("IsWindowVisible", W.BOOL, HWND)(dock), "悬浮球未收起工作台")
    return ball


def preview(out, report, scale, theme, name):
    env = preview_env(out, name, *theme)
    report.setdefault("themes", {})[name] = theme
    if scale == 125:
        report["skeleton"] = internal_check(None, env)
    with subprocess.Popen([DOCK, "--preview"], env=env, cwd=INSTALL) as proc:
        try:
            dock = window(proc.pid, TITLE)
            capture(out, report, name, scale, dock)
            if scale == 200:
                if theme[0] == "dark":
                    ball = collapse(dock, proc.pid)
                    capture(out, report, "dpi200_ball", scale, ball)
                    left, top, right, bottom = measure(ball, scale, report)
                    click(dict(x=(left + right) // 2, y=(top + bottom) // 2))
                    window(proc.pid, TITLE)
            else:
                preview_tool(out, report, scale, dock, proc.pid)
            close_window(dock)
            h.require(proc.wait(timeout=15) == 0, "工作台预览退出失败")
        finally:
            if proc.poll() is None:
                proc.kill()


def preview_tool(out, report, scale, dock, pid):
    tool = open_tool(dock, pid, scale, report)
    if scale == 100:
        filter_layers(tool, report)
        capture(out, report, "07_b3_virtual_layer_list", scale, tool)
    elif scale == 125:
        ball = collapse(dock, pid)
        a, b = capture(out, report, "dpi125_tool_and_ball", scale, tool, ball)
        h.require(a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], "悬浮球遮挡工具")
        click(dict(x=(b[0]+b[2])//2, y=(b[1]+b[3])//2))
        window(pid, TITLE)
    else:
        capture(out, report, "dpi150_tool_open", scale, tool)
    close_window(tool)


class DEVMODEW(ctypes.Structure):
    # 两个联合体均采用显示设备分支，dmSize 不含驱动私有数据。
    _fields_ = [
        ("dmDeviceName", W.WCHAR * 32), ("dmSpecVersion", W.WORD), ("dmDriverVersion", W.WORD),
        ("dmSize", W.WORD), ("dmDriverExtra", W.WORD), ("dmFields", W.DWORD),
        ("dmPosition", W.POINT), ("dmDisplayOrientation", W.DWORD), ("dmDisplayFixedOutput", W.DWORD),
        ("dmColor", W.SHORT), ("dmDuplex", W.SHORT), ("dmYResolution", W.SHORT),
        ("dmTTOption", W.SHORT), ("dmCollate", W.SHORT), ("dmFormName", W.WCHAR * 32),
        ("dmLogPixels", W.WORD), ("dmBitsPerPel", W.DWORD), ("dmPelsWidth", W.DWORD),
        ("dmPelsHeight", W.DWORD), ("dmDisplayFlags", W.DWORD), ("dmDisplayFrequency", W.DWORD),
        ("dmICMMethod", W.DWORD), ("dmICMIntent", W.DWORD), ("dmMediaType", W.DWORD),
        ("dmDitherType", W.DWORD), ("dmReserved1", W.DWORD), ("dmReserved2", W.DWORD),
        ("dmPanningWidth", W.DWORD), ("dmPanningHeight", W.DWORD),
    ]


def configure_display(report):
    enum = api("EnumDisplaySettingsW", W.BOOL, W.LPCWSTR, W.DWORD, PTR(DEVMODEW))
    index = 0
    report["display_change_rc"] = None
    while True:
        mode = DEVMODEW(dmSize=ctypes.sizeof(DEVMODEW))
        if not enum(None, index, mode):
            break
        if (mode.dmPelsWidth, mode.dmPelsHeight) == (1920, 1080):
            mode.dmFields = 0x00080000 | 0x00100000  # DM_PELSWIDTH | DM_PELSHEIGHT
            change = api("ChangeDisplaySettingsW", W.LONG, PTR(DEVMODEW), W.DWORD)
            report["display_change_rc"] = change(mode, 0)  # 仅当前会话，不写注册表
            time.sleep(0.8)
            break
        index += 1
    current = DEVMODEW(dmSize=ctypes.sizeof(DEVMODEW))
    h.require(enum(None, -1, current), "无法读取当前显示模式")
    report["screen_size"] = [current.dmPelsWidth, current.dmPelsHeight]


def dpi_check(out, report, scale):
    configure_display(report)
    themes = {125: [("light", "copper", "warm")], 150: [("dark", "amethyst", "oled")],
              200: [("light", "graphite", "neutral"), ("dark", "pine", "tinted")]}
    for theme in themes[scale]:
        preview(out, report, scale, theme, f"dpi{scale}_" + "_".join(theme))
    if scale == 200:
        installer_preview(out, report, scale)


def genesis_ui(out, report, layers):
    h.require(not processes(DOCK), "F10 前已有工作台")
    f10()
    pid, = wait_for(lambda: processes(DOCK), "F10 工作台")
    dock = window(pid, TITLE)
    report.update(dock_pid=pid, image=str(DOCK))
    capture(out, report, "02_b3_f10_dock_100", 100, dock)
    collapse(dock, pid)
    f10()
    h.require(window(pid, TITLE) == dock, "二次 F10 未展开")
    wait_for(lambda: processes(DOCK) == {pid}, "二次 F10 多开", 6)
    collapse(dock, pid)
    subprocess.run([DOCK], cwd=INSTALL, timeout=20, check=True)
    h.require(window(pid, TITLE) == dock and processes(DOCK) == {pid}, "第二进程唤醒失败")
    lock_target(dock, pid, report)
    capture(out, report, "03_b3_dock_locked", 100, dock)
    click(control(dock, "恢复自动跟随"))
    report["auto"] = control(dock, "自动 .*切换工作目标")["name"]
    capture(out, report, "04_b3_dock_auto", 100, dock)
    ball = collapse(dock, pid)
    capture(out, report, "05_b3_dock_ball", 100, ball)
    f10()
    h.require(window(pid, TITLE) == dock, "F10 未恢复同一工作台")
    wait_for(lambda: processes(DOCK) == {pid}, "恢复后多开", 6)
    close_window(dock)
    wait_for(lambda: not processes(DOCK), "工作台退出")
    preview(out, report, 100, ("dark", "titanium", "neutral"), "06_b3_100dpi_dark_titanium")
    verify_layers(layers, out, report)


if __name__ == "__main__":
    raise SystemExit(main())
