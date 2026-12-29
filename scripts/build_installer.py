"""用 Python 3.12 x64 构建共享套件、ZIP 载荷和单文件安装包。"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import locale
import os
import re
import struct
import subprocess
import sys
import zipfile
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from xytd_cam.core.drl_machine_site import SCRIPTS as DRL_SCRIPTS
from xytd_cam.core.makedwg_rules import RULE_FILE, default_rules
from xytd_cam.ui.tokens import APP_VERSION, RECORDER_VERSION

BUILD = ROOT / "build"
DIST = ROOT / "dist"
SUITE = DIST / "XYTD_CAM_Suite"
PAYLOAD = BUILD / "payload/XYTD_CAM_Suite.zip"
SETUP = f"XYTD_CAM_Setup_{APP_VERSION}"

_SHARED = """
from pathlib import Path

root = Path(SPECPATH).resolve().parent
src = root / 'src'
assets = [(str(root / 'assets' / name), 'assets') for name in ('xytd_logo.png', 'xytd_logo.ico')]
icon = str(root / 'assets/xytd_logo.ico')
excludes = [
    'tkinter', 'matplotlib', 'scipy', 'pytest',
    'numpy.testing', 'numpy.tests', 'numpy.f2py', 'numpy.distutils',
]

# Windows Widgets 不使用 WebGL、桌面门户、TUIO、软件 OpenGL/ANGLE 及其专属依赖。
unused_qt = {
    'plugins/platforms/qwebgl.dll', 'plugins/platformthemes/qxdgdesktopportal.dll',
    'plugins/generic/qtuiotouchplugin.dll', 'bin/Qt5DBus.dll', 'bin/Qt5Quick.dll',
    'bin/Qt5Qml.dll', 'bin/Qt5QmlModels.dll', 'bin/Qt5WebSockets.dll', 'bin/Qt5Network.dll',
    'bin/opengl32sw.dll', 'bin/d3dcompiler_47.dll', 'bin/libGLESv2.dll',
}
unused_qt_lower = {item.lower() for item in unused_qt}
excluded_dll_names = {'opengl32sw.dll', 'd3dcompiler_47.dll', 'libglesv2.dll'}

def needed(entry):
    name = entry[0].replace(chr(92), '/')
    lower = name.lower()
    if lower.rsplit('/', 1)[-1] in excluded_dll_names:
        return False
    prefix = 'pyqt5/qt5/'
    if not lower.startswith(prefix):
        return True
    relative = lower[len(prefix):]
    return relative not in unused_qt_lower and not relative.startswith('translations/')
"""

_SUITE_SPEC = _SHARED + """
assets.append((str(root / 'assets/XYTD_DWG_Rules.json'), 'assets'))
# 供站点按原字节核对，冻结程序仍从 PYZ 导入模块。
assets.extend((str(src / 'xytd_cam/core' / name), 'xytd_cam/core')
              for name in ('drl_machine_hook.py', 'drl_machine.py', 'drl_machine_input.py'))
