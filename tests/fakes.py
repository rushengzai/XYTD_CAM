"""共享 Genesis 读接口与有序调用记录。"""

import os
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xytd_cam.core.gateway_client import read_install_config
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import LayerMeta
from tests.temp_paths import temp_dir


def local_rpc_bridge(test, dispatch, *, job="JobX", step="pnl", steps=()):
    """走真实工单绑定和文件编解码，只用本地业务派发替代外部 Runner。"""
    from xytd_cam.core.rpc_bridge import GenesisRpcBridge
    from xytd_cam.core.rpc_codec import decode_request, encode_response
    from tests.rpc_transport_cases import scoped_context

    directory = Path(test.enterContext(temp_dir()))
    test.enterContext(scoped_context(job=job, step=step, steps=steps))

    def exchange(script, params, timeout, *, session_id, can_dispatch):
        request, response = map(Path, params.split()[-2:])
        test.assertTrue(can_dispatch())
        tool, action, args, kwargs = decode_request(request.read_text("utf-8"))
        route = kwargs.pop("_job_scope")
        test.assertEqual(route[:2], (session_id, job))
        test.assertIn(route[2], steps or (step,))
        result = dispatch(tool, action, args, kwargs)
        response.write_text(encode_response(True, result), encoding="utf-8")
        return 0, ""

    gateway = SimpleNamespace(run_script=exchange, bind_job_instance=lambda instance, fresh: None)
    return GenesisRpcBridge(gateway, lambda: directory / "runner.exe", directory)


def isolate_step_naming(test_case, directory=None):
    if directory is None:
        scratch = temp_dir()
        test_case.addCleanup(scratch.cleanup)
        directory = scratch.name
    root = Path(directory).resolve()
    prefs_env = {"XYTD_THEME_PREFS_PATH": str(root / "dock_prefs.json")}
    prefs = patch.dict(os.environ, prefs_env)
    prefs.start()
    test_case.addCleanup(prefs.stop)

    install_config = patch(
        "xytd_cam.core.step_naming.read_install_config",
        side_effect=lambda directory=None: read_install_config(directory or root),
    )
    install_config.start()
    test_case.addCleanup(install_config.stop)
    return prefs_env


class _LayerReader(GenesisClient):
    def list_steps(self, job):
        return self.steps

    def list_layers(self, job, *, check_optional_metadata=False):
        return tuple(self.layers)


class FakeGenesisClient(_LayerReader):
    def __init__(self, *, steps=("edit", "pnl"), layers=(), info=None):
        super().__init__(FakeTransport())
        self.steps, self.layers = steps, layers
        self.info = info or {}

    def do_info(self, args, units):
        return self.info[args.split()[-1]]


class EditorFake(_LayerReader):
    def get_active_context(self, *, live=False):
        return "JobX", "edit"

    def open_step(self, job, step):
        self.commands.append(("open_step", {"job": job, "step": step}))


class ChecklistFake(EditorFake):
    def com(self, command, **params):
        self.commands.append((command, params))
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = str(params["type"])
        elif command == "chklist_run":
            self.layers.extend(LayerMeta(name, "board", "misc", "none") for name in self.temp_layers)
            return self.run_status, self.run_answer
        elif command == "delete_layer":
            name = str(params["layer"])
            self.deleted.append(name)
            self.layers = [layer for layer in self.layers if layer.name != name]
        else:
            return self.reply(command, params)
        return "0", ""


class PanelFake(GenesisClient):
    def get_active_context(self):
        self.calls.get_active_context()
        return "JobX", "pnl"

    def aux(self, command, **params):
        self.calls.aux(command, **params)
        return "0", ""

    def vof(self):
        self.calls.vof()

    def von(self):
        self.calls.von()


class FakeTransport:
    def __init__(self, layers=None):
        self.layers = set(layers) if layers is not None else {"t", "b", "2", "3", "gtl", "gbl", "l2", "l3"}
        self.commands = []
        self.units = "mm"
        self.work_layer = ""
        self.affected = []
        self.write_layers = []
        self.failures = {}
        self.replies = deque()

    def send_line(self, line):
        assert line.startswith("@%#%@"), line
        command = line[len("@%#%@"):]
        self.commands.append(command)
        name, _, payload = command.partition(",")
        if name in {"VOF ", "VON "}:
            return
        params = dict(part.split("=", 1) for part in payload.split(",")) if payload else {}
        failure = self.failures.get((name, params.get("layer")), self.failures.get(name))
        answer = ""
        if failure:
            self.replies.extend(failure)
            return
        if name == "COM info":
            assert params["args"].split() == ["-t", "matrix", "-e", "JobX/matrix", "-d", "ROW", "-p", "name+context+layer_type+side"], params
            names = " ".join(sorted(self.layers))
            Path(params["out_file"]).write_text(f"set gROWname = ({names})", encoding="ascii")
        elif name == "COM open_entity":
            if params.get("type") == "step":
                self.opened = params["job"], params["name"]
            answer = " 7 "
        elif name == "COM display_get_conf" and hasattr(self, "opened"):
            job, step = self.opened
            Path(params["file"]).write_text(f"job={job}\nstep={step}\n", encoding="ascii")
        elif name == "COM get_units":
            answer = self.units
        elif name == "COM units":
            self.units = params["type"]
        elif name == "COM get_work_layer":
            answer = self.work_layer
        elif name == "COM get_affect_layer":
            answer = " ".join(self.affected)
        elif name == "COM clear_layers":
            self.work_layer = ""
        elif name == "COM work_layer":
            self.work_layer = params["name"]
        elif name == "COM affected_layer":
            if params["mode"] == "all":
                self.affected.clear()
            else:
                self.affected.append(params["name"])
        elif name in ("COM sel_delete", "COM sr_fill", "COM merge_layers"):
            self.write_layers.append((name, tuple(self.affected)))
        elif name == "COM flatten_layer":
            self.layers.add(params["target_layer"])
        elif name == "COM delete_layer":
            self.layers.remove(params["layer"])
        self.replies.extend(("0", answer))

    def recv_line(self):
        return self.replies.popleft()

    def operations(self):
        return [cmd.rstrip() for cmd in self.commands if not cmd.startswith("COM info,")]
