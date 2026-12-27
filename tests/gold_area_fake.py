"""Gold area fake."""

from __future__ import annotations

from unittest.mock import Mock
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import LayerMeta


_ALL_LAYERS = (
    LayerMeta("gtl", "board", "signal", "top"),
    LayerMeta("gbl", "board", "signal", "bottom"),
    LayerMeta("ct", "board", "solder_mask", "top"),
    LayerMeta("cb", "board", "solder_mask", "none"),
    LayerMeta("gko", "board", "document", "none"),
)


class FakeGenesis(GenesisClient):
    """只实现沉镀金面积计算用到的协议面，其余继承真实 GenesisClient 的公共逻辑。"""

    def __init__(self):
        self.units = "inch"
        self.work_layer = "gko"
        self.affected_layers = ["gbl", "gtl"]
        self.steps = ("edit", "pnl")
        self.layers = list(_ALL_LAYERS)
        self.extra_layers = ()
        self.answer = "Exposed area = 1234.56 mm2"
        self.status = "0"
        self.cut_status = "0"
        self.cut_backups = False
        self.boom = ""
        self.opened = ""
        self.active_job = "JobX"
        self.calls = Mock()

    def get_active_context(self, *, live=False):
        self.calls.get_active_context()
        return self.active_job, self.opened or "edit"

    def get_editor_layer_state(self, *, strict=False):
        if not strict:
            return super().get_editor_layer_state()
        self.calls.get_editor_layer_state(strict=True)
        return self.work_layer, tuple(self.affected_layers)

    def list_steps(self, job, *, fresh=False):
        self.calls.list_steps(job)
        return self.steps

    def do_info(self, args, *, units):
        self.calls.do_info(args, units=units)
        return {"gROW" + field: [getattr(layer, field) for layer in self.layers]
                for field in ("name", "context", "layer_type", "side")}

    def open_step(self, job, step):
        self.calls.open_step(job, step)
        self.active_job = job
        self.opened = step

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
            return "0", ""
        if command == "get_work_layer":
            return "0", self.work_layer
        if command == "get_affect_layer":
            return "0", " ".join(self.affected_layers)
        if command == "work_layer":
            self.work_layer = params["name"]
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected_layers.clear()
            else:
                self.affected_layers.append(params["name"])
        if command == "flatten_layer":
            # 现场 flatten 会生成同名加 "-" 的拍平层
            self.layers.append(LayerMeta(params["target_layer"], "board", "solder_mask", "none"))
            return "0", ""
        if command == "sel_cut_data":
            if self.cut_backups:
                self.layers.append(LayerMeta(self.work_layer + "+++"))
            return self.cut_status, ""
        if command == "exposed_area":
            if self.boom:
                raise RuntimeError(self.boom)
            self.layers.extend(LayerMeta(name, "misc", "document", "none") for name in self.extra_layers)
            return self.status, self.answer
        if command == "delete_layer":
            self.layers = [layer for layer in self.layers if layer.name != params["layer"]]
            if self.work_layer == params["layer"]:
                self.work_layer = ""
            return "0", ""
        return "0", ""

    def vof(self):
        self.calls.vof()

    def von(self):
        self.calls.von()