contracts = ('artwork', 'copper', 'drill', 'exports', 'tools')
ui = (
    'diagnostic_actions', 'diagnostic_center',
    'char_controls', 'copper_script_layout', 'makedwg_preview_params', 'makedwg_unit_editor',
    'icon_paint', 'input_guards', 'installer_layout', 'liquid_geometry', 'origin_layout', 'recorder_layout',
    'align_frame_diagram', 'align_frame_layout', 'dock_ball', 'dock_controls', 'dock_display', 'dock_layout',
    'dock_launch', 'dock_menu', 'dock_status',
    'endhole_diagram', 'endhole_layout', 'line_check_layout', 'line_check_report', 'line_check_state', 'makedwg_controls',
    'makedwg_panels', 'makedwg_progress', 'mark_smt_diagram', 'mark_smt_layout', 'output_dxf_layout',
    'press_animation', 'preview_artwork', 'preview_checks', 'preview_drills', 'preview_edits', 'preview_exports',
    'slot_add_one_layout', 'step_naming_dialog', 'stretch_edge_canvas', 'stretch_edge_layout',
    'stretch_edge_paint',
    'dock_window', 'dock_job_picker', 'makedwg_window', 'makedwg_smt_window', 'makedwg_preview', 'makedwg_rules_dialog',
    'smt_bom_dialog', 'fengbian_window', 'fengbian_controls', 'endhole_window',
    'output_tgz_window', 'output_dxf_window', 'output_gerber_window',
    'output_drl_window', 'drl_review_dialog', 'align_frame_window', 'add_mark_smt_window',
    'stretch_edge_window', 'gold_area_window', 'slot_add_one_window', 'delete_dup_hole_window',
    'drill_widgets', 'drill_resize_window',
    'line_check_window', 'line_check_placement', 'compact_tool_body', 'line_cleanup', 'origin_window', 'origin_diagram',
    'base_dialog', 'export_widgets', 'window_utils', 'tokens', 'theme_palette', 'theme_dialog', 'liquid_theme',
    'choice_controls', 'dialog_layout', 'dialog_prompts', 'dialog_tasks', 'layer_controls', 'layer_virtual_list',
    'tool_skeleton_dialog', 'window_presentation',
    'stylesheet_inputs', 'stylesheet_actions', 'vector_icons', 'window_effects',
    'drill_resize_cards', 'drill_resize_layout', 'drill_resize_rows', 'output_drl_layout', 'output_gerber_layout',
    'output_drl_selection', 'copper_script_window', 'char_edit_window',
)
modules = (
    'add_mark_smt_plan', 'copper_rules', 'drill_tool_rules', 'endhole_plan',
    'export_format', 'output_drl_format', 'slot_add_one_plan',
    'char_arrange', 'char_boxes', 'char_features', 'char_groups', 'installer_bindings', 'origin_move', 'origin_pad_batch', 'origin_pad_cleanup',
    'origin_snapshots', 'spacing_edges', 'width_mesh', 'width_surfaces',
    'align_frame_plan', 'align_frame_guard', 'line_check_actions', 'line_measurements', 'line_ruler', 'stretch_plan',
    'makedwg_drawing', 'profile_path', 'step_context',
    'dock', 'makedwg', 'makedwg_publish', 'fengbian', 'endhole', 'output_tgz',
    'fengbian_params', 'fengbian_fill', 'fengbian_text',
           'output_dxf', 'output_gerber', 'output_drl', 'align_frame', '_align_frame_geometry',
           'add_mark_smt', 'stretch_edge', 'char_edit',
           'gold_area', 'gold_area_backup', 'gold_area_format', 'slot_add_one', 'delete_dup_hole',
           'drill_table', 'drill_resize', 'drill_analysis', 'drill_clearance',
           'drill_spacing', 'output_drl_checks', 'output_drl_temp', 'output_drl_result', 'output_drl_selection', 'line_check',
           'copper_common', 'copper_writeback', 'copper_dfm', 'copper_separate', 'copper_mesh', 'copper_smooth', 'copper_script',
           'origin_common', 'origin_contours', 'origin_geometry', 'origin_operations', 'origin_translation',
           'origin_profile_temp',
           'origin_pad_analysis', 'line_geometry', 'line_analysis', 'line_width', 'line_spacing')
core = (
    'diagnostics', 'diagnostic_snapshot', 'diagnostic_trace',
    'makedwg_groups',
    'frame_entities', 'frame_geometry', 'frame_inspection', 'genesis_editor', 'genesis_instance', 'genesis_log',
    'genesis_text', 'genesis_transport', 'genesis_windows', 'editor_binding', 'open_jobs', 'job_scope', 'runner_job',
    'genesis_context',
    'access_code', 'chklist_utils', 'export_sorter', 'rpc_codec', 'rpc_bridge', 'rpc_proxy',
    'step_naming', 'makedwg_frame', 'makedwg_layout',
        'makedwg_rules', 'smt_bom', 'smt_excel', 'smt_xls',
        'drl_archive', 'drl_compare', 'drl_delivery', 'drl_deployment', 'drl_layer', 'drl_numbers', 'drl_panel', 'drl_parser',
        'drl_machine', 'drl_machine_input', 'drl_machine_hook', 'drl_machine_site', 'drl_machine_cycle',
        'drl_preflight', 'drl_registration', 'drl_selection', 'drl_source', 'drl_text', 'drl_types', 'drl_verify',
        'drl_findings', 'drl_numbered', 'drl_measured', 'drl_via', 'drl_split', 'drl_verify_tools', 'drl_review',
        'drl_review_store')
runner_ui = (
    'tokens', 'theme_palette',
    'stylesheet_inputs', 'stylesheet_actions',
)
runner_excludes = [
    *excludes, 'PyQt5', 'PyQt5.QtCore', 'PyQt5.QtGui', 'PyQt5.QtWidgets',
    'PyQt5.sip', 'sip', 'multiprocessing',
]
runner_blocked_scripts = {'pyi_rth_pyqt5', 'pyi_rth_multiprocessing'}

