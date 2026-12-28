"""在 Genesis 管道中执行单个无头 RPC 事务。"""

from __future__ import annotations

import importlib
import os
import sys
from importlib.machinery import PathFinder
from typing import TYPE_CHECKING, Optional, Sequence

if TYPE_CHECKING:
    from pathlib import Path

if not __package__ and not getattr(sys, "frozen", False):
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def __getattr__(name):
    if name == "TOOL_SPECS":
        from xytd_cam.ui.contracts import TOOL_SPECS
        return TOOL_SPECS
    if name == "GenesisClient":
        from xytd_cam.core.genesis_client import GenesisClient
        return GenesisClient
    if name == "setup_logging":
        from xytd_cam.core.logging_utils import setup_logging
        return setup_logging
    raise AttributeError(name)


def _self_check() -> int:
    from xytd_cam.core.rpc_codec import decode_request, decode_response, encode_request, encode_response
    from xytd_cam.ui.contracts import TOOL_SPECS

    try:
        for tool_id, tool in TOOL_SPECS.items():
            for action in tool.actions:
                if not callable(getattr(tool.service, action, None)):
                    raise RuntimeError(f"{tool_id} 缺少动作 {action}。")
        request = ("makedwg", "load_context", (), {})
        payload = {"values": (None, True, 1)}
        if (decode_request(encode_request(*request)) != request
                or decode_response(encode_response(True, payload)) != (True, payload, "", "")):
            raise RuntimeError("RPC 编解码校验失败。")
    except Exception as exc:
        print(f"执行器自检失败：{exc}", file=sys.stderr)
        return 1
    sys.stdout.write("OK\n")
    return 0


def _check_geometry() -> int:
    """只在发布核验时加载线检计算模块，实际调用 GEOS 并校验数值。"""
    try:
        import numpy as np
        from shapely import Point, STRtree
        from xytd_cam.modules.line_analysis import build_layer

        # 两个边长 1 inch 的方焊盘重叠一半，右侧内点仅落在第二个焊盘。
        layer = build_layer("gtl", "#P 0 0 s1000 P 0\n#P .5 0 s1000 P 0")
        if not np.isclose(layer.copper.area, 1.5 * 25.4**2, rtol=1e-12, atol=0):
            raise RuntimeError(f"焊盘并集面积异常：{layer.copper.area} mm²")
        index = STRtree([feature.geom for feature in layer.features])
        hits = index.query(Point(19.05, 0), predicate="intersects")
        if not np.array_equal(hits, [1]):
            raise RuntimeError(f"空间索引命中异常：{hits}")
    except Exception as exc:
        print(f"执行器几何自检失败（NumPy / Shapely / GEOS）：{exc}", file=sys.stderr)
        return 1
    sys.stdout.write("OK\n")
    return 0


def _run_rpc(request: Path, response: Path) -> int:
    from xytd_cam.core.diagnostic_trace import runner_trace

    with runner_trace(request) as trace:
        return _dispatch_rpc(request, response, trace)


def _dispatch_rpc(request: Path, response: Path, trace) -> int:
    import logging
    from contextlib import closing, suppress
    from xytd_cam.core.diagnostic_trace import failed_result
    from xytd_cam.core.rpc_codec import decode_request, encode_response

    runtime = sys.modules[__name__]
    # 脚本和打包入口的 __name__ 是 __main__，需显式使用应用日志层级。
    logger = logging.getLogger("xytd_cam.app_runner")
    unconfirmed = None
    try:
        runtime.setup_logging()
        tool_id, action, args, kwargs = decode_request(request.read_text(encoding="utf-8"))
        tool = runtime.TOOL_SPECS.get(tool_id)
        if tool is None:
            raise ValueError(f"未知的 RPC 工具：{tool_id}")
        if action not in tool.actions:
            raise ValueError(f"工具 {tool_id} 不支持 RPC 动作：{action}")
        with closing(runtime.GenesisClient()) as client:
            if "_job_scope" in kwargs:
                from xytd_cam.core.runner_job import AutoPageUncertain, bind_runner_job

                scope = kwargs.pop("_job_scope")
                try:
                    bind_runner_job(client, scope, action, args, kwargs)
                except AutoPageUncertain as exc:
                    if action in ("load_context", "run_if_ready") and len(scope) == 5:
                        unconfirmed = exc
                    raise
            service = tool.service(client, **(tool.options or {}))
            result = getattr(service, action)(*args, **kwargs)
        text = encode_response(True, result)
        with suppress(Exception):
            trace.failed = trace.failed or bool(failed_result(result))
    except Exception as exc:
        # 仅绑定阶段的原异常允许工作台改为手选。收尾异常及业务同名异常都不得触发。
        if exc is unconfirmed:
            text = encode_response(False, error_type="AutoPageUncertain", message=str(exc))
        else:
            logger.exception("执行 RPC 请求失败")
            kind = type(exc).__name__
            text = encode_response(False, error_type="RuntimeError" if kind == "AutoPageUncertain" else kind,
                                   message=str(exc))

    if not response.name:
        logger.error("RPC 响应路径缺少文件名：%s", response)
        return 1
    pending = response.with_name(response.name + ".tmp")
    try:
        pending.write_text(text, encoding="utf-8")
        os.replace(pending, response)
    except (OSError, ValueError):
        logger.exception("写入 RPC 响应失败")
        with suppress(OSError, ValueError):
            pending.unlink(missing_ok=True)
        return 1
    return 0


def _activate_dev_src(src_dir: Path) -> None:
    if not src_dir.is_dir():
        raise FileNotFoundError(f"源码目录不存在：{src_dir}")
    source = str(src_dir.resolve())
    sys.path[:] = [entry for entry in sys.path if entry != source]
    sys.path.insert(0, source)

    if PathFinder in sys.meta_path:
        sys.meta_path.remove(PathFinder)
        sys.meta_path.insert(0, PathFinder)
    for name in tuple(sys.modules):
        if name == "xytd_cam" or name.startswith("xytd_cam."):
            del sys.modules[name]
    importlib.invalidate_caches()


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = tuple(sys.argv[1:] if argv is None else argv)
    if args[:1] == ("--dev-src",):
        from pathlib import Path

        if len(args) < 3 or not args[1] or args[2] not in ("--self-check", "--rpc"):
            print("用法：XYTD_Runner --dev-src <源码目录> --self-check 或 --rpc <请求文件> <响应文件>", file=sys.stderr)
            return 2

        src_dir = Path(args[1])
        try:
            _activate_dev_src(src_dir)
            live = importlib.import_module("xytd_cam.app_runner")
            if Path(live.__file__).resolve() != (src_dir / "xytd_cam/app_runner.py").resolve():
                raise ImportError(f"源码目录中未找到可导入的 xytd_cam.app_runner：{src_dir}")
        except (OSError, ImportError) as exc:
            print(f"--dev-src：{exc}", file=sys.stderr)
            return 2
        return live.main(args[2:])

    if args == ("--self-check",):
        return _self_check()
    if args == ("--check-geometry",):
        return _check_geometry()
    if len(args) == 3 and args[0] == "--rpc" and all(arg and not arg.startswith("-") for arg in args[1:]):
        from pathlib import Path
        return _run_rpc(Path(args[1]), Path(args[2]))
    print("用法：XYTD_Runner --self-check、--check-geometry 或 --rpc <请求文件> <响应文件>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
