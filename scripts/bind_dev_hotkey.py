"""绑定 Genesis 开发侧栏快捷键。"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "src").as_posix()
RUNNER = (ROOT / "dist/XYTD_Runner/XYTD_Runner.exe").as_posix()
CSH_FILENAME = "xytd_dev_dock.csh"


def _dev_python() -> Path:
    venv = ROOT / ".venv312/Scripts/python.exe"
    return venv if venv.is_file() else Path(sys.executable).absolute()


def _python_command() -> str:
    # 项目路径允许括号，PowerShell 运行带引号的程序路径需要调用运算符。
    path = str(_dev_python())
    return f"& '{path}'" if "(" in path or ")" in path else path


def _check_runtime() -> None:
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        raise RuntimeError(
            "开发快捷键需要 64 位 Python 3.12。请用 .venv312\\Scripts\\python.exe "
            "或 py -3.12 运行 scripts/bind_dev_hotkey.py。"
        )


if __name__ == "__main__":
    # 安装服务会导入仅支持新版 Python 的数据契约，须先给出可操作的提示。
    try:
        _check_runtime()
    except RuntimeError as exc:
        sys.exit(str(exc))
    sys.dont_write_bytecode = True
    sys.path.insert(0, SRC)

from xytd_cam.modules import installer


def _csh_path(path: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_./:~()-]+", path):
        raise ValueError(f"启动路径须为无空白的 ASCII 路径，且含有 csh 支持的字符：{path}")
    return f"'{path}'" if "(" in path or ")" in path else path


def _check_launcher(launcher: Path) -> None:
    # 实际启动的 pythonw 可能来自另一个环境，不能只看目录名。
    try:
        subprocess.run(
            [str(launcher), "-I", "-S", "-c",
             "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32 else 1)"],
            cwd=ROOT, check=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"无法确认 {launcher} 为 64 位 Python 3.12，请检查开发环境。") from exc


def _build_csh(*, verify: bool = False) -> bytes:
    python = _dev_python()
    pythonw = python.with_name("pythonw.exe")
    launcher = pythonw if pythonw.is_file() else python
    src = _csh_path(SRC)
    runner = _csh_path(RUNNER)
    python_path = _csh_path(launcher.as_posix())
    if verify:
        # 构建和解绑用控制台解释器，不能仅凭同目录的 pythonw 判断。
        if launcher != python and python != Path(sys.executable).absolute():
            _check_launcher(python)
        _check_launcher(launcher)
    return (
        "#!/bin/csh -f\n"
        f"setenv PYTHONPATH {src}\n"
        f"setenv XYTD_DEV_SRC {src}\n"
        f"setenv XYTD_RUNNER_EXE {runner}\n"
        f"{python_path} -m xytd_cam.app_dock >&! /dev/null &\n"
        "exit\n"
    ).encode("ascii")


def _runner_self_check(dry_run: bool) -> None:
    build_command = f"{_python_command()} scripts/build_installer.py --target runner"
    command = [RUNNER, "--dev-src", SRC, "--self-check"]
    if dry_run:
        print(f"绑定前将执行 Runner 自检：& '{RUNNER}' --dev-src '{SRC}' --self-check")
        if not Path(RUNNER).is_file():
            print(f"未找到开发 Runner。请在仓库根目录执行 {build_command}。")
        return
    if not Path(RUNNER).is_file():
        raise ValueError(f"未找到开发 Runner：{RUNNER}。请在仓库根目录执行 {build_command}。")
    try:
        subprocess.run(command, cwd=ROOT, check=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"开发 Runner 自检失败：{exc}。请在仓库根目录执行 {build_command}。") from exc


def _has_dev_binding(text: str) -> bool:
    for block in installer._BINDING.finditer(text):
        for field in installer._FIELD.finditer(block["body"]):
            if (field["key"] or "").upper() == "SCRIPT":
                name = PureWindowsPath(field["value"].strip("'\"")).name
                if name.casefold() == CSH_FILENAME.casefold():
                    return True
    return False


def _update_hotkey(sys_dir: Path, hotkey: str, script_content: Optional[bytes], dry_run: bool) -> None:
    bindings = sys_dir / "bindings"
    script = sys_dir / "scripts" / CSH_FILENAME
    installer._check_path(sys_dir, directory=True)
    installer._check_path(script.parent, directory=True)
    with ExitStack() as scope:
        if not dry_run:
            scope.enter_context(installer._lock(sys_dir / ".xytd-install.lock"))
        installer._check_path(bindings)
        installer._check_path(script)
        original = bindings.read_bytes() if bindings.is_file() else b""
        bom, text = installer._decode_bindings(original)
        current = script.read_bytes() if script.is_file() else None
        if script_content is None:
            updated_text = installer.remove_binding_text(text, hotkey, CSH_FILENAME)
            if updated_text == text:
                if dry_run:
                    print(f"{bindings} 无需移除 {hotkey} 的开发绑定。")
                return
            if current is not None and current != _build_csh():
                raise ValueError(f"无法确认 {script} 属于当前开发环境，已保留脚本和绑定。")
            delete_script = not _has_dev_binding(updated_text) and current is not None
            if dry_run:
                print(f"{bindings} 将移除 {hotkey} → {CSH_FILENAME} 的绑定（如有）。")
                if delete_script:
                    print(f"将删除 {script}")
                return
        else:
            if current is not None and current != script_content:
                raise ValueError(f"已有同名启动脚本 {script}，内容与当前开发环境不符，未覆盖。")
            for _, field in installer._matching_bindings(text, hotkey):
                if field is not None and field["value"].casefold() not in ("", CSH_FILENAME.casefold()):
                    raise ValueError(f"{hotkey} 已绑定到 {field['value']}，请选择其他快捷键。")
            updated_text = installer.patch_bindings_text(text, hotkey, CSH_FILENAME)
            delete_script = False
            if dry_run:
                print(f"{bindings}\n{installer.patch_bindings_text('', hotkey, CSH_FILENAME)}", end="")
                print(f"{script}\n{script_content.decode('ascii')}", end="")
                return

        updated = bom + updated_text.encode("latin-1")
        update_script = script_content is not None and current is None
        if updated == original and not update_script and not delete_script:
            return
        workspace = Path(scope.enter_context(tempfile.TemporaryDirectory(dir=sys_dir)))
        with ExitStack() as rollback:
            if update_script:
                if not script.parent.exists():
                    script.parent.mkdir()
                    rollback.callback(script.parent.rmdir)
                staged_script = workspace / script.name
                staged_script.write_bytes(script_content)
                installer._replace(script, staged_script, workspace, rollback)
            if updated != original:
                staged_bindings = workspace / bindings.name
                staged_bindings.write_bytes(updated)
                installer._replace(bindings, staged_bindings, workspace, rollback)
            if delete_script:
                installer._replace(script, None, workspace, rollback)
            rollback.pop_all()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--genesis-dir", help="Genesis 目录，默认自动探测")
    parser.add_argument("--hotkey", default="F11", help="开发快捷键，默认 F11")
    parser.add_argument("--unbind", action="store_true", help="解除开发快捷键绑定")
    parser.add_argument("--dry-run", action="store_true", help="仅预览变更")
    args = parser.parse_args(argv)
    hotkey = args.hotkey.strip().upper()
    if hotkey == "F10":
        parser.error("F10 为正式版保留，请使用其他快捷键。")
    if not re.fullmatch(r"[A-Z0-9_+-]+", hotkey):
        parser.error("快捷键格式无效。")

    try:
        genesis_dir = args.genesis_dir
        if genesis_dir is None:
            genesis_dir = next(iter(installer.detect_genesis_dirs()), "")
        root = installer.normalize_genesis_dir(genesis_dir)
        if root is None:
            raise ValueError("未找到有效的 Genesis 目录，请使用 --genesis-dir 指定。")
        script_content = None
        if not args.unbind:
            script_content = _build_csh(verify=True)
            _runner_self_check(args.dry_run)
        _update_hotkey(root / "sys", hotkey, script_content, args.dry_run)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"开发快捷键操作失败：{exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print("预览完成，未写入文件。")
    elif args.unbind:
        print(f"已解除 {hotkey} 开发快捷键绑定。请重启 Genesis 使变更生效。")
    else:
        print(f"已绑定 {hotkey} 开发快捷键。请重启 Genesis 使变更生效。")
    if not args.unbind:
        print(f'解绑命令：{_python_command()} "{Path(__file__).resolve()}" '
              f'--genesis-dir "{root}" --hotkey {hotkey} --unbind')
    return 0


if __name__ == "__main__":
    sys.exit(main())