a_dock = Analysis(
    [str(src / 'xytd_cam/app_dock.py')], pathex=[str(src)],
    datas=assets, excludes=excludes,
    hiddenimports=['xytd_cam.ui.' + name for name in ui]
                  + ['xytd_cam.contracts.' + name for name in contracts]
                  + ['xytd_cam.modules.' + name for name in modules]
                  + ['xytd_cam.core.' + name for name in core],
)
a_runner = Analysis(
    [str(src / 'xytd_cam/app_runner.py')], pathex=[str(src)],
    datas=assets, excludes=runner_excludes,
    hiddenimports=['xytd_cam.ui.' + name for name in runner_ui]
                  + ['xytd_cam.contracts.' + name for name in contracts]
                  + ['xytd_cam.modules.' + name for name in modules]
                  + ['xytd_cam.core.' + name for name in core],
)
pyz_dock = PYZ(a_dock.pure)
pyz_runner = PYZ(a_runner.pure)

runner_scripts = [
    script for script in a_runner.scripts
    if Path(script[0]).stem not in runner_blocked_scripts
]
assert sum(script[0] == 'app_dock' for script in a_dock.scripts) == 1
assert sum(script[0] == 'app_runner' for script in runner_scripts) == 1

dock = EXE(pyz_dock, a_dock.scripts, [], name='XYTD_Dock', console=False,
           icon=icon, exclude_binaries=True, upx=False)
runner = EXE(pyz_runner, runner_scripts, [], name='XYTD_Runner', console=True,
             icon=icon, exclude_binaries=True, upx=False)

def merge_toc(*tocs):
    merged, seen = [], set()
    for toc in tocs:
        for entry in toc:
            if not needed(entry):
                continue
            key = entry[0].replace(chr(92), '/').lower()
            if key not in seen:
                seen.add(key)
                merged.append(entry)
    return merged

suite = COLLECT(
    dock, runner,
    merge_toc(a_dock.binaries, a_runner.binaries),
    merge_toc(a_dock.datas, a_runner.datas),
    name='XYTD_CAM_Suite', upx=False,
)
"""

_SETUP_SPEC = _SHARED + f"""
from filecmp import cmp

a = Analysis([str(src / 'xytd_cam/app_installer.py')], pathex=[str(src)],
             datas=[*assets, (str(root / 'build/payload/XYTD_CAM_Suite.zip'), 'payload')],
             excludes=[*excludes, 'numpy'])
shared_runtime = root / 'dist/XYTD_CAM_Suite/_internal'

def in_payload(entry):
    name, path, _ = entry
    name = name.replace(chr(92), '/')
    shared = shared_runtime / name
    # 保留 sip，让 PyInstaller 启动钩子在解压共享库前即可定位 PyQt5 目录。
    return name.startswith(('PyQt5/Qt', 'assets/')) and shared.is_file() and cmp(path, shared, shallow=False)

# Qt 文件已经在完整载荷中，由安装入口在显示向导前释放。
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [entry for entry in a.binaries if needed(entry) and not in_payload(entry)],
          [entry for entry in a.datas if needed(entry) and not in_payload(entry)], [],
          name={SETUP!r}, console=False, uac_admin=True, icon=icon, upx=False)
"""


def _build(spec_name: str, spec_text: str) -> None:
    spec = BUILD / f"{spec_name}.spec"
    if spec.resolve() != spec:
        raise RuntimeError(f"打包配置路径被重定向：{spec}")
    spec.write_text(spec_text, encoding="utf-8")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--workpath", str(BUILD), "--distpath", str(DIST), str(spec)],
        cwd=ROOT, check=True, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(BUILD)},
    )


def _check_pe(path: Path, subsystem: int) -> bytes:
    data = path.read_bytes()
    if data[:2] != b"MZ":
        raise RuntimeError(f"无效的 EXE 文件：{path}")
    offset, = struct.unpack_from("<I", data, 0x3C)
    if data[offset:offset + 4] != b"PE\0\0":
        raise RuntimeError(f"无效的 PE 签名：{path}")
    machine, = struct.unpack_from("<H", data, offset + 4)
    optional_header, = struct.unpack_from("<H", data, offset + 24)
    actual, = struct.unpack_from("<H", data, offset + 24 + 68)
    if (machine, optional_header, actual) != (0x8664, 0x20B, subsystem):
        raise RuntimeError(f"{path.name} 应为 x64 PE、子系统 {subsystem}，实际子系统为 {actual}。")
    print(f"{path.name}：x64，PE 子系统 {actual}", flush=True)
    return data


def _runner_output(data: bytes) -> str:
    try:
        return data.decode("utf-8").strip()
    except UnicodeDecodeError:
        return data.decode(locale.getencoding(), errors="replace").strip()


def _smoke_runner(runner: Path, option: str = "--self-check") -> None:
    process = subprocess.run(
        [str(runner), option], cwd=runner.parent, capture_output=True, timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    lines = process.stdout.splitlines()
    if option == "--check-geometry":
        passed = lines == [b"OK"] and not process.stderr
    else:
        passed = b"OK" in lines and b"Traceback" not in process.stderr and b"ModuleNotFoundError" not in process.stderr
    if process.returncode != 0 or not passed:
        output = _runner_output(process.stdout)
        errors = _runner_output(process.stderr)
        raise RuntimeError(
            f"共享套件 Runner 冒烟失败（{option}，退出码 {process.returncode}，输出 {output!r}）：{errors}"
        )


def _check_drl_sources(suite: Path) -> None:
    for name in DRL_SCRIPTS:
        bundled = suite / "_internal/xytd_cam/core" / name
        if not bundled.is_file() or bundled.read_bytes() != (ROOT / "src/xytd_cam/core" / name).read_bytes():
            raise RuntimeError(f"套件中独立钻带机台核验文件缺失或与源码不符：{name}")


def _zip_suite() -> None:
    PAYLOAD.parent.mkdir(parents=True, exist_ok=True)
    pending = PAYLOAD.with_suffix(".zip.tmp")
    if pending.resolve() != pending:
        raise RuntimeError(f"载荷路径被重定向：{pending}")
    if not (SUITE / "_internal").is_dir():
        raise RuntimeError("共享套件缺少 _internal。")
    total_size = 0
    try:
        with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for item in sorted(SUITE.rglob("*")):
                if item.is_file():
                    archive.write(item, item.relative_to(SUITE).as_posix())
                    total_size += item.stat().st_size
        pending.replace(PAYLOAD)
    finally:
        pending.unlink(missing_ok=True)
    print(f"共享套件 {total_size / 2**20:.2f} MiB，ZIP 载荷 {PAYLOAD.stat().st_size / 2**20:.2f} MiB", flush=True)


def _check_setup_rules(setup: Path) -> None:
    """从最终安装包的套件载荷回读，防止漏打包或混入旧版规则。"""
    from PyInstaller.archive.readers import CArchiveReader

    try:
        payload = CArchiveReader(str(setup)).extract(str(Path("payload") / PAYLOAD.name))
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            bundled = archive.read(f"_internal/assets/{RULE_FILE}")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise RuntimeError(f"安装包无法读取单体图规则 {RULE_FILE}") from exc
    if bundled != (ROOT / "assets" / RULE_FILE).read_bytes():
        raise RuntimeError(f"安装包中的 {RULE_FILE} 与仓库默认规则不一致")


def _standalone(target, dist=DIST):
    recorder = target == "recorder"
    runner = target == "runner"
    name = f"XYTD_Recorder_{RECORDER_VERSION}" if recorder else "XYTD_" + target.title()
    exe = (dist if recorder else dist / name) / (name + ".exe")
    for path in (exe, BUILD / name, BUILD / (name + ".spec")):
        if path.resolve() != path:
            raise RuntimeError(f"构建输出路径被重定向：{path}")
    args = ["--onefile" if recorder else "--onedir", "--console" if runner else "--windowed"]
    if not recorder:
        args += ["--add-data", f"{ROOT / 'assets' / RULE_FILE};assets"]
        for script in DRL_SCRIPTS:
            args += ["--add-data", f"{ROOT / 'src/xytd_cam/core' / script};xytd_cam/core"]
    if runner:
        from xytd_cam.contracts import TOOL_SPECS
        args += ["--exclude-module", "PyQt5"]
        for module in sorted({spec.module for spec in TOOL_SPECS.values()}):
            args += ["--hidden-import", module]
    excludes = [
        "tkinter", "matplotlib", "scipy", "pytest",
        "numpy.testing", "numpy.tests", "numpy.f2py", "numpy.distutils",
    ]
    if recorder:
        excludes.append("numpy")
    for module in excludes:
        args += ["--exclude-module", module]
    subprocess.run([
        sys.executable, "-m", "PyInstaller", *args, "--noconfirm", "--clean", "--name", name,
        "--specpath", str(BUILD), "--workpath", str(BUILD), "--distpath", str(dist),
        "--paths", str(ROOT / "src"), "--icon", str(ROOT / "assets/xytd_logo.ico"),
        "--add-data", f"{ROOT / 'assets/xytd_logo.png'};assets",
        "--add-data", f"{ROOT / 'assets/xytd_logo.ico'};assets",
        str(ROOT / f"src/xytd_cam/app_{target}.py"),
    ], cwd=ROOT, check=True, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(BUILD)})
    data = _check_pe(exe, 3 if runner else 2)
    if runner:
        _smoke_runner(exe)
    if recorder and (b"requireAdministrator" in data or b"asInvoker" not in data):
        raise RuntimeError("采集器必须按启动者的权限运行。")


def _build_dev_runner() -> None:
    """隔离 PyInstaller 的目录清理，保留开发 Runner 的日志和其他非构建文件。"""
    from xytd_cam.modules import installer

    target = DIST / "XYTD_Runner"
    installer._check_path(target, directory=True)
    target.mkdir(parents=True, exist_ok=True)
    with installer._workspace(DIST) as stage:
        _standalone("runner", stage)
        with ExitStack() as rollback:
            for name in ("XYTD_Runner.exe", "_internal"):
                installer._check_path(target / name, directory=name == "_internal")
                installer._replace(target / name, stage / target.name / name, stage, rollback)
            rollback.pop_all()


def _source_revision():
    """构建前后仅对可确认干净的工作树记录提交号，不以版本号推断。"""
    try:
        if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT,
                                   stderr=subprocess.DEVNULL, timeout=30).strip():
            return None
        value = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                        stderr=subprocess.DEVNULL, timeout=10).strip()
        return value.decode("ascii") if re.fullmatch(rb"[0-9a-f]{40,64}", value) else None
    except (OSError, subprocess.SubprocessError):
        return None


def _build_evidence(before, artifacts):
    from xytd_cam.modules.dock import TOOLS

    hashes = {}
    for path in artifacts:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        hashes[path.name] = digest.hexdigest()
    return {
        "source_commit": before if before and before == _source_revision() else None,
        "app_version": APP_VERSION, "recorder_version": RECORDER_VERSION,
        "enabled_tools": [item.tool_id for item in TOOLS if item.enabled],
        "sha256": hashes,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=("all", "suite", "dock", "runner", "recorder"), default="all")
    target = parser.parse_args().target
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise RuntimeError("请在 Windows 上使用 Python 3.12 64 位构建。")
    setup = DIST / f"{SETUP}.exe"
    for path in (BUILD, DIST, SUITE, setup, PAYLOAD):
        if path.resolve() != path:
            raise RuntimeError(f"构建输出路径被重定向：{path}")
    BUILD.mkdir(exist_ok=True)
    if target != "recorder":
        default_rules()  # 打包前按工作台的版本、字段与层名冲突规则校验。
    if target == "runner":
        return _build_dev_runner()
    if target not in ("suite", "all"):
        return _standalone(target)
    before = _source_revision() if target == "all" else None
    _build("XYTD_CAM_Suite", _SUITE_SPEC)
    _check_drl_sources(SUITE)
    runner = SUITE / "XYTD_Runner.exe"
    _check_pe(SUITE / "XYTD_Dock.exe", 2)
    _check_pe(runner, 3)
    _smoke_runner(runner)
    _smoke_runner(runner, "--check-geometry")
    if target == "suite":
        return
    _zip_suite()
    _build(SETUP, _SETUP_SPEC)
    data = _check_pe(setup, 2)
    _check_setup_rules(setup)
    if not re.search(rb'requestedExecutionLevel\s+level=["\']requireAdministrator["\']', data):
        raise RuntimeError("安装包缺少管理员权限清单。")
    _standalone("recorder")
    artifacts = (setup, SUITE / "XYTD_Dock.exe", runner, DIST / f"XYTD_Recorder_{RECORDER_VERSION}.exe")
    print("构建记录 " + json.dumps(_build_evidence(before, artifacts), sort_keys=True), flush=True)
    print(f"已生成 {setup}，{len(data) / 2**20:.2f} MiB", flush=True)


if __name__ == "__main__":
    main()
